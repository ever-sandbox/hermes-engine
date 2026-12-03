"""Uma linha do plano do ``hermes setup org`` e leituras que podem ser negadas."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from hermes.adapters.github import GitHubClient, GitHubError

__all__ = ["Step", "exists", "readable"]


@dataclass(frozen=True)
class Step:
    """Uma linha do plano. ``apply`` é ``None`` quando não há nada a fazer."""

    status: str  # ok | criar | atualizar | pular | pendente | recusado
    target: str
    detail: str
    apply: Callable[[], object] | None = None


def readable(gh: GitHubClient, path: str) -> tuple[bool, Any]:
    """(o token pode ver?, conteúdo). Só o 403 vira "não pode"; outra falha sobe."""
    try:
        return True, gh.get(path)
    except GitHubError as exc:
        if exc.status == 403:
            return False, None
        raise


def exists(gh: GitHubClient, path: str) -> bool | None:
    """O recurso existe? ``None`` se o token não puder ver (403)."""
    allowed, found = readable(gh, path)
    return found is not None if allowed else None
