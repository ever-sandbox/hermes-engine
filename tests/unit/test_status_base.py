"""``Hermes CI`` só é publicado para o que foi avaliado contra a branch padrão (ou linha ligada)."""

import json
from pathlib import Path
from typing import Any

import pytest

from hermes.adapters.worktree import read_template
from hermes.domain.ci_event import DELIVERED, facts_from_event
from hermes.domain.findings import ExitCode
from hermes.entrypoints import cli, event_context, platform_commands

SHA = "a" * 40
REPO = {"repository": {"default_branch": "main"}}


def _pr(base: str) -> dict[str, Any]:
    pr = {"number": 7, "head": {"sha": SHA, "ref": "feat/x"}, "base": {"sha": "b" * 40}}
    return {**REPO, "pull_request": {**pr, "base": {"sha": "b" * 40, "ref": base}}}


def _group(base: str) -> dict[str, Any]:
    ref = f"refs/heads/gh-readonly-queue/{base}/x"
    return {
        **REPO,
        "merge_group": {
            "head_sha": SHA,
            "base_sha": "b" * 40,
            "head_ref": ref,
            "base_ref": f"refs/heads/{base}",
        },
    }


def _push(ref: str) -> dict[str, Any]:
    return {**REPO, "ref": ref, "before": "b" * 40, "after": SHA}


CASES = [
    ("pull_request", _pr("main"), True),
    ("pull_request_review", _pr("main"), True),
    ("pull_request", _pr("outra"), False),
    ("pull_request_review", _pr("outra"), False),
    ("merge_group", _group("main"), True),
    ("merge_group", _group("outra"), False),
    ("push", _push("refs/heads/main"), True),
    ("push", _push("refs/heads/outra"), False),
    ("push", _push("refs/tags/main"), False),
    ("workflow_dispatch", {**REPO, "ref": "refs/heads/main"}, True),
    ("workflow_dispatch", {**REPO, "ref": "refs/heads/outra"}, False),
    ("schedule", {}, False),
]


@pytest.mark.parametrize(("event", "payload", "ok"), CASES)
def test_only_the_default_branch_counts(event: str, payload: dict[str, Any], ok: bool) -> None:
    assert facts_from_event(event, payload, SHA).targets_default is ok


class Hub:
    def __init__(self) -> None:
        self.statuses: list[tuple[str, str]] = []

    def call(self, method: str, path: str, body: dict[str, Any]) -> None:
        self.statuses.append((body["context"], body["state"]))


@pytest.mark.parametrize("result", ["success", "failure"])
@pytest.mark.parametrize("base", ["main", "outra"])
def test_status_command(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, base: str, result: str
) -> None:
    hub, event = Hub(), tmp_path / "event.json"
    event.write_text(json.dumps(_pr(base)))
    for module in (platform_commands, event_context):
        monkeypatch.setattr(module, "client_from_env", lambda *_: hub)
    monkeypatch.setenv("GITHUB_EVENT_NAME", "pull_request")
    monkeypatch.setenv("GITHUB_EVENT_PATH", str(event))
    monkeypatch.setenv("GITHUB_SHA", SHA)
    monkeypatch.setenv("GITHUB_REPOSITORY", "acme/loja")
    off = {"result": "skipped"}
    needs = {"plan": {"result": result}, "assinar": off, "entrega": off}
    monkeypatch.setenv("NEEDS_JSON", json.dumps(needs))
    code = cli.main(["status", "--repo", str(tmp_path)])
    assert code == (ExitCode.PASS if result == "success" else ExitCode.CHECK_FAILED)
    assert hub.statuses == ([("Hermes CI", result)] if base == "main" else [])


@pytest.mark.parametrize(("event", "text"), [("push", DELIVERED), ("merge_group", "todos os")])
def test_only_the_push_says_that_it_delivered(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, event: str, text: str
) -> None:
    sent: list[str] = []

    class Gh:
        def call(self, _method: str, _path: str, body: dict[str, Any]) -> None:
            sent.append(body["description"])

    path = tmp_path / "event.json"
    path.write_text(json.dumps(_push("refs/heads/main") if event == "push" else _group("main")))
    monkeypatch.setattr(platform_commands, "client_from_env", lambda *_: Gh())
    monkeypatch.setenv("GITHUB_EVENT_NAME", event)
    monkeypatch.setenv("GITHUB_EVENT_PATH", str(path))
    monkeypatch.setenv("GITHUB_SHA", SHA)
    monkeypatch.setenv("GITHUB_REPOSITORY", "acme/loja")
    delivery = {"result": "success" if event == "push" else "skipped"}
    needs = {"plan": {"result": "success"}, "assinar": delivery, "entrega": delivery}
    monkeypatch.setenv("NEEDS_JSON", json.dumps(needs))
    assert cli.main(["status", "--repo", str(tmp_path)]) == 0
    assert sent[0].startswith(text)


def test_caller_listens_to_what_withdraws_an_approval() -> None:
    caller = read_template("caller.yml.tmpl")
    assert "types: [submitted, edited, dismissed]" in caller
    assert "unlabeled]" in caller
