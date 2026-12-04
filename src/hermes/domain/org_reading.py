"""O que o CI precisa ler da org com a App Hermes Leitura, lido antes do código do PR (ADR 0027)."""

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

__all__ = ["OrgReading", "teams_in"]

_TEAM = re.compile(r"(?<![\w-])([A-Za-z0-9][A-Za-z0-9-]*)\*([A-Za-z0-9][\w.-]*)")


def teams_in(*texts: str | None) -> tuple[str, ...]:
    """Times ``<org>*<time>`` citados nos textos."""
    found = {f"{org}*{team}" for text in texts for org, team in _TEAM.findall(text or "")}
    return tuple(sorted(found))


@dataclass(frozen=True)
class OrgReading:
    """Retrato lido por um passo sem código do PR, para um passo que não tem o token."""

    run: str
    """Execução e tentativa que leram: o retrato não vale para outra."""
    org_text: str | None
    teams: Mapping[str, frozenset[str]] = field(default_factory=dict)
    """``<org>*<time>`` -> membros ativos. Time que não pôde ser lido fica de fora."""

    def is_member(self, org: str, team: str, user: str) -> bool:
        """O usuário é membro ativo do time?"""
        members = self.teams.get(f"{org}*{team}", frozenset())
        return user.casefold() in {m.casefold() for m in members}

    def to_doc(self) -> dict[str, Any]:
        """Documento gravado entre os passos."""
        teams = {name: sorted(members) for name, members in self.teams.items()}
        return {"execucao": self.run, "org": self.org_text, "times": teams}

    @classmethod
    def from_doc(cls, doc: Mapping[str, Any]) -> "OrgReading":
        """Lê o documento de ``to_doc``."""
        teams = {str(n): frozenset(map(str, m)) for n, m in doc["times"].items()}
        text = doc["org"]
        return cls(str(doc["execucao"]), None if text is None else str(text), teams)
