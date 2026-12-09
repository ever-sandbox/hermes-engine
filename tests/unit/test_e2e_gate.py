"""Portão da tag: a Release só sai com E2E verde no commit da tag."""

from typing import Any

import pytest
from tools.e2e_gate import green_run

SHA = "a" * 40


def _run(**fields: Any) -> dict[str, Any]:
    return {"head_sha": SHA, "event": "workflow_dispatch", "conclusion": "success", **fields}


@pytest.mark.parametrize("event", ["workflow_dispatch", "schedule"])
def test_a_green_dispatch_or_nightly_run_on_the_sha_opens_the_gate(event: str) -> None:
    assert green_run([_run(event=event)], SHA) is not None


@pytest.mark.parametrize(
    "run",
    [
        _run(conclusion="failure"),
        _run(conclusion=None),
        _run(head_sha="b" * 40),
        _run(event="pull_request"),
    ],
)
def test_red_running_other_commit_or_pr_runs_keep_it_closed(run: dict[str, Any]) -> None:
    assert green_run([run], SHA) is None


def test_one_green_among_red_is_enough() -> None:
    assert green_run([_run(conclusion="failure"), _run()], SHA) is not None
