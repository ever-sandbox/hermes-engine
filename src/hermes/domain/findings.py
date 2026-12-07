"""Achados (findings) e o código de saída derivado deles.

Códigos de saída, com precedência 4 > 2 > 3 > 1 > 0: erro de infraestrutura vence porque a
avaliação nem chegou a terminar; depois erro de config; depois bloqueio por política; depois
falha de check.
"""

import re
from collections.abc import Iterable
from dataclasses import dataclass
from enum import IntEnum, StrEnum

__all__ = [
    "AWAITING_RULES",
    "RULE_ID_PATTERN",
    "ExitCode",
    "Finding",
    "FindingClass",
    "Severity",
    "exit_code_for",
]

RULE_ID_PATTERN = r"^[A-Z]+[0-9]{3}$"
_RULE_ID = re.compile(RULE_ID_PATTERN)

AWAITING_RULES = frozenset({"PRD001", "ACE001", "HOT006", "GOV010"})
"""Bloqueios que não são erro: o PR espera alguém (aprovação, aceite UAT). Nada a corrigir no
código; o CI reavalia sozinho quando a pessoa aprova."""


class ExitCode(IntEnum):
    """Códigos de saída documentados, iguais em todo comando do Hermes."""

    PASS = 0
    CHECK_FAILED = 1
    CONFIG_ERROR = 2
    BLOCKED_BY_POLICY = 3
    INFRASTRUCTURE_ERROR = 4


class FindingClass(StrEnum):
    """Natureza do achado; define qual código de saída ele produz quando bloqueia."""

    VALIDATION = "validation"
    CONFIG = "config"
    POLICY = "policy"
    INFRASTRUCTURE = "infrastructure"


class Severity(StrEnum):
    """Peso do achado. Só ``block`` altera o código de saída."""

    INFO = "info"
    WARN = "warn"
    BLOCK = "block"


_CODE_BY_CLASS: dict[FindingClass, ExitCode] = {
    FindingClass.VALIDATION: ExitCode.CHECK_FAILED,
    FindingClass.CONFIG: ExitCode.CONFIG_ERROR,
    FindingClass.POLICY: ExitCode.BLOCKED_BY_POLICY,
    FindingClass.INFRASTRUCTURE: ExitCode.INFRASTRUCTURE_ERROR,
}

_PRECEDENCE: tuple[ExitCode, ...] = (
    ExitCode.INFRASTRUCTURE_ERROR,
    ExitCode.CONFIG_ERROR,
    ExitCode.BLOCKED_BY_POLICY,
    ExitCode.CHECK_FAILED,
)


@dataclass(frozen=True)
class Finding:
    """Um achado explicável: o que falhou, onde, por quê e como corrigir."""

    rule_id: str
    severity: Severity
    finding_class: FindingClass
    message: str
    fix: str
    location: str | None = None
    waivable: bool = True

    def __post_init__(self) -> None:
        if not _RULE_ID.match(self.rule_id):
            msg = f"rule_id inválido {self.rule_id!r}: use o formato {RULE_ID_PATTERN}."
            raise ValueError(msg)


def exit_code_for(findings: Iterable[Finding]) -> ExitCode:
    """Retorna o código de maior precedência entre os achados bloqueantes."""
    codes = {_CODE_BY_CLASS[f.finding_class] for f in findings if f.severity is Severity.BLOCK}
    return next((code for code in _PRECEDENCE if code in codes), ExitCode.PASS)
