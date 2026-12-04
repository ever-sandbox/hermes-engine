"""Quatro olhos: quem participou da mudança não é quem a aprova em produção (ADR 0030).

Puro. Logins do GitHub não diferenciam maiúsculas.
"""

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from enum import StrEnum

__all__ = [
    "REQUEST_TRAILER",
    "ApprovalState",
    "EyesMode",
    "PrPeople",
    "Push",
    "add_requesters",
    "judge",
    "request_message",
    "requesters_in",
]

REQUEST_TRAILER = "Pedido-por"
"""Rodapé do commit da branch do Hermes: quem disparou a promoção ou o rollback à mão."""


class EyesMode(StrEnum):
    """Quanto a org exige de quem aprova produção, aceite e hotfix."""

    ESTRITO = "estrito"
    """Não conta quem pediu, quem empurrou commit no PR nem quem escreveu código da entrega."""
    CRUZADO = "cruzado"
    """Como o estrito, mas quem escreveu código conta se **cada** commit tiver a aprovação de
    alguém que não o escreveu (duas pessoas que se revisam)."""
    SEM_AUTORIA = "sem_autoria"
    """Não conta quem pediu nem quem empurrou commit no PR; escrever o código não impede."""
    DESLIGADO = "desligado"
    """Só o autor do PR não conta."""


@dataclass(frozen=True)
class Push:
    """Um push na branch do PR, com o autor autenticado pelo GitHub."""

    actor: str
    after: str


def _fold(logins: Iterable[str]) -> frozenset[str]:
    return frozenset(x.casefold() for x in logins if x)


@dataclass(frozen=True)
class PrPeople:
    """Quem participou de um PR: pushes, autores dos commits e quem pediu."""

    pushers: frozenset[str] = frozenset()
    committers: frozenset[str] = frozenset()
    requesters: frozenset[str] = frozenset()
    asked: str = "a promoção"
    """O que ``requesters`` pediram."""

    def reason(self, login: str) -> str | None:
        """Por que a pessoa não conta neste PR, ou ``None``."""
        if login.casefold() in _fold(self.requesters):
            return f"pediu {self.asked}"
        if login.casefold() in _fold(self.pushers | self.committers):
            return "tem commit neste PR"
        return None


@dataclass(frozen=True)
class ApprovalState:
    """Aprovações que contam e as que não contam (pessoa -> motivo)."""

    valid: tuple[str, ...] = ()
    refused: Mapping[str, str] = field(default_factory=dict)

    @property
    def note(self) -> str:
        """Explicação das recusadas, para a mensagem do achado."""
        if not self.refused:
            return ""
        found = ", ".join(f"{who} ({why})" for who, why in sorted(self.refused.items()))
        return f" Aprovação que não conta (ADR 0030): {found}."


def _code_reason(login: str, code: Mapping[str, frozenset[str]]) -> str | None:
    wrote = sorted(sha for sha, authors in code.items() if login.casefold() in _fold(authors))
    return f"escreveu {wrote[0][:7]}" if wrote else None


def _crossed(approvers: Sequence[str], code: Mapping[str, frozenset[str]]) -> bool:
    """Cada commit tem a aprovação de alguém que não o escreveu?"""
    people = _fold(approvers)
    return all(people - _fold(authors) for authors in code.values())


def judge(
    approvers: Sequence[str],
    people: PrPeople,
    code: Mapping[str, frozenset[str]],
    mode: EyesMode,
) -> ApprovalState:
    """Separa as aprovações. ``code``: commit da entrega -> quem o escreveu."""
    if mode is EyesMode.DESLIGADO:
        return ApprovalState(tuple(approvers))
    refused = {a: why for a in approvers if (why := people.reason(a)) is not None}
    left = [a for a in approvers if a not in refused]
    if mode is EyesMode.SEM_AUTORIA or (mode is EyesMode.CRUZADO and _crossed(left, code)):
        return ApprovalState(tuple(left), refused)
    wrote = {a: why for a in left if (why := _code_reason(a, code)) is not None}
    return ApprovalState(tuple(a for a in left if a not in wrote), {**refused, **wrote})


def request_message(message: str, requesters: Iterable[str]) -> str:
    """Mensagem do commit com o rodapé de quem pediu (sem pedido, a mesma mensagem)."""
    lines = [f"{REQUEST_TRAILER}: {who}" for who in dict.fromkeys(requesters) if who]
    return "\n".join([message, "", *lines]) if lines else message


def add_requesters(message: str, names: Iterable[str]) -> str:
    """Mensagem com os rodapés que ainda faltam (ordem estável)."""
    cited = requesters_in(message)
    return request_message(message, sorted(n for n in names if n not in cited))


def requesters_in(message: str) -> frozenset[str]:
    """Logins nos rodapés ``Pedido-por`` de uma mensagem."""
    prefix = REQUEST_TRAILER.lower() + ":"
    lines = (line.strip() for line in message.splitlines())
    return frozenset(x[len(prefix) :].strip() for x in lines if x.lower().startswith(prefix))
