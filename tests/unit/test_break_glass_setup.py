"""``hermes setup org`` com ``governanca.quebra_vidro`` (ADR 0036): bypass do time no ruleset."""

from functools import partial
from typing import Any

from hermes.domain.org_setup import GovernanceSpec, desired_ruleset
from hermes.services.org_setup import plan_setup
from hermes.services.scaffold import BREAK_GLASS_CALLER_FILE
from tests.unit.org_fakes import FakeGitHub
from tests.unit.test_org_setup_service import ORG_YML, _state

ORG_BREAK_GLASS = ORG_YML + "  quebra_vidro: {time: hermes-emergencia}\n"
TEAM = {"/orgs/acme/teams/hermes-emergencia": {"id": 77, "slug": "hermes-emergencia"}}
CALLER = {f"file:acme/app:{BREAK_GLASS_CALLER_FILE}": "caller"}


def _steps(org_yml: str, **extra: Any) -> dict[str, Any]:
    gh = FakeGitHub(_state(**extra))
    return {s.target: s for s in plan_setup(gh, "acme", org_yml)}


def _bypass(step: Any) -> list[Any]:
    assert isinstance(step.apply, partial)
    found: list[Any] = step.apply.args[2]["bypass_actors"]
    return found


def test_without_break_glass_the_ruleset_has_no_bypass() -> None:
    steps = _steps(ORG_YML, **TEAM)
    assert _bypass(steps["acme/app ruleset"]) == []
    assert "time hermes-emergencia" not in steps
    assert "acme/app quebra-vidro" not in steps


def test_the_team_is_the_only_bypass_of_the_main_ruleset() -> None:
    steps = _steps(ORG_BREAK_GLASS, **TEAM, **CALLER)
    ruleset = steps["acme/app ruleset"]
    assert _bypass(ruleset) == [{"actor_id": 77, "actor_type": "Team", "bypass_mode": "always"}]
    assert "bypass do quebra-vidro" in ruleset.detail
    assert steps["time hermes-emergencia"].status == "ok"
    assert "acme/app quebra-vidro" not in steps


def test_missing_team_is_pending_and_the_ruleset_stays_without_bypass() -> None:
    steps = _steps(ORG_BREAK_GLASS, **CALLER)
    team = steps["time hermes-emergencia"]
    assert team.status == "pendente"
    assert "orgs/acme/teams" in team.detail
    assert team.apply is None
    assert _bypass(steps["acme/app ruleset"]) == []


def test_repo_without_the_audit_caller_is_pending() -> None:
    step = _steps(ORG_BREAK_GLASS, **TEAM)["acme/app quebra-vidro"]
    assert step.status == "pendente"
    assert BREAK_GLASS_CALLER_FILE in step.detail


def test_existing_ruleset_without_the_bypass_is_updated() -> None:
    old = desired_ruleset(GovernanceSpec(0, True, False))
    state = {
        "/repos/acme/app/rulesets": [{"id": 1, "name": "hermes-main"}],
        "/repos/acme/app/rulesets/1": {**old, "id": 1},
    }
    step = _steps(ORG_BREAK_GLASS, **TEAM, **CALLER, **state)["acme/app ruleset"]
    assert step.status == "atualizar"
    assert _bypass(step)[0]["actor_id"] == 77
