"""Simulação do hermes-org.yml (ADR 0036, §5): diff puro da política efetiva de um repositório."""

from dataclasses import replace

from hermes.domain.branding import Brand
from hermes.domain.database import DatabasePolicy
from hermes.domain.levels import GateMode, SecurityLevel, resolve_security
from hermes.domain.loosening import CycleView, EnvView
from hermes.domain.org_simulation import (
    RepoOutcome,
    RepoPolicy,
    Simulation,
    TrunkEstimate,
    Verdict,
    flat_changes,
    needs_trunk_estimate,
    policy_changes,
    repo_outcome,
)
from hermes.domain.org_simulation_text import (
    MARKER,
    simulation_doc,
    simulation_markdown,
    summary_line,
)
from hermes.domain.schema_keys import unknown_keys
from hermes.domain.trunk import TrunkMode, TrunkPolicy

PROD = EnvView(production=True, approvers=frozenset({"lia"}), acceptors=frozenset({"lia"}))


def _policy(
    level: SecurityLevel = SecurityLevel.BRONZE,
    mode: GateMode = GateMode.WARN,
    **cycle: object,
) -> RepoPolicy:
    security = resolve_security(SecurityLevel.WOOD, GateMode.OBSERVE, level, mode)
    view = CycleView(envs={"prod": PROD}, **cycle)  # type: ignore[arg-type]
    return RepoPolicy(level, mode, security.effective_gates(), view, ring=2)


def test_same_policy_is_same() -> None:
    outcome = repo_outcome("loja", _policy(), _policy(), ())
    assert outcome.verdict is Verdict.SAME
    assert outcome.changes == outcome.loosens == outcome.tightens == ()


def test_trunk_block_without_estimate_is_a_risk_not_red() -> None:
    after = _policy(trunk=TrunkPolicy(mode=TrunkMode.BLOCK))
    outcome = repo_outcome("loja", _policy(), after, ())
    assert outcome.verdict is Verdict.CHANGES
    assert outcome.changes == ("trunk.modo: warn → block",)
    assert outcome.risks == ("TBD001/TBD002 passam a bloquear (não estimado)",)
    assert outcome.tightens == ("trunk",)
    assert outcome.loosens == ()


def test_trunk_block_with_blocked_prs_is_red() -> None:
    before, after = _policy(), _policy(trunk=TrunkPolicy(mode=TrunkMode.BLOCK))
    assert needs_trunk_estimate(before, after)
    estimate = TrunkEstimate(10, 3, {"TBD002": 3, "TBD001": 0}, 30)
    outcome = repo_outcome("loja", before, after, (), estimate)
    assert outcome.verdict is Verdict.RED
    assert outcome.red == ("3 de 10 PRs dos últimos 30 dias teriam sido reprovados (TBD002 3)",)


def test_trunk_block_with_clean_history_only_changes() -> None:
    after = _policy(trunk=TrunkPolicy(mode=TrunkMode.BLOCK))
    estimate = TrunkEstimate(4, 0, {}, 30, ages=False)
    outcome = repo_outcome("loja", _policy(), after, (), estimate)
    assert outcome.verdict is Verdict.CHANGES
    assert outcome.notes == (
        "0 de 4 PRs dos últimos 30 dias seriam reprovados; idade da branch não lida",
    )


def test_already_block_and_same_limits_needs_no_estimate() -> None:
    strict = TrunkPolicy(mode=TrunkMode.BLOCK)
    assert not needs_trunk_estimate(_policy(trunk=strict), _policy(trunk=strict))
    smaller = replace(strict, max_lines=200)
    assert needs_trunk_estimate(_policy(trunk=strict), _policy(trunk=smaller))


def test_security_floor_raise_shows_gates_and_newly_blocking() -> None:
    after = _policy(SecurityLevel.SILVER, GateMode.BLOCK)
    outcome = repo_outcome("loja", _policy(), after, ())
    assert "seguranca: bronze/warn → silver/block" in outcome.changes
    assert "gate sast: warn → block" in outcome.changes
    assert "gate vulnerability: off → block" in outcome.changes
    assert outcome.risks[0].startswith("gates passam a bloquear: sast, test, build")
    assert outcome.tightens == ("seguranca",)


def test_security_lowered_is_a_loosening() -> None:
    outcome = repo_outcome("loja", _policy(SecurityLevel.SILVER), _policy(), ())
    assert outcome.loosens[0] == "seguranca de silver/warn para bronze/warn"


def test_new_problem_is_red_and_old_problem_is_already_red() -> None:
    before = replace(_policy(), problems=("WAI002: velho",))
    after = replace(_policy(), problems=("WAI002: velho", "POL001: modo abaixo do mínimo"))
    outcome = repo_outcome("loja", before, after, ())
    assert outcome.verdict is Verdict.RED
    assert outcome.red == ("POL001: modo abaixo do mínimo",)
    assert outcome.already_red == ("WAI002: velho",)


