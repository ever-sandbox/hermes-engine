"""Notificações do Hermes (ADR 0024): eventos, preferências e o aviso de cada evento.

O Hermes conta no canal do time o que já sabe (PR aberto, merge, falha, release). Os nomes dos
eventos são estáveis: entram no ``hermes-org.yml`` e no ``hermes.yml``. Aqui não há IO; o card
do Teams é montado em ``notification_card`` e enviado por ``adapters/teams``.
"""

from collections.abc import Sequence
from dataclasses import dataclass, replace
from enum import StrEnum

__all__ = [
    "ALL_EVENTS",
    "Notice",
    "NoticeEvent",
    "NoticePrefs",
    "approval_pending",
    "enabled_events",
    "failure",
    "hotfix_merged",
    "hotfix_opened",
    "promoted",
    "released",
    "rollback_done",
    "rollback_opened",
    "sample",
]

_MAX_VALUE = 300
"""Fatos longos (motivo, lista de jobs) são cortados: o card não é relatório."""


class NoticeEvent(StrEnum):
    """Eventos que podem ser notificados (nomes estáveis, usados nos YAML)."""

    APPROVAL_PENDING = "aprovacao_pendente"
    PROMOTED = "promovido"
    FAILURE = "falha"
    HOTFIX = "hotfix"
    ROLLBACK = "rollback"
    RELEASE = "release"


ALL_EVENTS = frozenset(NoticeEvent)


@dataclass(frozen=True)
class NoticePrefs:
    """Preferência de um nível (org ou repo). ``events=None`` = não escolheu (herda/todos)."""

    on: bool = True
    events: tuple[NoticeEvent, ...] | None = None


def enabled_events(org: NoticePrefs, repo: NoticePrefs | None) -> frozenset[NoticeEvent]:
    """Eventos ligados: a org pode desligar tudo; a lista do repo, se houver, vale sobre a da
    org; sem lista em nenhum dos dois, todos os eventos."""
    if not org.on or (repo is not None and not repo.on):
        return frozenset()
    chosen = repo.events if repo is not None and repo.events is not None else org.events
    return ALL_EVENTS if chosen is None else frozenset(chosen)


Pair = tuple[str, str]


@dataclass(frozen=True)
class Notice:
    """Um aviso: evento, título, texto curto, fatos (rótulo, valor) e links (rótulo, URL)."""

    event: NoticeEvent
    title: str
    text: str = ""
    facts: tuple[Pair, ...] = ()
    links: tuple[Pair, ...] = ()

    def with_link(self, label: str, url: str) -> "Notice":
        """O mesmo aviso com mais um botão (ex.: o PR que acabou de ser aberto)."""
        return replace(self, links=(*self.links, (label, url)))


def _short(value: str) -> str:
    flat = " ".join(value.split())
    return flat if len(flat) <= _MAX_VALUE else flat[: _MAX_VALUE - 1] + "…"


def _facts(*pairs: tuple[str, str | None]) -> tuple[Pair, ...]:
    """Fatos sem os vazios, com valores de uma linha e tamanho limitado."""
    return tuple((label, _short(value)) for label, value in pairs if value)


def _names(names: Sequence[str]) -> str:
    return ", ".join(names)


def approval_pending(env: str, title: str, approvers: Sequence[str], kind: str) -> Notice:
    """PR do Hermes esperando alguém: promoção, produção ou aceite da candidata."""
    who = _names(approvers) or "qualquer revisor (exceto o autor)"
    return Notice(
        NoticeEvent.APPROVAL_PENDING,
        f"Aprovação pendente: {env}",
        f"{kind} esperando revisão.",
        _facts(("Ambiente", env), ("PR", title), ("Quem aprova", who)),
    )


def promoted(env: str, versions: Sequence[str], approved_by: Sequence[str]) -> Notice:
    """Merge de uma promoção: o ambiente recebeu os digests do PR."""
    return Notice(
        NoticeEvent.PROMOTED,
        f"Promovido para {env}",
        "O merge da promoção entrou; o ambiente aponta para os digests novos.",
        _facts(
            ("Ambiente", env),
            ("Versões", _names(versions)),
            ("Aprovado por", _names(approved_by) or None),
        ),
    )


def failure(where: str, detail: str) -> Notice:
    """Algo falhou na entrega (build/gates na main, smoke depois da promoção)."""
    return Notice(
        NoticeEvent.FAILURE,
        f"Falha: {where}",
        "A entrega parou aqui. Veja a execução para o detalhe.",
        _facts(("Onde", where), ("Detalhe", detail)),
    )


def hotfix_opened(
    number: int, env: str, incident: str, declarant: str, approvers: Sequence[str]
) -> Notice:
    """PR urgente do hotfix aberto (ADR 0020)."""
    return Notice(
        NoticeEvent.HOTFIX,
        f"Hotfix {number} aguardando aprovação",
        f"Correção urgente pronta para {env}.",
        _facts(
            ("Ambiente", env),
            ("Incidente", incident),
            ("Declarado por", declarant),
            ("Quem aprova", _names(approvers)),
        ),
    )


def hotfix_merged(env: str, versions: Sequence[str]) -> Notice:
    """Merge do PR urgente: o hotfix entrou em produção."""
    return Notice(
        NoticeEvent.HOTFIX,
        f"Hotfix em {env}",
        "O PR urgente entrou; lembre do pós-mortem no prazo.",
        _facts(("Ambiente", env), ("Versões", _names(versions))),
    )


def rollback_opened(env: str, reason: str, targets: Sequence[str]) -> Notice:
    """PR de rollback aberto (manual ou por smoke que falhou)."""
    return Notice(
        NoticeEvent.ROLLBACK,
        f"Rollback aberto: {env}",
        "PR que devolve o ambiente ao digest anterior.",
        _facts(("Ambiente", env), ("Motivo", reason), ("Targets", _names(targets))),
    )


def rollback_done(env: str) -> Notice:
    """Merge do PR de rollback: a cadeia fica suspensa até o próximo build."""
    return Notice(
        NoticeEvent.ROLLBACK,
        f"Rollback executado: {env}",
        "O ambiente voltou ao digest anterior; a cadeia de promoção fica suspensa até o "
        "próximo build.",
        _facts(("Ambiente", env)),
    )


def released(env: str, releases: Sequence[Pair]) -> Notice:
    """Tags e GitHub Releases criados depois da produção (``releases``: nome, URL)."""
    names = [name for name, _ in releases]
    notice = Notice(
        NoticeEvent.RELEASE,
        f"Release em {env}",
        "Versões liberadas com tag e GitHub Release.",
        _facts(("Ambiente", env), ("Versões", _names(names))),
    )
    for name, url in releases[:4]:  # o Teams mostra poucos botões; o resto fica nos fatos
        notice = notice.with_link(f"Release {name}", url)
    return notice


def sample() -> Notice:
    """Aviso de teste (``hermes notificar teste``)."""
    return Notice(
        NoticeEvent.PROMOTED,
        "Teste de notificação",
        "Se você está lendo isto, o webhook do Teams está funcionando.",
        _facts(("Ambiente", "dev"), ("Versões", "apps-api v1.2.3"), ("Aprovado por", "acme")),
    )
