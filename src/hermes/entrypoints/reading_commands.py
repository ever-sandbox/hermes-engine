"""``hermes leitura``: lê a org com a App Hermes Leitura antes do passo que roda o código do PR.

O token fica neste passo e é revogado no fim dele: o ``hermes ci`` recebe só o resultado, num
arquivo da execução (``RUNNER_TEMP``), que o contêiner do PR não vê.
"""

import argparse
import json
import os
import sys
from typing import Any

from hermes.adapters.github import GitHubClient, GitHubError, client_from_env
from hermes.adapters.worktree import write_private
from hermes.domain.findings import ExitCode
from hermes.domain.org_reading import OrgReading, teams_in
from hermes.entrypoints.repository import repo_slug
from hermes.entrypoints.tokens import ORG_FILE, reading_path, run_identity

__all__ = ["register"]


def _members(gh: GitHubClient, name: str) -> frozenset[str] | None:
    org, team = name.split("*", 1)
    try:
        found = gh.get_all(f"/orgs/{org}/teams/{team}/members")
    except GitHubError as error:
        sys.stderr.write(f"⚠ membros de {name} não lidos: {error}\n")
        return None
    return None if found is None else frozenset(str(m["login"]) for m in found)


def _read(gh: GitHubClient, slug: str) -> OrgReading:
    owner = slug.split("/", 1)[0]
    found = gh.read_file(f"{owner}/.github", ORG_FILE)
    text = found[0] if found else None
    config = client_from_env().read_file(slug, "hermes.yml")
    names = [n for n in teams_in(text, config[0] if config else None) if n.startswith(f"{owner}*")]
    teams = {n: members for n in names if (members := _members(gh, n)) is not None}
    return OrgReading(run_identity(), text, teams)


def _run(args: argparse.Namespace) -> int:
    token, path = os.environ.get("HERMES_TOKEN_LEITURA"), reading_path()
    if not token or path is None:
        sys.stdout.write("App Hermes Leitura não configurada: nada a ler\n")
        return ExitCode.PASS
    gh = client_from_env({"GITHUB_TOKEN": token})
    try:
        reading = _read(gh, repo_slug(args))
        write_private(path, json.dumps(reading.to_doc()))
    finally:
        _revoke(gh)
    where = "lido" if reading.org_text is not None else "não encontrado"
    sys.stdout.write(f"{ORG_FILE}: {where}; times: {', '.join(reading.teams) or 'nenhum'}\n")
    return ExitCode.PASS


def _revoke(gh: GitHubClient) -> None:
    try:
        gh.call("DELETE", "/installation/token")
    except GitHubError as error:
        sys.stderr.write(f"⚠ token de leitura não revogado agora (vence em 1 hora): {error}\n")


def register(sub: Any) -> None:
    """Adiciona ``hermes leitura``."""
    cmd = sub.add_parser("leitura", help="lê a org antes do passo que roda o código do PR")
    cmd.set_defaults(handler=_run, repo=".")
