"""Notificações no Teams (ADR 0024): caixa de saída dos comandos e ``hermes notificar teste``.

A URL do webhook vem só do ambiente (``HERMES_TEAMS_WEBHOOK``, secret no Actions) e nunca é
impressa. Notificar nunca muda o código de saída da entrega.
"""

import argparse
import os
import sys
from pathlib import Path
from typing import Any

from hermes.adapters.github import GitHubError
from hermes.adapters.teams import WEBHOOK_ENV, webhook_from_env
from hermes.adapters.yaml_loader import ContractError
from hermes.contracts.repo_config import HermesRepoConfig
from hermes.domain.findings import ExitCode
from hermes.domain.notifications import ALL_EVENTS, failure, sample
from hermes.entrypoints.event_context import brand, org_text
from hermes.services.notifications import deliver, prepare_outbox, repo_text_config
from hermes.services.outbox import Outbox

__all__ = ["flush", "notify_failure", "outbox_for", "register"]


def outbox_for(args: argparse.Namespace, slug: str, repo: HermesRepoConfig | None) -> Outbox:
    """Caixa de saída desta execução (vazia se desligada; o motivo vai para o log)."""
    outbox, notes = prepare_outbox(os.environ, *org_text(args, slug), repo)
    for note in notes:
        sys.stdout.write(note + "\n")
    return outbox


def flush(args: argparse.Namespace, outbox: Outbox, slug: str) -> list[str]:
    """Envia o que foi registrado; devolve as linhas (``⚠`` quando um aviso não saiu)."""
    if not outbox.notices:
        return []
    return deliver(outbox, brand(*org_text(args, slug), slug), slug)


def notify_failure(args: argparse.Namespace, slug: str, detail: str) -> None:
    """Aviso ``falha`` do build/gates na main (``hermes status``). Nunca levanta exceção."""
    try:
        path = Path(args.repo) / "hermes.yml"
        text = path.read_text(encoding="utf-8") if path.is_file() else None
        outbox = outbox_for(args, slug, repo_text_config(text))
        outbox.add(failure("build e gates na main", detail))
        lines = flush(args, outbox, slug)
    except (ContractError, GitHubError, OSError) as error:
        lines = [f"⚠ aviso de falha não enviado ao Teams: {error}"]
    sys.stdout.write("".join(f"{line}\n" for line in lines))


def _test(args: argparse.Namespace) -> int:
    webhook, reason = webhook_from_env()
    if webhook is None:
        sys.stderr.write(f"✗ config: {reason}. Defina {WEBHOOK_ENV} sem ecoar o valor.\n")
        return ExitCode.CONFIG_ERROR
    slug = args.repositorio or os.environ.get("GITHUB_REPOSITORY", "acme/exemplo")
    outbox = Outbox(ALL_EVENTS, webhook.send)
    outbox.add(sample())
    lines = deliver(outbox, brand(*org_text(args, slug), slug), slug)
    failed = any(line.startswith("⚠") for line in lines)
    (sys.stderr if failed else sys.stdout).write("".join(f"{line}\n" for line in lines))
    return ExitCode.INFRASTRUCTURE_ERROR if failed else ExitCode.PASS


def register(sub: Any) -> None:
    """Adiciona ``hermes notificar teste``."""
    notify = sub.add_parser("notificar", help="notificações no Teams (ADR 0024)")
    actions = notify.add_subparsers(dest="acao", required=True)
    test = actions.add_parser("teste", help=f"envia um card de exemplo ao {WEBHOOK_ENV}")
    test.set_defaults(handler=_test)
    test.add_argument("--org", help="hermes-org.yml local (identidade no card)")
    test.add_argument("--repositorio", help="owner/repo mostrado no card (padrão: acme/exemplo)")
