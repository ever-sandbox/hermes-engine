"""O que os callers finos precisam repassar ao workflow do engine (ADR 0024/0025)."""

import re
from collections.abc import Collection

__all__ = [
    "TEAMS_SECRETS",
    "comment_permission",
    "deployments_permission",
    "missing_teams_secrets",
    "passes_secret",
]

TEAMS_SECRETS = {
    "HERMES_TEAMS_WEBHOOK": "teams-webhook",
    "HERMES_TEAMS_CANAIS": "teams-canais",
}
"""Secret do GitHub -> secret do workflow reutilizável."""

_ENGINE_CALL = re.compile(r"^\s*uses:\s*\S+/\.github/workflows/\S+@\S+", re.MULTILINE)


def passes_secret(caller: str, name: str) -> bool:
    """O caller repassa o secret com o mesmo nome? (O GitHub exige o repasse explícito; o valor
    do environment vence.)"""
    pattern = rf"^\s*{name}:\s*\$\{{\{{\s*secrets\.{name}\s*\}}\}}"
    return re.search(pattern, caller, re.MULTILINE) is not None


def comment_permission(caller: str) -> bool:
    """``pull-requests: write``: sem ela o GitHub recusa iniciar o workflow reutilizável."""
    return re.search(r"^\s*pull-requests:\s*write\b", caller, re.MULTILINE) is not None


def deployments_permission(caller: str) -> bool:
    """``deployments: read`` (ou ``write``): sem ela o GitHub recusa iniciar o workflow do engine
    desde que o job de entrega lê os Deployments (ADR 0031)."""
    return re.search(r"^\s*deployments:\s*(read|write)\b", caller, re.MULTILINE) is not None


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
