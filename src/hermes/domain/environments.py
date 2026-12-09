"""Environments que guardam as chaves das Apps (ADR 0027): branches aceitas e diferenças."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

__all__ = [
    "DELIVERY_ENV",
    "ENVIRONMENT_BODY",
    "GOVERNANCE_ENV",
    "LINE_PATTERNS",
    "PolicyPlan",
    "holds",
    "policy_diff",
    "policy_plan",
    "protected",
    "protection_body",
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


def holds(environment: Mapping[str, Any] | None) -> list[str]:
    """Revisores e espera do environment (travam a entrega automática; o Hermes não os tira)."""
    rules = (environment or {}).get("protection_rules") or []
    found = []
    for rule in rules:
        if rule.get("type") == "required_reviewers" and rule.get("reviewers"):
            found.append("revisores obrigatórios")
        elif rule.get("type") == "wait_timer" and rule.get("wait_timer"):
            found.append(f"espera de {rule['wait_timer']} min")
    return found


def protection_body(environment: Mapping[str, Any] | None) -> dict[str, Any]:
    """Corpo do PUT: só as branches listadas, mantendo revisores e espera que já existam.

    O PUT do GitHub troca tudo: sem repetir os revisores, eles somem."""
    body = dict(ENVIRONMENT_BODY)
    for rule in (environment or {}).get("protection_rules") or []:
        if rule.get("type") == "wait_timer" and rule.get("wait_timer"):
            body["wait_timer"] = rule["wait_timer"]
        if rule.get("type") == "required_reviewers" and rule.get("reviewers"):
            body["reviewers"] = [
                {"type": r.get("type"), "id": (r.get("reviewer") or {}).get("id")}
                for r in rule["reviewers"]
            ]
            if "prevent_self_review" in rule:
                body["prevent_self_review"] = rule["prevent_self_review"]
    return body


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


@dataclass(frozen=True)
class PolicyPlan:
    """O que muda nas políticas de deploy de um environment das Apps."""

    missing: list[str]
    """Branches que faltam (o Hermes cria)."""
    extra: list[int]
    """IDs de políticas que o Hermes criou e não valem mais (o Hermes apaga)."""
    foreign: list[str]
    """Políticas que o Hermes não cria (ficam; quem chama avisa)."""
    removed: list[str]
    """Nomes das políticas em ``extra`` (para o plano)."""


def policy_plan(current: Sequence[Mapping[str, Any]], branches: Sequence[str]) -> PolicyPlan:
    """Como :func:`policy_diff`, mas só apaga o que o Hermes cria: ``branches`` e as linhas
    (``LINE_PATTERNS``). Política de tag ou de outra branch é de outra pessoa: fica."""
    missing, extra = policy_diff(current, branches)
    ours = {*branches, *LINE_PATTERNS}
    by_id = {int(p["id"]): p for p in current}
    mine = [i for i in extra if _kind(by_id[i]) == "branch" and by_id[i]["name"] in ours]
    foreign = [f"{_kind(by_id[i])} {by_id[i]['name']}" for i in extra if i not in mine]
    return PolicyPlan(missing, mine, foreign, [str(by_id[i]["name"]) for i in mine])


def _kind(policy: Mapping[str, Any]) -> str:
    return str(policy.get("type", "branch"))
