"""``hermes org simular``: o que o ``hermes-org.yml`` proposto faria em cada repositório.

Roda no PR do repo ``.github`` (ADR 0036, §5) ou na máquina de quem propõe. Só lê o GitHub; o
``GH_TOKEN`` precisa ler o conteúdo dos repositórios da org (a App Hermes Leitura serve).
``--comentar`` publica o resultado no PR com o ``GITHUB_TOKEN`` da execução.
"""

import argparse
import json
import os
import sys
import time
from datetime import date
from pathlib import Path
from typing import Any

from hermes.adapters.git import GitRepo
from hermes.adapters.github import GitHubError, client_from_env
from hermes.adapters.github_prs import PullRequests
from hermes.adapters.worktree import write_output
from hermes.domain.findings import ExitCode
from hermes.domain.org_simulation_text import MARKER, simulation_doc, simulation_markdown
from hermes.entrypoints.event_context import brand
from hermes.services.org_simulation import SimulationRequest, org_version, simulate

__all__ = ["register"]


def _read(spec: str, repo: Path) -> tuple[str, str]:
    """Texto de um caminho ou de ``revisão:caminho`` (o arquivo na base do PR)."""
    path = Path(spec)
    if path.is_file():
        return path.read_text(encoding="utf-8"), spec
    rev, sep, rel = spec.partition(":")
    found = GitRepo(repo).read_file(rev, rel) if sep and rev and rel else None
    if found is None:
        msg = f"{spec}: não é arquivo nem revisão:caminho existente"
        raise FileNotFoundError(msg)
    return found, spec


def _org_name(args: argparse.Namespace) -> str | None:
    return args.org or os.environ.get("GITHUB_REPOSITORY_OWNER")


def _pr_number() -> int | None:
    path = os.environ.get("GITHUB_EVENT_PATH")
    if not path:
        return None
    payload: dict[str, Any] = json.loads(Path(path).read_text(encoding="utf-8"))
    number = (payload.get("pull_request") or {}).get("number")
    return int(number) if number else None


def _comment(body: str) -> None:
    """Cria ou atualiza o comentário do PR (um só, pelo marcador). Nunca reprova."""
    number, slug = _pr_number(), os.environ.get("GITHUB_REPOSITORY")
    token = os.environ.get("GITHUB_TOKEN")
    if number is None or not slug or not token:
        sys.stderr.write("⚠ sem PR, GITHUB_REPOSITORY ou GITHUB_TOKEN: comentário não publicado\n")
        return
    try:
        gh = client_from_env({"GITHUB_TOKEN": token})
        PullRequests(gh, slug).upsert_comment(number, MARKER, body)
    except GitHubError as error:
        sys.stderr.write(f"⚠ comentário não publicado: {error}\n")
        return
    sys.stderr.write(f"comentário da simulação atualizado no PR #{number}\n")


def _simulate(args: argparse.Namespace) -> int:
    org = _org_name(args)
    if not org:
        sys.stderr.write("✗ config: informe --org ORG\n")
        return ExitCode.CONFIG_ERROR
    before_text, before_source = _read(args.antes, args.repo)
    after_text, after_source = _read(args.depois, args.repo)
    after = org_version(after_text, after_source)
    request = SimulationRequest(
        org, org_version(before_text, before_source), after, date.today(), int(time.time())
    )
    sim = simulate(client_from_env(), request)
    identity = (after_text, after_source) if after.config else (before_text, before_source)
    markdown = simulation_markdown(sim, brand(*identity, f"{org}/.github"))
    doc = json.dumps(simulation_doc(sim), ensure_ascii=False, indent=2) + "\n"
    output = doc if args.json else markdown
    if args.saida:
        write_output(args.saida, output)
    sys.stdout.write(output)
    if args.comentar:
        _comment(markdown)
    return ExitCode.CONFIG_ERROR if sim.invalid else ExitCode.PASS


def register(sub: Any) -> None:
    """Adiciona ``hermes org simular``."""
    org = sub.add_parser("org", help="configuração da org (hermes-org.yml)")
    actions = org.add_subparsers(dest="action", required=True)
    cmd = actions.add_parser(
        "simular", help="simula um hermes-org.yml novo sobre os repositórios que usam o Hermes"
    )
    cmd.set_defaults(handler=_simulate)
    cmd.add_argument(
        "--antes", required=True, help="hermes-org.yml de hoje: caminho ou revisão:caminho"
    )
    cmd.add_argument("--depois", required=True, help="hermes-org.yml proposto (caminho)")
    cmd.add_argument("--org", help="org do GitHub (padrão: GITHUB_REPOSITORY_OWNER)")
    cmd.add_argument("--repo", type=Path, default=Path(), help="clone para ler revisão:caminho")
    cmd.add_argument("--json", action="store_true", help="saída em JSON")
    cmd.add_argument("--saida", type=Path, help="grava a saída (markdown ou JSON) neste arquivo")
    cmd.add_argument(
        "--comentar", action="store_true", help="publica o resultado como comentário do PR"
    )
