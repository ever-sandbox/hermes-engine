"""Métricas DORA e indicadores trunk-based (ADR 0035). Puro: recebe o que aconteceu, devolve os
números.

- **lead time**: do merge do PR de código na main até a mudança chegar a produção;
- **frequência de deploy**: entregas em produção (promoções) na janela;
- **taxa de falha**: rollbacks e hotfixes de produção sobre as entregas;
- **MTTR**: da entrega que falhou (a anterior ao rollback/hotfix) até a correção em produção.
"""

import math
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from enum import StrEnum

from hermes.domain.trunk import MainState, PrShape, TrunkMode, TrunkPolicy, trunk_findings

__all__ = [
    "Change",
    "Deploy",
    "DeployKind",
    "Stats",
    "failure_rate",
    "green_share",
    "restore_times",
    "stats",
    "would_block",
]

_HOUR = 3600
_DAY = 86_400


class DeployKind(StrEnum):
    """Como a produção mudou."""

    DELIVERY = "entrega"
    ROLLBACK = "rollback"
    HOTFIX = "hotfix"


@dataclass(frozen=True)
class Deploy:
    """Uma mudança de digest num ambiente de produção (um commit da main)."""

    commit: str
    at: int
    kind: DeployKind
    env: str


@dataclass(frozen=True)
class Change:
    """Um PR de código que entrou na main."""

    pr: int
    commit: str
    title: str
    merged: int
    lines: int
    production: int | None = None
    """Quando chegou a produção (``None``: ainda não chegou, ou não muda imagem)."""
    images: bool = True
    """Muda a imagem de algum target (só esses têm lead time)."""
    started: int | None = None
    """Data de autoria do commit mais antigo do PR (só com o GitHub)."""
    main_red: bool | None = None
    """A main estava vermelha quando o PR entrou (só com o GitHub)."""

    @property
    def lead_hours(self) -> float | None:
        """Horas do merge até produção."""
        return None if self.production is None else (self.production - self.merged) / _HOUR

    @property
    def age_days(self) -> int | None:
        """Dias de vida da branch no merge."""
        return None if self.started is None else max(0, self.merged - self.started) // _DAY


@dataclass(frozen=True)
class Stats:
    """Resumo de uma amostra."""

    median: float | None
    p90: float | None
    count: int


def _percentile(values: Sequence[float], q: float) -> float:
    ordered = sorted(values)
    rank = max(0, math.ceil(q * len(ordered)) - 1)
    return ordered[rank]


def stats(values: Iterable[float]) -> Stats:
    """Mediana e p90 (pelo método do posto mais próximo); vazio = sem números."""
    found = list(values)
    if not found:
        return Stats(None, None, 0)
    return Stats(round(_percentile(found, 0.5), 1), round(_percentile(found, 0.9), 1), len(found))


def failure_rate(deploys: Sequence[Deploy]) -> tuple[int, int]:
    """(correções, entregas): cada rollback/hotfix conta uma entrega que falhou."""
    fixes = sum(1 for d in deploys if d.kind is not DeployKind.DELIVERY)
    return fixes, sum(1 for d in deploys if d.kind is DeployKind.DELIVERY)


def restore_times(deploys: Sequence[Deploy]) -> list[float]:
    """Horas entre a entrega que falhou (a última antes, no mesmo ambiente) e a correção."""
    hours: list[float] = []
    for i, fix in enumerate(deploys):
        if fix.kind is DeployKind.DELIVERY:
            continue
        broke = next(
            (
                d
                for d in reversed(deploys[:i])
                if d.kind is DeployKind.DELIVERY and d.env == fix.env
            ),
            None,
        )
        if broke is not None:
            hours.append((fix.at - broke.at) / _HOUR)
    return hours


def green_share(points: Sequence[tuple[int, str | None]], end: int) -> float | None:
    """% do tempo com a main verde. ``points``: (data do commit, ``Hermes CI``) em ordem; cada
    estado vale até o próximo commit. Sem estado decidido = intervalo fora da conta."""
    green = total = 0
    for i, (at, state) in enumerate(points):
        until = points[i + 1][0] if i + 1 < len(points) else end
        if state not in {"success", "failure", "error"}:
            continue
        total += max(0, until - at)
        green += max(0, until - at) if state == "success" else 0
    return round(100 * green / total, 1) if total else None


def would_block(change: Change, policy: TrunkPolicy) -> frozenset[str]:
    """Regras TBD que teriam reprovado o PR em ``block`` (relatório dos dias de aviso)."""
    strict = TrunkPolicy(
        TrunkMode.BLOCK, policy.max_days, policy.max_lines, policy.ignore, TrunkMode.BLOCK
    )
    pr = PrShape(
        title=change.title,
        branch="",
        age_days=change.age_days,
        lines=change.lines,
        main=None if change.main_red is None else MainState(red=change.main_red),
    )
    return frozenset(f.rule_id for f in trunk_findings(strict, pr))
