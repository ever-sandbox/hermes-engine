"""Notificações no Teams (ADR 0024/0025): caixa de saída dos comandos e ``hermes notificar
teste``.

As URLs vêm só do ambiente (``HERMES_TEAMS_WEBHOOK`` e ``HERMES_TEAMS_CANAIS``, secrets no
Actions) e nunca são impressas. Notificar nunca muda o código de saída da entrega.
"""

import argparse
import os
import sys
from pathlib import Path
from typing import Any

from hermes.adapters.git import GitError, GitRepo
from hermes.adapters.github import GitHubError
from hermes.adapters.teams import CHANNELS_ENV, WEBHOOK_ENV, channels_from_env
from hermes.adapters.yaml_loader import ContractError
from hermes.contracts.repo_config import HermesRepoConfig
from hermes.contracts.report import HermesReport
from hermes.domain.findings import ExitCode
from hermes.domain.notification_routing import DEFAULT_CHANNEL, Routing
from hermes.domain.notifications import ALL_EVENTS, Notice, NoticePrefs, failure, sample
from hermes.entrypoints.event_context import brand, org_text
from hermes.services.failed_targets import failure_scope
from hermes.services.notifications import (
    deliver,
    prepare_outbox,
    repo_text_config,
    routing_for,
)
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


def _failure_notices(args: argparse.Namespace, sha: str, detail: str) -> list[Notice]:
    """Um aviso para os targets que falharam e outro se algo falhou no repositório inteiro."""
    targets: tuple[str, ...] = ()
    repo_wide = True
    try:
        text = Path(args.report).read_text(encoding="utf-8")
        targets, repo_wide = failure_scope(HermesReport.model_validate_json(text), sha)
    except (OSError, ValueError) as error:
        sys.stdout.write(f"sem relatório para o aviso de falha: {type(error).__name__}\n")
    culprit = _culprit(args, sha)
    notices = [failure("testes na main", detail, targets, culprit)] if targets else []
    return (
        [*notices, failure("build e gates na main", detail, (), culprit)] if repo_wide else notices
    )


def _culprit(args: argparse.Namespace, sha: str) -> tuple[str, str] | None:
    """(commit, assunto) que falhou na main; sem o git, o aviso sai sem ele."""
    root = getattr(args, "repo", None)
    if root is None or not sha:
        return None
    try:
        return sha, GitRepo(root).subject(sha)
    except GitError:
        return None


def notify_failure(args: argparse.Namespace, slug: str, sha: str, detail: str) -> None:
    """Aviso ``falha`` do build/gates na main (``hermes status``). Nunca levanta exceção."""
    try:
        path = Path(args.repo) / "hermes.yml"
        text = path.read_text(encoding="utf-8") if path.is_file() else None
        outbox = outbox_for(args, slug, repo_text_config(text))
        for notice in _failure_notices(args, sha, detail):
            outbox.add(notice)
        lines = flush(args, outbox, slug)
    except (ContractError, GitHubError, OSError) as error:
        lines = [f"⚠ aviso de falha não enviado ao Teams: {error}"]
    sys.stdout.write("".join(f"{line}\n" for line in lines))


def _channel(args: argparse.Namespace, slug: str) -> str:
    """Canal pedido (``--canal``) ou o do target (``--target``) pelo hermes.yml e pela org."""
    if args.canal:
        return str(args.canal)
    if not args.target:
        return DEFAULT_CHANNEL
    path = Path(args.hermes_yml)
    text = path.read_text(encoding="utf-8") if path.is_file() else None
    routing = routing_for(*org_text(args, slug), repo_text_config(text))
    return routing.route(args.target).channel


def _test(args: argparse.Namespace) -> int:
    webhooks, notes = channels_from_env()
    sys.stderr.write("".join(f"{note}\n" for note in notes))
    slug = args.repositorio or os.environ.get("GITHUB_REPOSITORY", "acme/exemplo")
    channel = _channel(args, slug)
    webhook = webhooks.get(channel)
    if webhook is None:
        where = WEBHOOK_ENV if channel == DEFAULT_CHANNEL else f"{CHANNELS_ENV} (chave {channel})"
        sys.stderr.write(
            f"✗ config: canal {channel} sem webhook. Defina {where} sem ecoar o valor.\n"
        )
        return ExitCode.CONFIG_ERROR
    sys.stdout.write(f"canal {channel}" + (f" (target {args.target})\n" if args.target else "\n"))
    outbox = Outbox(ALL_EVENTS, {channel: webhook.send}, Routing(NoticePrefs(channel=channel)))
    outbox.add(sample(args.target or "apps-api"))
    lines = deliver(outbox, brand(*org_text(args, slug), slug), slug)
    failed = any(line.startswith("⚠") for line in lines)
    (sys.stderr if failed else sys.stdout).write("".join(f"{line}\n" for line in lines))
    return ExitCode.INFRASTRUCTURE_ERROR if failed else ExitCode.PASS


def register(sub: Any) -> None:
    """Adiciona ``hermes notificar teste``."""
    notify = sub.add_parser("notificar", help="notificações no Teams (ADR 0024/0025)")
    actions = notify.add_subparsers(dest="acao", required=True)
    test = actions.add_parser("teste", help="envia um card de exemplo a um canal do Teams")
    test.set_defaults(handler=_test)
    test.add_argument("--org", help="hermes-org.yml local (identidade e canal da org)")
    test.add_argument("--repositorio", help="owner/repo mostrado no card (padrão: acme/exemplo)")
    test.add_argument(
        "--canal", help=f"canal a testar (chave de {CHANNELS_ENV}; padrão: {DEFAULT_CHANNEL})"
    )
    test.add_argument("--target", help="testa o canal que este target usa (pelo hermes.yml)")
    test.add_argument("--hermes-yml", default="hermes.yml", help="hermes.yml usado com --target")
