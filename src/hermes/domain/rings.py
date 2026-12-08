"""Saída em anéis do engine (ADR 0036, seção 4): quando cada repositório recebe uma versão.

O anel 0 recebe no dia da tag. Cada anel seguinte espera ``espera_dias_uteis`` dias úteis
**depois do anel anterior** (com o padrão ``{1: 3, 2: 5}``: anel 1 na tag + 3, anel 2 na
tag + 8).

Dia útil é de segunda a sexta. **Não há calendário de feriados**: um feriado conta como dia útil.
Quem quiser mais folga aumenta a espera ou segura a saída (``hermes-segurar-anel``).
"""

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import date, timedelta
from enum import StrEnum

__all__ = [
    "BUMP_PREFIX",
    "DEFAULT_RING",
    "DEFAULT_WAITS",
    "HOLD_LABEL",
    "MAX_RING",
    "REVERT_PREFIX",
    "BumpStatus",
    "RepoBump",
    "RingSchedule",
    "add_business_days",
    "bump_branch",
    "decide",
    "is_stable",
    "latest_stable",
    "oldest",
    "revert_branch",
    "version_key",
]

DEFAULT_RING = 2
DEFAULT_WAITS: Mapping[int, int] = {1: 3, 2: 5}
MAX_RING = 9
HOLD_LABEL = "hermes-segurar-anel"
"""Issue aberta com esta etiqueta (no ``.github`` ou no engine) segura a saída."""
BUMP_PREFIX = "hermes/bump-"
REVERT_PREFIX = "hermes/reverter-bump-"

_SATURDAY = 5
_REF = re.compile(r"hermes/v(\d+)\.(\d+)\.(\d+)(?:-rc\.(\d+))?")


def version_key(ref: str) -> tuple[int, int, int, int, int] | None:
    """Chave de ordem de ``hermes/vX.Y.Z[-rc.N]`` (rc vem antes da estável); ``None`` se não é."""
    found = _REF.fullmatch(ref)
    if found is None:
        return None
    major, minor, patch, rc = found.groups()
    stable = (1, 0) if rc is None else (0, int(rc))
    return int(major), int(minor), int(patch), *stable


def is_stable(ref: str) -> bool:
    """``hermes/vX.Y.Z`` sem ``-rc``."""
    key = version_key(ref)
    return key is not None and key[3] == 1


def latest_stable(refs: Iterable[str]) -> str | None:
    """Maior versão estável entre as refs (tags do engine)."""
    stable = [r for r in refs if is_stable(r)]
    return max(stable, key=lambda r: version_key(r) or (0,), default=None)


def oldest(refs: Iterable[str]) -> str | None:
    """Menor versão entre as refs válidas (a que o repositório ainda usa em algum lugar)."""
    valid = [r for r in refs if version_key(r) is not None]
    return min(valid, key=lambda r: version_key(r) or (0,), default=None)


def bump_branch(ref: str) -> str:
    """Branch do PR de bump: ``hermes/bump-X.Y.Z`` (o ``hermes/*`` isenta das regras TBD)."""
    return BUMP_PREFIX + ref.removeprefix("hermes/v")


def revert_branch(ref: str) -> str:
    """Branch do PR que volta atrás de um bump."""
    return REVERT_PREFIX + ref.removeprefix("hermes/v")


def add_business_days(start: date, days: int) -> date:
    """``start`` mais ``days`` dias úteis (seg-sex, sem feriados). ``0`` é o próprio dia."""
    current, left = start, days
    while left > 0:
        current += timedelta(days=1)
        if current.weekday() < _SATURDAY:
            left -= 1
    return current


@dataclass(frozen=True)
class RingSchedule:
    """Anel de cada repositório e a espera de cada anel."""

    rings: Mapping[str, int] = field(default_factory=dict)
    """Nome do repositório (minúsculas) -> anel. Quem não está aqui fica no ``default``."""
    default: int = DEFAULT_RING
    waits: Mapping[int, int] = field(default_factory=lambda: dict(DEFAULT_WAITS))
    """Anel -> dias úteis depois do anel anterior (anel sem entrada não espera)."""

    def ring_of(self, repo: str) -> int:
        """Anel do repositório."""
        return self.rings.get(repo.lower(), self.default)

    def opens(self, ring: int, released: date) -> date:
        """Dia em que o anel recebe a versão lançada em ``released``."""
        total = sum(self.waits.get(k, 0) for k in range(1, ring + 1))
        return add_business_days(released, total)


class BumpStatus(StrEnum):
    """Situação de um repositório diante da versão alvo."""

    DUE = "devido"
    WAITING = "aguardando"
    CURRENT = "em dia"
    AHEAD = "à frente"
    UNKNOWN = "sem versão"


@dataclass(frozen=True)
class RepoBump:
    """Plano de um repositório: anel, de -> para, e quando."""

    repo: str
    ring: int
    current: str | None
    target: str
    opens: date
    status: BumpStatus


def _status(current: str | None, target: str, opens: date, today: date) -> BumpStatus:
    now, wanted = version_key(current or ""), version_key(target)
    if now is None or wanted is None:
        return BumpStatus.UNKNOWN
    if now == wanted:
        return BumpStatus.CURRENT
    if now > wanted:
        return BumpStatus.AHEAD
    return BumpStatus.DUE if today >= opens else BumpStatus.WAITING


def decide(
    repo: str,
    current: str | None,
    target: str,
    when: tuple[RingSchedule, date, date],
) -> RepoBump:
    """Plano do repositório. ``when``: (anéis, dia da tag, hoje)."""
    schedule, released, today = when
    ring = schedule.ring_of(repo)
    opens = schedule.opens(ring, released)
    return RepoBump(repo, ring, current, target, opens, _status(current, target, opens, today))
