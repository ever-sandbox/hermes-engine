"""Environments que guardam as chaves das Apps (ADR 0027): branches aceitas e diferenças."""

from collections.abc import Mapping, Sequence
from typing import Any

__all__ = [
    "DELIVERY_ENV",
    "ENVIRONMENT_BODY",
    "GOVERNANCE_ENV",
    "LINE_PATTERNS",
    "policy_diff",
    "protected",
]

DELIVERY_ENV = "hermes-entrega"
GOVERNANCE_ENV = "hermes-governanca"
LINE_PATTERNS = ("release/*", "release/*/*")
"""Linhas ``release/X.Y`` e ``release/<alvo>/X.Y`` (no GitHub, ``*`` não casa com ``/``)."""
ENVIRONMENT_BODY: Mapping[str, Any] = {
    "wait_timer": 0,
    "reviewers": None,
    "deployment_branch_policy": {"protected_branches": False, "custom_branch_policies": True},
}
"""Só as branches listadas; sem revisores nem espera (a entrega é automática)."""
_HOLDS = frozenset({"required_reviewers", "wait_timer"})


def protected(environment: Mapping[str, Any] | None) -> bool:
    """O environment só aceita branches listadas e não espera ninguém?"""
    if environment is None:
        return False
    policy = environment.get("deployment_branch_policy") or {}
    rules = environment.get("protection_rules") or []
    return (
        policy.get("custom_branch_policies") is True
        and not policy.get("protected_branches")
        and not any(rule.get("type") in _HOLDS for rule in rules)
    )


def policy_diff(
    current: Sequence[Mapping[str, Any]], branches: Sequence[str]
) -> tuple[list[str], list[int]]:
    """(branches que faltam, IDs das políticas a apagar). Política de tag é sempre sobra."""
    kept = {
        str(p["name"])
        for p in current
        if p.get("type", "branch") == "branch" and p["name"] in branches
    }
    extra = [
        int(p["id"])
        for p in current
        if p.get("type", "branch") != "branch" or p["name"] not in branches
    ]
    return [b for b in branches if b not in kept], extra
