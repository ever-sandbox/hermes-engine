"""Notificações no Teams (ADR 0024/0025): roteamento, avisos de merge e o envio final.

- A config vem do ``hermes-org.yml`` (``notificacoes.teams``), do ``hermes.yml`` e, nele, de
  ``targets`` (por target/contexto do monorepo); o mais específico vence, campo a campo.
- Os webhooks vêm dos secrets ``HERMES_TEAMS_WEBHOOK`` (canal ``padrao``) e
  ``HERMES_TEAMS_CANAIS`` (canais nomeados); sem nenhum, tudo fica desligado.
- Enviar nunca quebra a entrega: falha vira linha ``⚠`` (anotação no Actions). Canal sem
  webhook cai no ``padrao``, se houver.
"""

from collections.abc import Collection, Mapping

from hermes.adapters.github import GitHubError
from hermes.adapters.github_prs import PullRequests
from hermes.adapters.teams import CHANNELS_ENV, WEBHOOK_ENV, channels_from_env
from hermes.adapters.worktree import FileTree
from hermes.adapters.yaml_loader import ContractError, parse_contract
from hermes.contracts.org_config import HermesOrgConfig, TeamsNotifications
from hermes.contracts.repo_config import HermesRepoConfig
from hermes.domain.branding import Brand
from hermes.domain.notification_card import adaptive_card, teams_message
from hermes.domain.notification_routing import DEFAULT_CHANNEL, Routing
from hermes.domain.notifications import Notice, NoticeEvent, hotfix_merged, promoted
from hermes.services.outbox import Outbox, Sender
from hermes.services.overlays import digests_in, origins_in

__all__ = ["deliver", "merged_notice", "prepare_outbox", "repo_text_config", "routing_for"]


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


def routing_for(org_text: str | None, source: str, repo: HermesRepoConfig | None) -> Routing:
    """Preferências da org, do repo e de cada target/contexto do repo."""
    teams = repo.notificacoes.teams if repo is not None and repo.notificacoes else None
    if teams is None:
        return Routing(_org_prefs(org_text, source).prefs())
    targets = {key: prefs.prefs() for key, prefs in teams.targets.items()}
    return Routing(_org_prefs(org_text, source).prefs(), teams.prefs(), targets)


def prepare_outbox(
    env: Mapping[str, str], org_text: str | None, source: str, repo: HermesRepoConfig | None
) -> tuple[Outbox, list[str]]:
    """Caixa de saída desta execução e as linhas de log (sem secret, avisos de config)."""
    routing = routing_for(org_text, source, repo)
    events = routing.events()
    if not events:
        return Outbox(), []
    webhooks, notes = channels_from_env(env)
    if not webhooks:
        reason = f"secret {WEBHOOK_ENV} (ou {CHANNELS_ENV}) não configurado"
        return Outbox(), [*notes, f"notificações do Teams desligadas: {reason}"]
    channels: dict[str, Sender] = {name: hook.send for name, hook in webhooks.items()}
    return Outbox(events, channels, routing), notes


def _pick(outbox: Outbox, channel: str, warned: set[str]) -> tuple[Sender | None, str]:
    """Webhook do canal; sem ele, o ``padrao`` (avisa uma vez por canal)."""
    if channel in outbox.channels:
        return outbox.channels[channel], ""
    fallback = outbox.channels.get(DEFAULT_CHANNEL)
    if channel not in warned:
        warned.add(channel)
        tail = f"usando o {DEFAULT_CHANNEL}" if fallback else "aviso não enviado"
        return fallback, f"⚠ canal {channel} sem webhook em {CHANNELS_ENV}; {tail}"
    return fallback, ""


def _line(notice: Notice, channel: str, error: str | None) -> str:
    where = "" if channel == DEFAULT_CHANNEL else f" (canal {channel})"
    if error:
        return f"⚠ aviso '{notice.event}' não enviado ao Teams{where}: {error}"
    return f"aviso '{notice.event}' enviado ao Teams{where}"


def deliver(outbox: Outbox, brand: Brand, repo: str) -> list[str]:
    """Envia os avisos registrados, um card por canal; uma linha por card (``⚠`` se falhou)."""
    if not outbox.channels:
        return []
    lines: list[str] = []
    warned: set[str] = set()
    for notice in outbox.notices:
        for channel, part in outbox.routing.split(notice):
            send, note = _pick(outbox, channel, warned)
            lines += [note] if note else []
            if send is not None:
                error = send(teams_message(adaptive_card(brand, part, repo)))
                used = channel if channel in outbox.channels else DEFAULT_CHANNEL
                lines.append(_line(part, used, error))
    outbox.notices.clear()
    return lines


def _versions(tree: FileTree, env: str, touched: Collection[str]) -> list[tuple[str, str]]:
    """(target, texto) dos targets que o merge mudou: versão ou o começo do digest."""
    digests = {t: ref for t, ref in digests_in(tree, env).items() if t in touched}
    origins = origins_in(tree, env, digests)
    return [
        (t, f"{t} v{o.version}" if (o := origins.get(t)) and o.version else f"{t} {r.digest[7:19]}")
        for t, r in sorted(digests.items())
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
    prs: PullRequests,
    tree: FileTree,
    outbox: Outbox,
    env: str,
    head: tuple[str, bool, Collection[str]],
) -> None:
    """Aviso do merge de uma promoção (``promovido``) ou do PR urgente (``hotfix``).

    ``head``: SHA do commit, se ele é o merge de um hotfix e os targets que ele mudou (só eles
    entram no aviso: os outros do ambiente não são assunto deste merge).
    """
    sha, hotfix, touched = head
    if hotfix:
        if outbox.wants(NoticeEvent.HOTFIX):
            outbox.add(hotfix_merged(env, _versions(tree, env, touched)))
        return
    if outbox.wants(NoticeEvent.PROMOTED):
        notice: Notice = promoted(env, _versions(tree, env, touched), _approved_by(prs, sha))
        outbox.add(notice)
