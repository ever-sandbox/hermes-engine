from typing import Any

from hermes.domain.ci_event import facts_from_event, needs_verdict
from hermes.domain.org_setup import GovernanceSpec, contains, desired_ruleset

A, B = "a" * 40, "b" * 40


def test_pull_request_uses_pr_head_and_base() -> None:
    payload = {"pull_request": {"number": 7, "head": {"sha": A}, "base": {"sha": B}}}
    facts = facts_from_event("pull_request", payload, "c" * 40)
    assert (facts.head_sha, facts.base_sha, facts.pr_number) == (A, B, 7)


def test_merge_group_and_push() -> None:
    mg = facts_from_event("merge_group", {"merge_group": {"head_sha": A, "base_sha": B}}, "x")
    assert (mg.head_sha, mg.base_sha) == (A, B)
    push = facts_from_event("push", {"before": B}, A)
    assert (push.head_sha, push.base_sha) == (A, B)


def test_first_push_and_schedule_are_full_runs() -> None:
    assert facts_from_event("push", {"before": "0" * 40}, A).base_sha is None
    sched = facts_from_event("schedule", {}, A)
    assert (sched.event, sched.base_sha) == ("schedule", None)
    assert facts_from_event("workflow_dispatch", {}, A).event == "dispatch"


def test_needs_verdict_skipped_is_failure() -> None:
    assert needs_verdict({"plan": {"result": "success"}}) == []
    assert needs_verdict({"plan": {"result": "skipped"}}) == ["plan: skipped"]
    assert needs_verdict({}) != []


def test_ruleset_requires_hermes_ci_without_bypass() -> None:
    rs = desired_ruleset(GovernanceSpec(approvals=0, code_owners=True, merge_queue=False))
    assert rs["bypass_actors"] == []
    checks = next(r for r in rs["rules"] if r["type"] == "required_status_checks")
    assert checks["parameters"]["required_status_checks"] == [{"context": "Hermes CI"}]
    pr = next(r for r in rs["rules"] if r["type"] == "pull_request")
    assert pr["parameters"]["require_code_owner_review"] is False
    assert not any(r["type"] == "merge_queue" for r in rs["rules"])


def test_merge_queue_is_optional() -> None:
    rs = desired_ruleset(GovernanceSpec(approvals=1, code_owners=True, merge_queue=True))
    assert any(r["type"] == "merge_queue" for r in rs["rules"])


def test_contains_tolerates_api_defaults_but_not_differences() -> None:
    wanted: dict[str, Any] = {"a": 1, "rules": [{"type": "x"}, {"type": "y", "p": {"n": 0}}]}
    actual = {"a": 1, "id": 9, "rules": [{"type": "y", "p": {"n": 0, "extra": 1}}, {"type": "x"}]}
    assert contains(actual, wanted)
    assert not contains({**actual, "a": 2}, wanted)
    assert not contains({**actual, "rules": [{"type": "x"}]}, wanted)
