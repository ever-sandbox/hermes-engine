"""Rollback: o digest anterior de um overlay, a partir do seu histórico."""

import re
from collections.abc import Iterable

__all__ = ["ROLLBACK_PREFIX", "is_rollback_commit", "is_rollback_digest", "previous_digest"]

ROLLBACK_PREFIX = "hermes: rollback"


def previous_digest(history: Iterable[str | None], current: str) -> str | None:
    """Primeiro digest diferente do atual, do mais recente para o mais antigo."""
    return next((d for d in history if d and d != current), None)


_ROLLBACK_SUBJECT = re.compile(r"^(hermes|chore\(hermes\)): rollback\b")


def is_rollback_commit(subject: str) -> bool:
    """Merge de rollback não abre promoção seguinte (a cadeia para até o próximo build).

    Aceita o título do PR e a mensagem do commit da branch: o squash de um PR com um único
    commit usa a mensagem do commit, não o título.
    """
    return bool(_ROLLBACK_SUBJECT.match(subject))


def is_rollback_digest(current: str, history: Iterable[str | None]) -> bool:
    """O digest atual já esteve antes neste overlay? Então é uma volta, não uma promoção."""
    return any(d == current for d in history)
