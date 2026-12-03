"""Avisos de falha por target, motivo do rollback e callers sem os secrets do Teams."""

import argparse
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pytest

from hermes.adapters.worktree import read_template
from hermes.contracts.report import (
    EngineInfo,
    Event,
    FindingModel,
    HermesReport,
    Plan,
    RunInfo,
    TargetPlan,
)
from hermes.domain.callers import missing_teams_secrets
from hermes.domain.findings import FindingClass, Severity
from hermes.domain.notifications import ALL_EVENTS
from hermes.domain.promotion import EnvSpec
from hermes.domain.status import CheckStatus
from hermes.entrypoints import notify_commands
from hermes.services import rollback
from hermes.services.doctor import _teams
from hermes.services.failed_targets import failure_scope
from hermes.services.org_setup import plan_setup
from hermes.services.outbox import Outbox
from hermes.services.scaffold import CALLER_FILES
from tests.unit.pr_fakes import BranchFakes
from tests.unit.test_org_setup_service import ORG_YML, FakeGitHub, _state

SHA = "a" * 40
TEMPLATES = ("caller.yml.tmpl", "rollback-caller.yml.tmpl", "promote-caller.yml.tmpl")


def _report(*locations: str | None) -> HermesReport:
    now = datetime.now(UTC)
    findings = tuple(
        FindingModel(
            rule_id="TST001",
            severity=Severity.BLOCK,
            finding_class=FindingClass.VALIDATION,
            message="m",
            fix="f",
            location=loc,
        )
        for loc in locations
    )
    target = TargetPlan(
        id="apps-api", path="apps/api", stack="dotnet", selected=True, reasons=("x",)
    )
    return HermesReport(
        schema="hermes-report/v1",
        engine=EngineInfo(version="0", ref="local"),
        run=RunInfo(repo="acme/loja", sha=SHA, event=Event.PUSH, started_at=now, finished_at=now),
        verdict=CheckStatus.FAILED,
        exit_code=1,
        plan=Plan(hash="h", targets=(target,), waves=()),
        gates=(),
        findings=findings,
    )


@pytest.mark.parametrize(
    ("locations", "sha", "expected"),
    [
        (["apps-api"], SHA, (("apps-api",), False)),
        (["apps-api", None], SHA, (("apps-api",), True)),
        (["hermes.yml"], SHA, ((), True)),
        ([], SHA, ((), True)),
        (["apps-api"], "b" * 40, ((), True)),
    ],
)
def test_failure_scope(locations: list[str | None], sha: str, expected: Any) -> None:
    assert failure_scope(_report(*locations), sha) == expected


@pytest.mark.parametrize("content", [None, "{", "[]"])
def test_unusable_report_still_notifies_the_repository(content: str | None, tmp_path: Path) -> None:
    report = tmp_path / "r.json"
    if content is not None:
        report.write_text(content)
    args = argparse.Namespace(report=report)
    (notice,) = notify_commands._failure_notices(args, SHA, "plan: failure")
    assert notice.targets == ()


def test_failed_targets_are_notified_from_the_report(tmp_path: Path) -> None:
    report = tmp_path / "r.json"
    report.write_text(_report("apps-api", None).model_dump_json(by_alias=True))
    args = argparse.Namespace(report=report)
    by_target, repo = notify_commands._failure_notices(args, SHA, "plan: failure")
    assert (by_target.targets, repo.targets) == (("apps-api",), ())


class _PRs(BranchFakes):
    repo = "acme/loja"

    def open_branch_with_files(self, *_: Any) -> None:
        return None

    def create(self, _b: str, _base: str, _t: str, body: str) -> tuple[int, str, str]:
        assert "apps-web" in body  # o PR continua com o motivo completo
        return 7, "", "https://example/pr/7"


def test_smoke_rollback_notice_hides_other_targets(monkeypatch: pytest.MonkeyPatch) -> None:
    path = "deploy/overlays/dev/apps-api/kustomization.yaml"
    monkeypatch.setattr(rollback, "rollback_files", lambda *_: {path: "x"})
    outbox = Outbox(ALL_EVENTS)
    env = EnvSpec("dev", None, False, False, ())
    req = rollback.RollbackRequest(
        env,
        ["apps-api"],
        "smoke falhou em dev: apps-api, apps-web",
        SHA,
        "main",
        outbox=outbox,
        notice_reason="smoke falhou em dev",
    )
    rollback.open_rollback(_PRs(), None, req)  # type: ignore[arg-type]
    assert dict(outbox.notices[0].facts)["Motivo"] == "smoke falhou em dev"


@pytest.mark.parametrize("name", TEMPLATES)
def test_generated_callers_pass_the_secrets(name: str) -> None:
    text = read_template(name).replace("@@ENGINE_REPO@@", "acme/e").replace("@@ENGINE_REF@@", "v")
    assert missing_teams_secrets(text) == []
    commented = text.replace("teams-canais:", "# teams-canais:")
    assert missing_teams_secrets(commented) == ["HERMES_TEAMS_CANAIS"]


OLD = "jobs:\n  h:\n    uses: acme/e/.github/workflows/ci.yml@hermes/v0.1.0\n"


class _Tree:
    def read(self, path: str) -> str | None:
        return OLD if path == CALLER_FILES[0] else None


def test_doctor_warns_without_blocking() -> None:
    check = _teams(_Tree())  # type: ignore[arg-type]
    assert (check.ok, check.blocking) == (False, False)
    assert "HERMES_TEAMS_WEBHOOK" in check.detail


@pytest.mark.parametrize("place", ["/orgs/acme", "/repos/acme/app"])
def test_setup_warns_only_about_secrets_that_exist(place: str) -> None:
    caller = {f"file:acme/app:{CALLER_FILES[0]}": OLD}
    today = date(2026, 12, 3)

    def warnings(state: dict[str, Any]) -> list[str]:
        steps = plan_setup(FakeGitHub(state), "acme", ORG_YML, today)
        return [s.detail for s in steps if s.target == "acme/app teams"]

    assert warnings(_state(**caller)) == []
    secret = {f"{place}/actions/secrets/HERMES_TEAMS_WEBHOOK": {"name": "x"}}
    (detail,) = warnings(_state(**caller, **secret))
    assert "teams-webhook: ${{ secrets.HERMES_TEAMS_WEBHOOK }}" in detail
    assert "teams-canais" not in detail
