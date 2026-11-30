import itertools

from hermes.domain.findings import FindingClass
from hermes.domain.levels import (
    Enforcement,
    Gate,
    GateMode,
    SecurityLevel,
    check_name,
    gates_for,
    resolve_security,
)

LEVELS = list(SecurityLevel)
RANK = {Enforcement.OFF: 0, Enforcement.OBSERVE: 1, Enforcement.BLOCK: 2}


def test_every_level_lists_every_gate() -> None:
    for level in LEVELS:
        assert set(gates_for(level)) == set(Gate)


def test_each_level_is_superset_of_previous() -> None:
    for lower, upper in itertools.pairwise(LEVELS):
        for gate in Gate:
            assert RANK[gates_for(upper)[gate]] >= RANK[gates_for(lower)[gate]], (gate, upper)


def test_compliance_and_secrets_always_block() -> None:
    for level in LEVELS:
        assert gates_for(level)[Gate.COMPLIANCE] is Enforcement.BLOCK
        assert gates_for(level)[Gate.SECRETS] is Enforcement.BLOCK


def test_gold_blocks_everything() -> None:
    assert set(gates_for(SecurityLevel.GOLD).values()) == {Enforcement.BLOCK}


def test_repo_can_tighten() -> None:
    result = resolve_security(
        SecurityLevel.BRONZE, GateMode.OBSERVE, SecurityLevel.GOLD, GateMode.BLOCK
    )
    assert (result.level, result.mode, result.findings) == (
        SecurityLevel.GOLD,
        GateMode.BLOCK,
        (),
    )


def test_repo_cannot_weaken_and_gets_non_waivable_policy_finding() -> None:
    result = resolve_security(
        SecurityLevel.SILVER, GateMode.BLOCK, SecurityLevel.WOOD, GateMode.OBSERVE
    )
    assert result.level is SecurityLevel.SILVER
    assert result.mode is GateMode.BLOCK
    assert len(result.findings) == 2
    assert all(f.finding_class is FindingClass.POLICY and not f.waivable for f in result.findings)


def test_observe_mode_keeps_compliance_and_secrets_blocking() -> None:
    result = resolve_security(
        SecurityLevel.WOOD, GateMode.OBSERVE, SecurityLevel.SILVER, GateMode.OBSERVE
    )
    gates = result.effective_gates()
    assert gates[Gate.SECRETS] is Enforcement.BLOCK
    assert gates[Gate.SAST] is Enforcement.OBSERVE
    assert gates[Gate.DAST] is Enforcement.OBSERVE
    assert gates[Gate.SBOM] is Enforcement.OBSERVE


def test_warn_mode_turns_blocking_gates_into_warnings() -> None:
    result = resolve_security(
        SecurityLevel.WOOD, GateMode.OBSERVE, SecurityLevel.SILVER, GateMode.WARN
    )
    gates = result.effective_gates()
    assert gates[Gate.SECRETS] is Enforcement.BLOCK
    assert gates[Gate.SAST] is Enforcement.WARN
    assert gates[Gate.SBOM] is Enforcement.OBSERVE  # já era só observar no nível
    assert Enforcement.WARN.severity.value == "warn"
    assert Enforcement.OBSERVE.severity.value == "info"


def test_check_name_is_stable_contract() -> None:
    assert check_name(Gate.SAST) == "Hermes CI / sast"


def test_image_build_blocks_at_every_level_but_follows_adoption_mode() -> None:
    for level in LEVELS:
        assert gates_for(level)[Gate.BUILD] is Enforcement.BLOCK
    warn = resolve_security(SecurityLevel.WOOD, GateMode.OBSERVE, SecurityLevel.WOOD, GateMode.WARN)
    assert warn.effective_gates()[Gate.BUILD] is Enforcement.WARN
