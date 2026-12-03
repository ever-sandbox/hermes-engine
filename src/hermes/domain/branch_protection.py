"""Proteção das linhas de manutenção: ruleset desejado e conferência da proteção ativa.

A linha nunca vale com menos proteção que a main (ADR 0026). ``protection_gaps`` compara as
regras ativas das duas branches, como a API ``/rules/branches/<branch>`` as devolve.
"""

from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from hermes.domain.org_setup import REQUIRED_CHECK, GovernanceSpec, base_rules

__all__ = [
    "LINES_RULESET_NAME",
    "LINE_CHECK",
    "desired_lines_ruleset",
    "protection_gaps",
]

LINE_CHECK = "Hermes Linha"
"""Status que só um engine que conhece as linhas publica: engine antigo não libera o merge."""
LINES_RULESET_NAME = "hermes-linhas"

Rule = Mapping[str, Any]


def desired_lines_ruleset(spec: GovernanceSpec) -> dict[str, Any]:
    """Como o da main, em ``release/**``: PR, squash, ``Hermes CI`` + ``Hermes Linha``, branch em
    dia (no lugar da fila de merge, que o GitHub não aceita com curinga) e sem bypass."""
    checks = {
        "type": "required_status_checks",
        "parameters": {
            "strict_required_status_checks_policy": True,
            # A linha nasce do commit de uma tag; o engine confere o nascimento (LIN002).
            "do_not_enforce_on_create": True,
            "required_status_checks": [{"context": REQUIRED_CHECK}, {"context": LINE_CHECK}],
        },
    }
    return {
        "name": LINES_RULESET_NAME,
        "target": "branch",
        "enforcement": "active",
        "bypass_actors": [],
        "conditions": {
            "ref_name": {
                "include": ["refs/heads/release/*", "refs/heads/release/**/*"],
                "exclude": [],
            }
        },
        "rules": [*base_rules(spec), checks],
    }


def _params(rules: Iterable[Rule], kind: str) -> list[Mapping[str, Any]]:
    return [r.get("parameters") or {} for r in rules if r.get("type") == kind]


def _contexts(rules: Iterable[Rule]) -> set[str]:
    return {
        str(c.get("context"))
        for p in _params(rules, "required_status_checks")
        for c in p.get("required_status_checks") or []
    }


def _approvals(rules: Iterable[Rule]) -> int:
    counts = (p.get("required_approving_review_count") for p in _params(rules, "pull_request"))
    return max((int(c) for c in counts if c is not None), default=0)


_REQUIRED = ("deletion", "non_fast_forward", "required_linear_history", "pull_request")
_FLAGS = (
    "dismiss_stale_reviews_on_push",
    "require_code_owner_review",
    "require_last_push_approval",
    "required_review_thread_resolution",
)


def protection_gaps(line: Sequence[Rule], main: Sequence[Rule]) -> list[str]:
    """O que falta na proteção da linha para ser, no mínimo, a da main."""
    present = {r.get("type") for r in line}
    gaps = [f"regra {kind} ausente" for kind in _REQUIRED if kind not in present]
    wanted = _contexts(main) | {REQUIRED_CHECK, LINE_CHECK}
    gaps += [f"check obrigatório {c!r} ausente" for c in sorted(wanted - _contexts(line))]
    strict = "strict_required_status_checks_policy"
    if not any(p.get(strict) for p in _params(line, "required_status_checks")):
        gaps.append("branch em dia (strict) não exigida")
    if _approvals(line) < _approvals(main):
        gaps.append(f"exige {_approvals(line)} aprovação(ões) e a main exige {_approvals(main)}")
    for flag in _FLAGS:
        on_main = any(p.get(flag) for p in _params(main, "pull_request"))
        if on_main and not any(p.get(flag) for p in _params(line, "pull_request")):
            gaps.append(f"{flag} ligado na main e não na linha")
    return gaps
