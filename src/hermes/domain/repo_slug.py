"""``owner/nome`` a partir do endereço do remote do git."""

import re

__all__ = ["slug_from_remote"]

_REMOTE = re.compile(
    r"^(?:https?://(?:[^@/\s]+@)?|ssh://(?:[^@/\s]+@)?|(?:[^@/\s]+@)?)"
    r"(?:www\.)?github\.com(?::\d+)?[:/]"
    r"(?P<owner>[A-Za-z0-9][A-Za-z0-9-]*)/(?P<name>[A-Za-z0-9._-]+?)(?:\.git)?/?$",
    re.I,
)


def slug_from_remote(url: str) -> str | None:
    """``owner/nome`` de um remote do github.com (https ou ssh); ``None`` se não for um."""
    match = _REMOTE.match(url.strip())
    return f"{match['owner']}/{match['name']}" if match else None
