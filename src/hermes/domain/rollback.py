"""Rollback: o digest anterior de um overlay, a partir do seu histórico."""

from collections.abc import Iterable

__all__ = ["ROLLBACK_PREFIX", "is_rollback_commit", "previous_digest"]

ROLLBACK_PREFIX = "hermes: rollback"


def previous_digest(history: Iterable[str | None], current: str) -> str | None:
    """Primeiro digest diferente do atual, do mais recente para o mais antigo."""
    return next((d for d in history if d and d != current), None)


def is_rollback_commit(subject: str) -> bool:
    """Merge de rollback não abre promoção seguinte (a cadeia para até o próximo build)."""
    return subject.startswith(ROLLBACK_PREFIX)
