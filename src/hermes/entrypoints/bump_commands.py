"""``hermes bump``: saída em anéis do engine nos repositórios da org (ADR 0036).

Lê o ``hermes-org.yml`` publicado no ``.github`` da org (ou ``--config``) e usa o ``GH_TOKEN``,
que precisa escrever nos repositórios, inclusive em ``.github/workflows`` (a App Hermes
Governança tem essas permissões). A política de tokens é a do ``hermes setup org``.
"""

import argparse
import os
import sys
from datetime import date
from pathlib import Path
from typing import Any

from hermes.adapters.github import GitHubClient, client_from_env
from hermes.adapters.github_prs import PullRequests
from hermes.adapters.yaml_loader import ContractError, parse_contract
from hermes.contracts.org_config import HermesOrgConfig
from hermes.domain.findings import ExitCode
from hermes.domain.rings import version_key
from hermes.entrypoints.tokens import ORG_FILE, setup_token_problem
from hermes.services.bump import BumpRequest, run_bump
from hermes.services.bump_revert import run_revert

__all__ = ["register"]


def _org_config(gh: GitHubClient, org: str, path: Path | None) -> HermesOrgConfig:
    if path is not None:
        return parse_contract(path.read_text(encoding="utf-8"), str(path), HermesOrgConfig)
    found = gh.read_file(f"{org}/.github", ORG_FILE)
    if found is None:
        msg = f"{org}/.github:{ORG_FILE} não encontrado; informe --config"
        raise ContractError(msg)
    return parse_contract(found[0], f"{org}/.github:{ORG_FILE}", HermesOrgConfig)


def _org_name(args: argparse.Namespace) -> str | None:
    return args.org or os.environ.get("GITHUB_REPOSITORY_OWNER")


def _run(args: argparse.Namespace) -> int:
    org = _org_name(args)
    if not org:
        sys.stderr.write("✗ config: informe --org ORG\n")
        return ExitCode.CONFIG_ERROR
    gh = client_from_env()
    dry_run = bool(args.dry_run)
    if not dry_run:
        actions = os.environ.get("GITHUB_TOKEN") if os.environ.get("GITHUB_ACTIONS") else None
        problem = setup_token_problem(gh, org, actions)
        if problem:
            sys.stderr.write(f"✗ token recusado: {problem}\n")
            return ExitCode.BLOCKED_BY_POLICY
    config = _org_config(gh, org, args.config)
    request = BumpRequest(org, config, date.today(), args.reverter or args.versao, dry_run)
    run = run_revert if args.reverter else run_bump
    report = run(gh, request, lambda slug: PullRequests(gh, slug))
    sys.stdout.write("\n".join(report.lines) + "\n")
    return report.code


def _version(text: str) -> str:
    if version_key(text) is None:
        msg = f"{text!r} não é hermes/vX.Y.Z"
        raise argparse.ArgumentTypeError(msg)
    return text


def register(sub: Any) -> None:
    """Adiciona ``hermes bump``."""
    cmd = sub.add_parser(
        "bump", help="abre o PR de bump do engine nos repositórios cujo anel chegou (ADR 0036)"
    )
    cmd.set_defaults(handler=_run)
    cmd.add_argument("--org", help="org do GitHub (padrão: GITHUB_REPOSITORY_OWNER)")
    cmd.add_argument("--config", type=Path, help="hermes-org.yml local (padrão: o do .github)")
    cmd.add_argument("--versao", type=_version, help="hermes/vX.Y.Z (padrão: a maior estável)")
    cmd.add_argument("--dry-run", action="store_true", help="só mostra o plano")
    cmd.add_argument(
        "--reverter",
        type=_version,
        metavar="VERSAO",
        help="volta para a versão anterior os repositórios que mergearam o bump desta versão",
    )
