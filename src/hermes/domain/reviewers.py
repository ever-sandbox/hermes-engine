"""Quem é avisado num PR que espera aprovação: menções e pedidos de revisão.

Aprovadores vêm como ``usuario`` ou ``org*time``. No corpo do PR viram menções (``@usuario``,
``@org/time``); no pedido de revisão do GitHub, pessoas e times vão em listas separadas (o
time pelo slug, dentro da org do repositório). O autor do PR e quem não pode aprovar (por
exemplo, quem declarou o hotfix) ficam de fora: o GitHub nem aceita pedir revisão ao autor.
"""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass

__all__ = ["ReviewRequest", "mention", "mentions", "review_request"]

_TEAM = "*"


def mention(approver: str) -> str:
    """``usuario`` → ``@usuario``; ``org*time`` → ``@org/time`` (avisa o time no GitHub)."""
    return "@" + approver.replace(_TEAM, "/", 1)


def mentions(approvers: Sequence[str], fallback: str = "qualquer aprovador") -> str:
    """Lista de menções separada por vírgula, ou ``fallback`` se não há aprovadores."""
    return ", ".join(mention(a) for a in approvers) or fallback


@dataclass(frozen=True)
class ReviewRequest:
    """Pedido de revisão: logins e slugs de time (sem a org)."""

    users: tuple[str, ...] = ()
    teams: tuple[str, ...] = ()

    def __bool__(self) -> bool:
        return bool(self.users or self.teams)


def review_request(
    approvers: Sequence[str], org: str, excluded: Iterable[str] = ()
) -> ReviewRequest:
    """Pessoas e times a pedir revisão; times de outra org e ``excluded`` ficam de fora."""
    skip = {e.lower() for e in excluded}
    users: list[str] = []
    teams: list[str] = []
    for approver in approvers:
        owner, _, team = approver.partition(_TEAM)
        if team:
            if owner.lower() == org.lower() and team not in teams:
                teams.append(team)
        elif approver.lower() not in skip and approver not in users:
            users.append(approver)
    return ReviewRequest(tuple(users), tuple(teams))
