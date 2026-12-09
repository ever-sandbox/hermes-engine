import argparse
import json
import subprocess
from pathlib import Path
from typing import Any

import pytest

from hermes.domain.ci_event import (
    EventFacts,
    delivers,
    facts_from_event,
    needs_verdict,
    queue_pr_number,
)
from hermes.domain.org_setup import (
    GovernanceSpec,
    contains,
    desired_ruleset,
    effective_merge_queue,
)
from hermes.entrypoints.event_context import event_facts

A, B = "a" * 40, "b" * 40


def test_pull_request_uses_pr_head_and_base() -> None:
    payload = {"pull_request": {"number": 7, "head": {"sha": A}, "base": {"sha": B}}}
    facts = facts_from_event("pull_request", payload, "c" * 40)
    assert (facts.head_sha, facts.base_sha, facts.pr_number) == (A, B, 7)


def test_merge_group_and_push() -> None:
    mg = facts_from_event("merge_group", {"merge_group": {"head_sha": A, "base_sha": B}}, "x")
    assert (mg.head_sha, mg.base_sha, mg.pr_number) == (A, B, None)
    push = facts_from_event("push", {"before": B}, A)
    assert (push.head_sha, push.base_sha) == (A, B)


def test_first_push_and_schedule_are_full_runs() -> None:
    assert facts_from_event("push", {"before": "0" * 40}, A).base_sha is None
    sched = facts_from_event("schedule", {}, A)
    assert (sched.event, sched.base_sha) == ("schedule", None)
    assert facts_from_event("workflow_dispatch", {}, A).event == "dispatch"


def test_needs_verdict_skipped_is_failure() -> None:
    ok = {"result": "success"}
    assert needs_verdict({"plan": ok, "assinar": ok, "entrega": ok}, True) == []
    assert needs_verdict({"plan": {"result": "skipped"}, **OFF}, False) == ["plan: skipped"]
    assert needs_verdict({}, False) != []


OFF: dict[str, Any] = {"assinar": {"result": "skipped"}, "entrega": {"result": "skipped"}}


@pytest.mark.parametrize("result", ["skipped", "failure", "cancelled"])
def test_delivery_job_must_succeed_when_the_event_delivers(result: str) -> None:
    ok = {"result": "success"}
    needs = {"plan": ok, "assinar": ok, "entrega": {"result": result}}
    assert needs_verdict(needs, True) == [f"entrega: {result}"]


@pytest.mark.parametrize("result", ["success", "failure", "cancelled"])
def test_delivery_job_must_be_skipped_when_the_event_does_not_deliver(result: str) -> None:
    ok = {"result": "success"}
    assert needs_verdict({"plan": ok, **OFF}, False) == []
    needs = {"plan": ok, **OFF, "assinar": {"result": result}}
    assert needs_verdict(needs, False) == [f"assinar: {result}"]


@pytest.mark.parametrize("delivering", [True, False])
def test_missing_delivery_job_is_refused(delivering: bool) -> None:
    found = needs_verdict({"plan": {"result": "success"}}, delivering)
    assert found == ["assinar: ausente", "entrega: ausente"]


def test_only_default_branch_or_active_line_push_delivers() -> None:
    def push(ref: str) -> EventFacts:
        payload = {"ref": ref, "repository": {"default_branch": "main"}}
        return facts_from_event("push", payload, A)

    main, line = push("refs/heads/main"), push("refs/heads/release/api/1.2")
    assert delivers(main, False)
    assert (delivers(line, True), delivers(line, False)) == (True, False)
    assert not delivers(push("refs/heads/x"), True)
    assert not delivers(push("refs/tags/main"), True)
    pr = {"number": 1, "head": {"sha": A}, "base": {"sha": B, "ref": "main"}}
    assert not delivers(facts_from_event("pull_request", {"pull_request": pr}, A), True)
    assert not delivers(facts_from_event("workflow_dispatch", {}, A), True)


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


def test_merge_group_knows_the_queued_pr() -> None:
    ref = f"refs/heads/gh-readonly-queue/release/1.2/pr-42-{A}"
    payload = {"merge_group": {"head_sha": A, "base_sha": B, "head_ref": ref}}
    mg = facts_from_event("merge_group", payload, "x")
    assert (mg.event, mg.pr_number, mg.trusted) == ("merge_group", 42, False)
    assert queue_pr_number("refs/heads/feat/pr-42-x") is None


def test_effective_merge_queue() -> None:
    assert effective_merge_queue(True, None, True) == (True, "")
    assert effective_merge_queue(True, True, False) == (True, "")
    assert effective_merge_queue(False, True, True)[0] is True
    assert effective_merge_queue(True, False, True)[0] is False
    assert effective_merge_queue(True, False, False)[0] is True


def test_merge_queue_tests_one_pr_at_a_time() -> None:
    spec = GovernanceSpec(approvals=0, code_owners=False, merge_queue=True)
    queue = next(r for r in desired_ruleset(spec)["rules"] if r["type"] == "merge_queue")
    assert queue["parameters"]["max_entries_to_build"] == 1
    assert queue["parameters"]["max_entries_to_merge"] == 1


def test_fork_branch_never_looks_like_a_hermes_branch() -> None:
    def branch(ref: str, repo: dict[str, object] | None) -> str | None:
        pr = {
            "number": 1,
            "head": {"sha": "a", "ref": ref, "repo": repo},
            "base": {"sha": "b", "ref": "main", "repo": {"full_name": "acme/loja"}},
        }
        return facts_from_event("pull_request", {"pull_request": pr}, "a").pr_branch

    own = {"full_name": "acme/loja"}
    fork = {"full_name": "fulano/loja", "owner": {"login": "fulano"}}
    name = "hermes/rollback-prod-abc1234"
    assert branch(name, own) == name
    assert branch(name, fork) == f"fulano:{name}"
    assert branch(name, None) == f"fork:{name}"  # fork apagado
    # A declaração de hotfix tem regras próprias (HOT001 a HOT005) e continua valendo em fork.
    assert branch("hotfix/login", fork) == "hotfix/login"


def test_push_whose_before_left_the_history_is_a_first_push(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """O commit provisório do ``hermes novo`` some da main: o primeiro push roda tudo."""

    def git(*args: str) -> str:
        done = subprocess.run(["git", "-C", str(tmp_path), *args], check=True, capture_output=True)
        return done.stdout.decode().strip()

    git("init", "-q")
    git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", "a")
    head = git("rev-parse", "HEAD")
    event = tmp_path.parent / "event.json"
    monkeypatch.setenv("GITHUB_EVENT_NAME", "push")
    monkeypatch.setenv("GITHUB_EVENT_PATH", str(event))
    monkeypatch.setenv("GITHUB_SHA", head)
    args = argparse.Namespace(repo=tmp_path)
    for before, expected in ((A, None), (head, head)):
        event.write_text(json.dumps({"before": before, "ref": "refs/heads/main"}))
        assert event_facts(args).base_sha == expected
