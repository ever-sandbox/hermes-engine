"""Notificações no Teams (ADR 0024): quais eventos valem, avisos de merge e o envio final.

- A config vem do ``hermes-org.yml`` (``notificacoes.teams``) e, se houver, do ``hermes.yml``.
- O webhook vem do secret ``HERMES_TEAMS_WEBHOOK``; sem ele, tudo fica desligado.
- Enviar nunca quebra a entrega: falha vira linha ``⚠`` (anotação no Actions).
"""

from collections.abc import Mapping

from hermes.adapters.github import GitHubError
from hermes.adapters.github_prs import PullRequests
from hermes.adapters.teams import webhook_from_env
from hermes.adapters.worktree import Worktree
from hermes.adapters.yaml_loader import ContractError, parse_contract
from hermes.contracts.org_config import HermesOrgConfig, TeamsNotifications
from hermes.contracts.repo_config import HermesRepoConfig
from hermes.domain.branding import Brand
from hermes.domain.notification_card import adaptive_card, teams_message
from hermes.domain.notifications import (
    Notice,
    NoticeEvent,
    enabled_events,
    hotfix_merged,
    promoted,
)
from hermes.services.outbox import Outbox
from hermes.services.overlays import digests_in, origins_in

__all__ = ["deliver", "merged_notice", "prepare_outbox", "repo_text_config"]


def repo_text_config(text: str | None) -> HermesRepoConfig | None:
    """hermes.yml para ler só ``notificacoes``; inválido ou ausente = sem override."""
    if not text:
        return None
    try:
        return parse_contract(text, "hermes.yml", HermesRepoConfig)
    except ContractError:
        return None


def _org_prefs(org_text: str | None, source: str) -> TeamsNotifications:
    if not org_text:
        return TeamsNotifications()
    return parse_contract(org_text, source, HermesOrgConfig).notificacoes.teams


def prepare_outbox(
    env: Mapping[str, str], org_text: str | None, source: str, repo: HermesRepoConfig | None
) -> tuple[Outbox, list[str]]:
    """Caixa de saída desta execução e, se desligada por falta de secret, a linha de log."""
    teams = repo.notificacoes.teams if repo is not None and repo.notificacoes else None
    events = enabled_events(_org_prefs(org_text, source).prefs(), teams.prefs() if teams else None)
    if not events:
        return Outbox(), []
    webhook, reason = webhook_from_env(env)
    if webhook is None:
        return Outbox(), [f"notificações do Teams desligadas: {reason}"]
    return Outbox(events, webhook.send), []


def deliver(outbox: Outbox, brand: Brand, repo: str) -> list[str]:
    """Envia os avisos registrados; uma linha por aviso (``⚠`` quando não saiu)."""
    if outbox.send is None:
        return []
    lines: list[str] = []
    for notice in outbox.notices:
        error = outbox.send(teams_message(adaptive_card(brand, notice, repo)))
        lines.append(
            f"⚠ aviso '{notice.event}' não enviado ao Teams: {error}"
            if error
            else f"aviso '{notice.event}' enviado ao Teams"
        )
    outbox.notices.clear()
    return lines


def _versions(tree: Worktree, env: str) -> list[str]:
    digests = digests_in(tree, env)
    origins = origins_in(tree, env, digests)
    return [
        f"{t} v{o.version}" if (o := origins.get(t)) and o.version else f"{t} {d[7:19]}"
        for t, (_, d) in sorted(digests.items())
    ]


def _approved_by(prs: PullRequests, sha: str) -> list[str]:
    """Quem aprovou o PR que gerou o commit (melhor esforço: erro da API = desconhecido)."""
    try:
        number = prs.pr_for_commit(sha)
        if number is None:
            return []
        _, reviews = prs.author_and_reviews(number)
    except GitHubError:
        return []
    return sorted({user for user, state in reviews if state == "APPROVED"})


def merged_notice(
    prs: PullRequests, tree: Worktree, outbox: Outbox, env: str, head: tuple[str, bool]
) -> None:
    """Aviso do merge de uma promoção (``promovido``) ou do PR urgente (``hotfix``).

    ``head``: SHA do commit e se ele é o merge de um hotfix.
    """
    sha, hotfix = head
    if hotfix:
        if outbox.wants(NoticeEvent.HOTFIX):
            outbox.add(hotfix_merged(env, _versions(tree, env)))
        return
    if outbox.wants(NoticeEvent.PROMOTED):
        notice: Notice = promoted(env, _versions(tree, env), _approved_by(prs, sha))
        outbox.add(notice)
