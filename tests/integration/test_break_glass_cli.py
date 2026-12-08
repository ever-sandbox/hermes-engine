"""``hermes quebra-vidro`` num push simulado, com o GitHub em memória (ADR 0036)."""

import json
from pathlib import Path
from typing import Any

import pytest

from hermes.domain.break_glass import LABEL
from hermes.domain.findings import ExitCode
from hermes.entrypoints import break_glass_commands
from hermes.entrypoints.cli import main
from tests.unit.fake_hub import REPO, FakeHub

SHA = "b" * 40
ORG = """version: 1
engine: {repo: acme/hermes-engine, ref: hermes/v0.3.0}
registry: ghcr.io/acme
aprovadores_padrao: [acme*plataforma]
governanca:
  repositorios: [servico]
"""
ON = ORG + "  quebra_vidro: {time: hermes-emergencia}\n"


@pytest.fixture
def hub(monkeypatch: pytest.MonkeyPatch) -> FakeHub:
    found = FakeHub()
    monkeypatch.setattr(break_glass_commands, "client_from_env", lambda *_: found)
    return found


def _push(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, org: str, **payload: Any) -> list[str]:
    event = {
        "ref": "refs/heads/main",
        "repository": {"default_branch": "main"},
        "sender": {"login": "ana"},
        "commits": [{"id": SHA, "message": "fix: urgente\n\ncorpo", "distinct": True}],
        **payload,
    }
    (tmp_path / "event.json").write_text(json.dumps(event))
    (tmp_path / "org.yml").write_text(org)
    for key, value in {
        "GITHUB_EVENT_NAME": "push",
        "GITHUB_EVENT_PATH": str(tmp_path / "event.json"),
        "GITHUB_REPOSITORY": REPO,
        "GITHUB_RUN_ID": "5",
    }.items():
        monkeypatch.setenv(key, value)
    for key in ("HERMES_TEAMS_WEBHOOK", "HERMES_TEAMS_CANAIS", "GITHUB_STEP_SUMMARY"):
        monkeypatch.delenv(key, raising=False)
    return ["quebra-vidro", "--repo", str(tmp_path), "--org", str(tmp_path / "org.yml")]


def test_direct_push_opens_the_postmortem_issue_once(
    hub: FakeHub, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: Any
) -> None:
    argv = _push(tmp_path, monkeypatch, ON)
    assert main(argv) == ExitCode.PASS
    assert main(argv) == ExitCode.PASS
    (issue,) = hub.issues  # type: ignore[attr-defined]
    assert issue["title"] == "quebra-vidro: bbbbbbb fix: urgente"
    assert issue["labels"] == [LABEL]
    assert issue["assignees"] == ["ana"]
    assert f"https://github.com/{REPO}/actions/runs/5" in issue["body"]
    out = capsys.readouterr().out
    assert "⚠ issue aberta: bbbbbbb" in out
    assert "issue já existia: bbbbbbb" in out


def test_merge_with_green_hermes_ci_is_quiet(
    hub: FakeHub, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: Any
) -> None:
    pr = hub.add_pull("feat/x", merge_commit_sha=SHA, merged_by={"login": "bia"})
    pr["head"]["sha"] = "h"
    hub.commit_pulls[SHA] = [pr]  # type: ignore[attr-defined]
    hub.states["h"] = "success"  # type: ignore[attr-defined]
    assert main(_push(tmp_path, monkeypatch, ON)) == ExitCode.PASS
    assert hub.issues == []  # type: ignore[attr-defined]
    assert "entraram com o Hermes CI verde" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("org", "why"),
    [
        (ORG, "governanca.quebra_vidro não configurado"),
        (ON.replace("[servico]", "[outro]"), "fora de governanca.repositorios"),
    ],
)
def test_nothing_is_audited_without_the_config_or_the_ruleset(
    hub: FakeHub,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: Any,
    org: str,
    why: str,
) -> None:
    assert main(_push(tmp_path, monkeypatch, org)) == ExitCode.PASS
    assert hub.issues == []  # type: ignore[attr-defined]
    assert why in capsys.readouterr().out


def test_push_to_another_branch_is_ignored(
    hub: FakeHub, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert main(_push(tmp_path, monkeypatch, ON, ref="refs/heads/outra")) == ExitCode.PASS
    assert hub.issues == []  # type: ignore[attr-defined]


def test_github_failure_is_an_infrastructure_warning(
    hub: FakeHub, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: Any
) -> None:
    hub.fail_at = 1  # type: ignore[attr-defined]  # a primeira escrita (etiqueta) cai
    assert main(_push(tmp_path, monkeypatch, ON)) == ExitCode.INFRASTRUCTURE_ERROR
    assert "auditoria não concluída" in capsys.readouterr().err
