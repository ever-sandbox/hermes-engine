"""Leitura tolerante da API para a coleta da org: sem acesso vira ``None``, nunca um valor."""

from collections.abc import Callable
from typing import Any

from hermes.adapters.github import GitHubClient, GitHubError

__all__ = ["Json", "fetch", "fetch_list"]

Json = dict[str, Any]

# ``GitHubClient.get_all`` para nesta quantidade: a partir daí a lista pode estar cortada.
_LIST_LIMIT = 10_000


def fetch(read: Callable[[], Any], absent: Any = None) -> Any:
    """Lê da API: 404/409 (não existe, repo vazio) → ``absent``; 403 (sem acesso) → ``None``."""
    try:
        found = read()
    except GitHubError as exc:
        if exc.status == 409:
            return absent
        if exc.status == 403:
            return None
        raise
    return absent if found is None else found


def fetch_list(gh: GitHubClient, path: str, absent: Any = None) -> list[Any] | None:
    """Lista paginada inteira; ``None`` sem acesso ou se puder estar cortada."""
    found = fetch(lambda: gh.get_all(path), absent)
    return None if found is None or len(found) >= _LIST_LIMIT else list(found)
