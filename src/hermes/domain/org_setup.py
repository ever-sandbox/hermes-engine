"""Estado desejado da org (rulesets, variables) e comparação com o estado atual.

Puro: recebe dicionários já lidos da API e devolve o que precisa mudar. Quem aplica é o
serviço. Assim o plano do ``--dry-run`` e o que é aplicado são exatamente a mesma coisa.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from hermes.domain.break_glass import bypass_actor
from hermes.domain.findings import Finding, FindingClass, Severity

__all__ = [
    "REQUIRED_CHECK",
    "RULESET_NAME",
    "GovernanceSpec",
    "base_rules",
    "contains",
    "desired_org_ruleset",
    "desired_ruleset",
    "desired_tags_ruleset",
    "desired_variables",
    "effective_merge_queue",
    "ungoverned_finding",
]

REQUIRED_CHECK = "Hermes CI"
RULESET_NAME = "hermes-main"
ORG_RULESET_NAME = "hermes-org"
TAGS_RULESET_NAME = "hermes-tags"


@dataclass(frozen=True)
class GovernanceSpec:
    """O que a org exige no branch padrão dos repositórios governados."""

    approvals: int
    code_owners: bool
    merge_queue: bool
    emergency_team: int | None = None
    """ID do time do quebra-vidro (ADR 0036): o único bypass do ruleset da branch padrão."""


def _pull_request_rule(spec: GovernanceSpec) -> dict[str, Any]:
    return {
        "type": "pull_request",
        "parameters": {
            "required_approving_review_count": spec.approvals,
            "dismiss_stale_reviews_on_push": True,
            "require_code_owner_review": spec.code_owners and spec.approvals > 0,
            "require_last_push_approval": spec.approvals > 0,
            "required_review_thread_resolution": False,
        },
    }


def effective_merge_queue(org: bool, repo: bool | None, repo_allowed: bool) -> tuple[bool, str]:
    """Fila de merge do repo (ADR 0040): a do ``hermes.yml``, se a org deixar; senão, a da org.

    Devolve o valor e a nota do passo da governança (vazia quando vale a da org sem conflito)."""
    if repo is None or repo == org:
        return org, ""
    if not repo_allowed:
        state = "ligada" if org else "desligada"
        return org, f"; fila de merge {state} pela org (fila_de_merge do hermes.yml ignorado)"
    return repo, "; fila de merge " + ("ligada" if repo else "desligada") + " pelo hermes.yml"


def _merge_queue_rule() -> dict[str, Any]:
    return {
        "type": "merge_queue",
        "parameters": {
            "check_response_timeout_minutes": 60,
            "grouping_strategy": "ALLGREEN",
            # Um PR por vez: o grupo testado é exatamente "main atual + este PR" (o diff que as
            # regras de PR avaliam) e cada push na main traz um único commit, cujo assunto o
            # ``hermes promote`` usa para decidir a etapa seguinte.
            "max_entries_to_build": 1,
            "max_entries_to_merge": 1,
            "merge_method": "SQUASH",
            "min_entries_to_merge": 1,
            "min_entries_to_merge_wait_minutes": 1,
        },
    }


def base_rules(spec: GovernanceSpec) -> list[dict[str, Any]]:
    """Regras comuns à main e às linhas de manutenção (ADR 0026)."""
    return [
        {"type": "deletion"},
        {"type": "non_fast_forward"},
        {"type": "required_linear_history"},
        _pull_request_rule(spec),
    ]


def desired_ruleset(spec: GovernanceSpec) -> dict[str, Any]:
    """Ruleset do branch padrão: PR obrigatório, ``Hermes CI`` exigido. Bypass, só o time do
    quebra-vidro, se a org tiver um (ADR 0036)."""
    rules: list[dict[str, Any]] = [
        *base_rules(spec),
        {
            "type": "required_status_checks",
            "parameters": {
                "strict_required_status_checks_policy": False,
                "required_status_checks": [{"context": REQUIRED_CHECK}],
            },
        },
    ]
    if spec.merge_queue:
        rules.append(_merge_queue_rule())
    team = spec.emergency_team
    return {
        "name": RULESET_NAME,
        "target": "branch",
        "enforcement": "active",
        "bypass_actors": [] if team is None else [bypass_actor(team)],
        "conditions": {"ref_name": {"include": ["~DEFAULT_BRANCH"], "exclude": []}},
        "rules": rules,
    }


def desired_org_ruleset(spec: GovernanceSpec) -> dict[str, Any]:
    """Ruleset do repo ``.github``: PR obrigatório, sem bypass. Sem ``Hermes CI`` nem fila: o
    repo não roda o CI do Hermes."""
    return {
        "name": ORG_RULESET_NAME,
        "target": "branch",
        "enforcement": "active",
        "bypass_actors": [],
        "conditions": {"ref_name": {"include": ["~DEFAULT_BRANCH"], "exclude": []}},
        "rules": base_rules(spec),
    }


def desired_tags_ruleset() -> dict[str, Any]:
    """Tags de versão do engine: criar pode (quem já pode); mover e apagar, ninguém."""
    return {
        "name": TAGS_RULESET_NAME,
        "target": "tag",
        "enforcement": "active",
        "bypass_actors": [],
        "conditions": {"ref_name": {"include": ["refs/tags/hermes/v*"], "exclude": []}},
        "rules": [{"type": "deletion"}, {"type": "update"}, {"type": "non_fast_forward"}],
    }


def desired_variables(
    engine_repo: str, engine_ref: str, registry: str, runner: str
) -> Mapping[str, str]:
    """Variables da org que os workflows do Hermes leem (nada de valor fixo no código)."""
    return {
        "HERMES_ENGINE_REPO": engine_repo,
        "HERMES_ENGINE_REF": engine_ref,
        "HERMES_REGISTRY": registry,
        "HERMES_RUNNER": runner,
    }


def _list_contains(actual: list[Any], wanted: list[Any]) -> bool:
    return len(actual) == len(wanted) and all(any(contains(a, w) for a in actual) for w in wanted)


def contains(actual: Any, wanted: Any) -> bool:
    """``actual`` satisfaz ``wanted``: chaves extras em ``actual`` (defaults da API) são ok."""
    if isinstance(wanted, dict):
        return isinstance(actual, dict) and all(
            k in actual and contains(actual[k], v) for k, v in wanted.items()
        )
    if isinstance(wanted, list):
        return isinstance(actual, list) and _list_contains(actual, wanted)
    return bool(actual == wanted)


def ungoverned_finding(repo: str, governed: Sequence[str]) -> Finding | None:
    """GOV002 (aviso) quando ``repo`` não está em ``governanca.repositorios`` da org.

    Sem a governança, o ``hermes setup org`` não aplicou ruleset, ambientes nem auto-merge:
    o check não é obrigatório e as promoções automáticas não entram sozinhas. Nunca bloqueia.
    """
    if repo.lower() in {name.lower() for name in governed}:
        return None
    msg = (
        f"o repositório '{repo}' não está em governanca.repositorios do hermes-org.yml: "
        f"falta ruleset com o check obrigatório '{REQUIRED_CHECK}', ambientes, auto-merge e "
        "squash com o título do PR. Sem isso o check não protege a main e as promoções "
        "automáticas não entram sozinhas."
    )
    fix = (
        "Peça ao time da plataforma para incluir o repositório em governanca.repositorios e "
        "rodar hermes setup org --apply."
    )
    return Finding("GOV002", Severity.WARN, FindingClass.POLICY, msg, fix)
