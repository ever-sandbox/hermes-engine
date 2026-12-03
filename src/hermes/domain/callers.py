"""O que os callers finos precisam repassar ao workflow do engine (ADR 0024/0025)."""

import re
from collections.abc import Collection

__all__ = ["TEAMS_SECRETS", "missing_teams_secrets"]

TEAMS_SECRETS = {
    "HERMES_TEAMS_WEBHOOK": "teams-webhook",
    "HERMES_TEAMS_CANAIS": "teams-canais",
}
"""Secret do GitHub -> secret do workflow reutilizável."""

_ENGINE_CALL = re.compile(r"^\s*uses:\s*\S+/\.github/workflows/\S+@\S+", re.MULTILINE)


def missing_teams_secrets(caller: str, wanted: Collection[str] = tuple(TEAMS_SECRETS)) -> list[str]:
    """Secrets do Teams que o caller não repassa (``secrets: inherit`` não serve: o nome muda)."""
    if not _ENGINE_CALL.search(caller):
        return []
    return [
        name
        for name in TEAMS_SECRETS
        if name in wanted
        and not re.search(
            rf"^\s*{TEAMS_SECRETS[name]}:\s*\$\{{\{{\s*secrets\.{name}\s*\}}\}}",
            caller,
            re.MULTILINE,
        )
    ]
