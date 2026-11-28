"""Taxonomia fechada de resultado de um check e proveniência de cache.

Adicionar um membro a qualquer enum deste módulo é mudança de contrato publicado
(afeta o ``hermes-report.json`` e o portal).
"""

from enum import StrEnum

__all__ = ["CacheStatus", "CheckStatus", "is_success"]


class CheckStatus(StrEnum):
    """Resultado de um check. Ausente, pulado sem motivo ou com zero testes nunca é sucesso."""

    PASSED = "passed"
    FAILED = "failed"
    ERROR = "error"
    SKIPPED_NOT_APPLICABLE = "skipped:not-applicable"
    SKIPPED_NOT_SELECTED = "skipped:not-selected"
    SKIPPED_INERT = "skipped:inert"
    BLOCKED = "blocked"
    WAIVED = "waived"


class CacheStatus(StrEnum):
    """Se o resultado veio de cache ou foi executado agora; independente de ``CheckStatus``."""

    REUSED = "reused"
    EXECUTED = "executed"
    UNKNOWN = "unknown"


_SUCCESS: frozenset[CheckStatus] = frozenset(
    {
        CheckStatus.PASSED,
        CheckStatus.WAIVED,
        CheckStatus.SKIPPED_NOT_APPLICABLE,
        CheckStatus.SKIPPED_NOT_SELECTED,
        CheckStatus.SKIPPED_INERT,
    }
)


def is_success(status: CheckStatus) -> bool:
    """Diz se o status deixa o gate passar. Pulos só contam quando têm motivo explícito."""
    return status in _SUCCESS
