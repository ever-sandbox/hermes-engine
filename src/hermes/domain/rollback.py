"""Rollback: o digest anterior de um overlay, a partir do seu histórico."""

import re
from collections.abc import Collection, Iterable

__all__ = [
    "ROLLBACK_BRANCHES",
    "ROLLBACK_PREFIX",
    "is_promotion_commit",
    "is_rollback_commit",
    "is_rollback_digest",
    "previous_digest",
    "rollback_branch",
]

ROLLBACK_PREFIX = "hermes: rollback"
ROLLBACK_BRANCHES = "hermes/rollback-"
"""Prefixo das branches de PR de rollback."""


def rollback_branch(env: str, sha: str) -> str:
    """Branch do PR de rollback (o prefixo identifica rollbacks abertos do ambiente)."""
    return f"{ROLLBACK_BRANCHES}{env}-{sha[:7]}"


def previous_digest(
    history: Iterable[str | None], current: str, rejected: Collection[str] = ()
) -> str | None:
    """Primeiro digest diferente do atual e não rejeitado, do mais recente para o mais antigo."""
    return next((d for d in history if d and d != current and d not in rejected), None)


_ROLLBACK_SUBJECT = re.compile(r"^(hermes|chore\(hermes\)): rollback\b")


def is_rollback_commit(subject: str) -> bool:
    """Merge de rollback não abre promoção seguinte (a cadeia para até o próximo build).

    Aceita o título do PR e a mensagem do commit da branch: o squash de um PR com um único
    commit usa a mensagem do commit, não o título.
    """
    return bool(_ROLLBACK_SUBJECT.match(subject))


_PROMOTION_SUBJECT = re.compile(r"^(hermes|chore\(hermes\)): promover\b")


def is_promotion_commit(subject: str) -> bool:
    """Merge de PR de promoção do Hermes (título ou mensagem do commit da branch).

    Com o cache de conteúdo, uma promoção pode levar legitimamente um digest que o ambiente já
    usou (revert, ou só mudou o que fica fora do hash). Por isso o histórico de digests não
    serve para detectar rollback quando o commit é de promoção.
    """
    return bool(_PROMOTION_SUBJECT.match(subject))


def is_rollback_digest(current: str, history: Iterable[str | None]) -> bool:
    """O digest atual já esteve antes neste overlay? Então é uma volta, não uma promoção."""
    return any(d == current for d in history)
