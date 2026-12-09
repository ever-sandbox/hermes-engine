"""``hermes quebra-vidro``: audita o push da branch padrão (ADR 0036, seção 6).

Roda no job ``quebra-vidro`` do ``ci.yml``, fora do veredito. Só age com
``governanca.quebra_vidro`` no ``hermes-org.yml`` e no repositório governado: sem o ruleset, push
direto é o normal e não é emergência. Falha de leitura vira aviso, nunca reprova a entrega.
"""

import argparse
import json
import os
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from hermes.adapters.github import GitHubError, client_from_env
from hermes.adapters.worktree import write_output
from hermes.adapters.yaml_loader import ContractError, parse_contract
from hermes.contracts.org_config import HermesOrgConfig
from hermes.domain.findings import ExitCode
from hermes.entrypoints.event_context import org_text, run_url
from hermes.entrypoints.notify_commands import flush, outbox_for
from hermes.services.break_glass import Audited, AuditInput, PushedCommit, audit
from hermes.services.notifications import repo_text_config

__all__ = ["register"]


def _payload() -> dict[str, Any] | None:
    """Evento de push na branch padrão; qualquer outro evento = nada a auditar."""
    if os.environ.get("GITHUB_EVENT_NAME") != "push":
        return None
    payload: dict[str, Any] = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text())
    default = (payload.get("repository") or {}).get("default_branch")
    return payload if default and payload.get("ref") == f"refs/heads/{default}" else None


def _commits(payload: dict[str, Any]) -> list[PushedCommit]:
    return [
        PushedCommit(str(c["id"]), str(c.get("message") or "").split("\n", 1)[0])
        for c in payload.get("commits") or []
        if c.get("id") and c.get("distinct", True)
    ]


def _pusher(payload: dict[str, Any]) -> str:
    sender = (payload.get("sender") or {}).get("login")
    return str(sender or (payload.get("pusher") or {}).get("name") or "")


def _enabled(args: argparse.Namespace, slug: str) -> str | None:
    """Motivo de não auditar; ``None`` = auditar."""
    text, source = org_text(args, slug)
    if not text:
        return "sem hermes-org.yml"
    gov = parse_contract(text, source, HermesOrgConfig).governanca
    if gov.quebra_vidro is None:
        return "governanca.quebra_vidro não configurado na org"
    name = slug.split("/", 1)[1].lower()
    if name not in {r.lower() for r in gov.repositorios}:
        return "repositório fora de governanca.repositorios (sem ruleset, sem quebra-vidro)"
    return None


def _report(found: list[Audited]) -> str:
    if not found:
        return "quebra-vidro: todos os commits do push entraram com o Hermes CI verde\n"
    lines = [
        f"{'⚠ issue aberta' if a.created else 'issue já existia'}: {a.entry.sha[:7]} "
        f"({a.reason}) {a.url}"
        for a in found
    ]
    return "".join(f"{line}\n" for line in lines)


def _run(args: argparse.Namespace) -> int:
    payload = _payload()
    if payload is None:
        sys.stdout.write("quebra-vidro: só audita o push da branch padrão\n")
        return ExitCode.PASS
    slug = os.environ["GITHUB_REPOSITORY"]
    try:
        reason = _enabled(args, slug)
        if reason is not None:
            sys.stdout.write(f"quebra-vidro: nada a auditar ({reason})\n")
            return ExitCode.PASS
        path = Path(args.repo) / "hermes.yml"
        repo = repo_text_config(path.read_text(encoding="utf-8") if path.is_file() else None)
        outbox = outbox_for(args, slug, repo)
        data = AuditInput(_commits(payload), _pusher(payload), datetime.now(UTC), run_url())
        found = audit(client_from_env(), slug, data, outbox)
        lines = flush(args, outbox, slug)
    except (ContractError, GitHubError, OSError) as error:
        sys.stderr.write(f"⚠ quebra-vidro: auditoria não concluída: {error}\n")
        return ExitCode.INFRASTRUCTURE_ERROR
    text = _report(found) + "".join(f"{line}\n" for line in lines)
    sys.stdout.write(text)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary and found:
        write_output(Path(summary), f"## Quebra-vidro\n\n{text}", append=True)
    return ExitCode.PASS


def register(sub: Any) -> None:
    """Adiciona ``hermes quebra-vidro``."""
    cmd = sub.add_parser(
        "quebra-vidro",
        help="abre a issue de pós-mortem de commit que entrou sem o Hermes CI verde (ADR 0036)",
    )
    cmd.set_defaults(handler=_run)
    cmd.add_argument("--repo", type=Path, default=Path(), help="checkout da branch padrão")
    cmd.add_argument("--org", help="hermes-org.yml local (testes)")