def test_wider_approvers_and_lines_are_gov010_loosenings() -> None:
    wider = EnvView(production=True, approvers=frozenset(), acceptors=frozenset())
    after = replace(_policy(), cycle=CycleView(envs={"prod": wider}, lines=True))
    outcome = repo_outcome("loja", _policy(), after, ())
    assert "aprovadores de prod: lia → qualquer revisor" in outcome.changes
    assert "linhas de manutenção: não → sim" in outcome.changes
    assert "amplia os aprovadores de prod" in outcome.loosens
    assert "liga as linhas de manutenção" in outcome.loosens


def test_database_rules_block_is_a_risk() -> None:
    after = _policy(database=DatabasePolicy(rules=TrunkMode.BLOCK))
    outcome = repo_outcome("loja", _policy(), after, ())
    assert outcome.risks == ("DB001 a DB005 passam a bloquear (não estimado)",)
    assert outcome.tightens == ("banco",)


def test_ring_and_governance_are_plain_changes() -> None:
    after = replace(_policy(), ring=0, governed=True)
    assert policy_changes(_policy(), after) == {
        "anel": ["anel do engine: 2 → 0"],
        "governanca": ["governado (rulesets): não → sim"],
    }


def test_break_glass_team_is_a_governance_change() -> None:
    before = replace(_policy(), governed=True)
    after = replace(before, break_glass="hermes-emergencia")
    outcome = repo_outcome("loja", before, after, ())
    assert outcome.verdict is Verdict.CHANGES
    assert outcome.changes == ("quebra-vidro (bypass do ruleset): (vazio) → hermes-emergencia",)


def test_flat_changes_lists_only_what_differs() -> None:
    before = {"trunk": {"modo": None, "pr_linhas_max": None}, "runner": "x", "lista": ["a"]}
    after = {"trunk": {"modo": "block", "pr_linhas_max": None}, "runner": "x", "lista": ["a", "b"]}
    assert flat_changes(before, after) == ["lista: a → a, b", "trunk.modo: (vazio) → block"]


def test_flat_changes_skips_empty_map_that_gains_keys() -> None:
    before = {"hermes": {"aneis": {}}}
    after = {"hermes": {"aneis": {0: ["a", "b"]}}}
    assert flat_changes(before, after) == ["hermes.aneis.0: (vazio) → a, b"]


SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "version": {"type": "integer"},
        "governanca": {"$ref": "#/$defs/Gov"},
        "aneis": {"type": "object", "additionalProperties": {"type": "array"}},
    },
    "$defs": {
        "Gov": {
            "anyOf": [{"$ref": "#/$defs/GovObj"}, {"type": "null"}],
        },
        "GovObj": {
            "type": "object",
            "additionalProperties": False,
            "properties": {"repositorios": {"type": "array"}},
        },
    },
}


def test_unknown_keys_follow_refs_and_strictness() -> None:
    data = {
        "version": 1,
        "trunk": {"modo": "block"},
        "governanca": {"repositorios": [], "quatro_olhos": "cruzado"},
        "aneis": {0: ["loja"]},
    }
    assert unknown_keys(SCHEMA, data) == ["trunk", "governanca.quatro_olhos"]
    assert unknown_keys(SCHEMA, {"version": 1}) == []


def test_markdown_has_marker_summary_and_table() -> None:
    red = RepoOutcome("loja", Verdict.RED, red=("CFG001: o engine não conhece trunk",))
    risky = RepoOutcome(
        "api", Verdict.CHANGES, risks=("x (não estimado)",), loosens=("amplia os aprovadores",)
    )
    same = RepoOutcome("web", Verdict.SAME, already_red=("WAI002: velho",))
    sim = Simulation("acme", (same, risky, red), ("trunk.modo: (vazio) → block",))
    assert summary_line(sim) == (
        "3 repositórios: 1 ficariam vermelhos, 1 mudam de comportamento, 1 iguais "
        "(1 podem ficar vermelhos (não estimado); 1 já vermelhos hoje)"
    )
    text = simulation_markdown(sim, Brand(org="acme"))
    assert MARKER in text
    assert text.index("`loja`") < text.index("`api`") < text.index("`web`")
    assert "vermelho: CFG001: o engine não conhece trunk" in text
    assert "afrouxa (GOV010): amplia os aprovadores" in text
    assert "[!WARNING]" in text
    assert "trunk.modo: (vazio) → block" in text
    doc = simulation_doc(sim)
    assert doc["resumo"]["vermelho"] == 1
    assert [r["repositorio"] for r in doc["repositorios"]] == ["loja", "api", "web"]


def test_invalid_org_is_a_caution() -> None:
    sim = Simulation("acme", (RepoOutcome("loja", Verdict.RED, red=("inválido",)),), (), "erro")
    assert "[!CAUTION]" in simulation_markdown(sim, Brand())
