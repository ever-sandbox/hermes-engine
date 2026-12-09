"""Notificações do Hermes (ADR 0024): eventos, preferências e o aviso de cada evento.

O Hermes conta no canal do time o que já sabe (PR aberto, merge, falha, release). Os nomes dos
eventos são estáveis: entram no ``hermes-org.yml`` e no ``hermes.yml``. Aqui não há IO; o card
do Teams é montado em ``notification_card`` e enviado por ``adapters/teams``.
"""

from collections.abc import Collection, Sequence
from dataclasses import dataclass, replace
from enum import StrEnum

from hermes.domain.break_glass import POSTMORTEM_HOURS, RESTORE_HOURS

__all__ = [
    "ALL_EVENTS",
    "Notice",
    "NoticeEvent",
    "NoticePrefs",
    "TargetItem",
    "approval_pending",
    "break_glass_used",
    "failure",
    "hotfix_merged",
    "hotfix_opened",
    "merge_pending",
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
    BREAK_GLASS = "quebra_vidro"


ALL_EVENTS = frozenset(NoticeEvent)


@dataclass(frozen=True)
class NoticePrefs:
    """Preferência de um nível (org, repo ou target). ``None`` = não escolheu (herda)."""

    on: bool = True
    events: tuple[NoticeEvent, ...] | None = None
    channel: str | None = None


Pair = tuple[str, str]

_MAX_TARGET_LINKS = 4
"""O Teams mostra poucos botões; o resto dos targets fica nos fatos."""


@dataclass(frozen=True)
class TargetItem:
    """O que o aviso diz de um target (ex.: ``loja-api v1.2.3``) e, se houver, o botão dele."""

    target: str
    text: str
    link: Pair | None = None


@dataclass(frozen=True)
class Notice:
    """Um aviso: evento, título, texto curto, fatos (rótulo, valor), links (rótulo, URL) e os
    targets que ele toca (``items``, mostrados como um fato ``items_label``).

    Sem ``items`` o aviso é do repositório inteiro. Com ``items``, o roteamento pode dividi-lo
    por canal (``only``): cada card mostra só os targets do seu canal.
    """

    event: NoticeEvent
    title: str
    text: str = ""
    facts: tuple[Pair, ...] = ()
    links: tuple[Pair, ...] = ()
    items: tuple[TargetItem, ...] = ()
    items_label: str = "Targets"

    @property
    def targets(self) -> tuple[str, ...]:
        """Targets que o aviso toca (vazio = repositório inteiro)."""
        return tuple(item.target for item in self.items)

    def with_link(self, label: str, url: str) -> "Notice":
        """O mesmo aviso com mais um botão (ex.: o PR que acabou de ser aberto)."""
        return replace(self, links=(*self.links, (label, url)))

    def with_targets(self, targets: Sequence[str]) -> "Notice":
        """O mesmo aviso tocando ``targets`` (se ainda não sabia quais)."""
        if self.items or not targets:
            return self
        return replace(self, items=tuple(TargetItem(t, t) for t in sorted(set(targets))))

    def only(self, targets: Collection[str]) -> "Notice":
        """O mesmo aviso só com os targets dados (um card por canal)."""
        return replace(self, items=tuple(i for i in self.items if i.target in targets))

    def shown_facts(self) -> tuple[Pair, ...]:
        """Fatos do card: o primeiro (ambiente/onde), os targets e o resto."""
        if not self.items:
            return self.facts
        joined = (self.items_label, _short(_names([i.text for i in self.items])))
        return (*self.facts[:1], joined, *self.facts[1:])

    def shown_links(self) -> tuple[Pair, ...]:
        """Botões do card: os do aviso e os dos primeiros targets."""
        own = [i.link for i in self.items if i.link is not None][:_MAX_TARGET_LINKS]
        return (*self.links, *own)


def _short(value: str) -> str:
    flat = " ".join(value.split())
    return flat if len(flat) <= _MAX_VALUE else flat[: _MAX_VALUE - 1] + "…"


def _facts(*pairs: tuple[str, str | None]) -> tuple[Pair, ...]:
    """Fatos sem os vazios, com valores de uma linha e tamanho limitado."""
    return tuple((label, _short(value)) for label, value in pairs if value)


def _names(names: Sequence[str]) -> str:
    return ", ".join(names)


def _items(targets: Sequence[str]) -> tuple[TargetItem, ...]:
    return tuple(TargetItem(t, t) for t in sorted(set(targets)))


def _versions(versions: Sequence[Pair]) -> tuple[TargetItem, ...]:
    """(target, texto) de cada versão, ex.: ``("loja-api", "loja-api v1.2.3")``."""
    return tuple(TargetItem(target, text) for target, text in versions)


def approval_pending(
    env: str, title: str, approvers: Sequence[str], kind: str, targets: Sequence[str] = ()
) -> Notice:
    """PR do Hermes esperando alguém: promoção, produção ou aceite da candidata."""
    who = _names(approvers) or "qualquer aprovador, exceto quem abriu o PR"
    return Notice(
        NoticeEvent.APPROVAL_PENDING,
        f"Aprovação pendente: {env}",
        f"{kind} esperando aprovação.",
        _facts(("Ambiente", env), ("PR", title), ("Quem aprova", who)),
        items=_items(targets),
    )


def merge_pending(env: str, title: str, targets: Sequence[str] = ()) -> Notice:
    """Promoção manual esperando o merge: não precisa de aprovação, só de alguém com escrita."""
    return Notice(
        NoticeEvent.APPROVAL_PENDING,
        f"Merge pendente: {env}",
        "Promoção manual esperando o merge.",
        _facts(
            ("Ambiente", env),
            ("PR", title),
            ("Quem faz o merge", "qualquer pessoa com escrita no repositório"),
        ),
        items=_items(targets),
    )


def promoted(env: str, versions: Sequence[Pair], approved_by: Sequence[str]) -> Notice:
    """Merge de uma promoção: o ambiente recebeu os digests do PR (``versions``: target, texto)."""
    return Notice(
        NoticeEvent.PROMOTED,
        f"Promovido para {env}",
        "O merge da promoção entrou; o ambiente aponta para os digests novos.",
        _facts(("Ambiente", env), ("Aprovado por", _names(approved_by) or None)),
        items=_versions(versions),
        items_label="Versões",
    )


def failure(
    where: str, detail: str, targets: Sequence[str] = (), culprit: Pair | None = None
) -> Notice:
    """Algo falhou na entrega (build/gates na main, smoke depois da promoção).

    Na main, ``culprit`` = (commit, assunto) que a deixou vermelha: o aviso diz como destravar
    (ADR 0035: enquanto a main está vermelha, só entram ``fix``/``revert``)."""
    sha, subject = culprit or ("", "")
    unlock = f"git revert {sha[:7]} num PR 'revert: ...', ou um PR 'fix: ...'" if sha else None
    return Notice(
        NoticeEvent.FAILURE,
        f"Falha: {where}",
        "A entrega parou aqui. Veja a execução para o detalhe.",
        _facts(
            ("Onde", where),
            ("Detalhe", detail),
            ("Commit", f"{sha[:7]} {subject}".strip() or None),
            ("Para destravar", unlock),
        ),
        items=_items(targets),
    )


def hotfix_opened(
    number: int, env: str, incident: str, declarant: str, approvers: Sequence[str]
) -> Notice:
    """PR urgente do hotfix aberto (ADR 0020). Os targets vêm dos overlays do PR."""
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


def hotfix_merged(env: str, versions: Sequence[Pair]) -> Notice:
    """Merge do PR urgente: o hotfix entrou em produção."""
    return Notice(
        NoticeEvent.HOTFIX,
        f"Hotfix em {env}",
        "O PR urgente entrou; lembre do pós-mortem no prazo.",
        _facts(("Ambiente", env)),
        items=_versions(versions),
        items_label="Versões",
    )


def rollback_opened(env: str, reason: str, targets: Sequence[str]) -> Notice:
    """PR de rollback aberto (manual ou por smoke que falhou)."""
    return Notice(
        NoticeEvent.ROLLBACK,
        f"Rollback aberto: {env}",
        "PR que devolve o ambiente ao digest anterior.",
        _facts(("Ambiente", env), ("Motivo", reason)),
        items=_items(targets),
    )


def rollback_done(env: str, targets: Sequence[str] = ()) -> Notice:
    """Merge do PR de rollback: a cadeia fica suspensa até o próximo build."""
    return Notice(
        NoticeEvent.ROLLBACK,
        f"Rollback executado: {env}",
        "O ambiente voltou ao digest anterior; a cadeia de promoção fica suspensa até o "
        "próximo build.",
        _facts(("Ambiente", env)),
        items=_items(targets),
    )


def released(env: str, releases: Sequence[tuple[str, str, str]]) -> Notice:
    """Tags e GitHub Releases criados depois da produção (``releases``: target, nome, URL)."""
    return Notice(
        NoticeEvent.RELEASE,
        f"Release em {env}",
        "Versões liberadas com tag e GitHub Release.",
        _facts(("Ambiente", env)),
        items=tuple(TargetItem(t, name, (f"Release {name}", url)) for t, name, url in releases),
        items_label="Versões",
    )


def break_glass_used(commit: str, actor: str, reason: str, issue_url: str) -> Notice:
    """Commit que entrou pelo quebra-vidro (ADR 0036): a issue de pós-mortem já está aberta."""
    return Notice(
        NoticeEvent.BREAK_GLASS,
        "Quebra-vidro usado",
        "Um commit entrou na branch padrão sem passar pelo Hermes. Voltar ao normal em até "
        f"{RESTORE_HOURS} horas; pós-mortem em até {POSTMORTEM_HOURS} horas.",
        _facts(("Commit", commit), ("Quem", actor), ("Motivo", reason)),
        links=(("Pós-mortem", issue_url),),
    )


def sample(target: str = "apps-api") -> Notice:
    """Aviso de teste (``hermes notificar teste``)."""
    return Notice(
        NoticeEvent.PROMOTED,
        "Teste de notificação",
        "Se você está lendo isto, o webhook do Teams está funcionando.",
        _facts(("Ambiente", "dev"), ("Aprovado por", "acme")),
        items=_versions([(target, f"{target} v1.2.3")]),
        items_label="Versões",
    )
