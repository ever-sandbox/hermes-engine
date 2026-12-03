"""Relatório entre jobs: só o deste commit e desta execução, com o SHA-256 do job anterior."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

import pytest

from hermes.contracts.report import (
    Artifact,
    Event,
    GateResult,
    HermesReport,
    Plan,
    RunInfo,
    SecurityInfo,
)
from hermes.domain.findings import Finding, FindingClass, Severity
from hermes.domain.levels import Enforcement, Gate, GateMode, SecurityLevel
from hermes.domain.signature import SignerIdentity
from hermes.domain.status import CheckStatus
from hermes.services import execute, signing
from hermes.services.execute import ExecOptions
from hermes.services.report_trust import (
    ReportOrigin,
    ReportRefusedError,
    report_sha256,
    trusted_report,
)
from hermes.services.signature import SignatureJob
from hermes.services.signing import signed_report

SHA, URL = "a" * 40, "https://github.com/acme/app/actions/runs/7"
NOW = datetime(2026, 12, 3, tzinfo=UTC)
ART = Artifact(target="api", image="ghcr.io/acme/api", digest="sha256:" + "a" * 64)


def report() -> HermesReport:
    run = RunInfo(repo="acme/app", sha=SHA, event="push", url=URL, started_at=NOW, finished_at=NOW)
    pending = GateResult(
        gate=Gate.SIGNATURE,
        enforcement=Enforcement.BLOCK,
        status=CheckStatus.SKIPPED_NOT_APPLICABLE,
    )
    return HermesReport(
        schema_version="hermes-report/v1",
        engine={"version": "0.32.0", "ref": "hermes/v0.32.0"},
        run=run,
        verdict=CheckStatus.PASSED,
        exit_code=0,
        plan=Plan(hash="h", targets=(), waves=()),
        gates=(pending,),
        artifacts=(ART,),
        security=SecurityInfo(level=SecurityLevel.SILVER, mode=GateMode.BLOCK),
    )


def _write(tmp_path: Path) -> tuple[Path, ReportOrigin]:
    path = tmp_path / "hermes-report.json"
    path.write_text(report().model_dump_json(by_alias=True))
    return path, ReportOrigin(report_sha256(path), "acme/app", SHA, URL)


def test_own_report_is_accepted(tmp_path: Path) -> None:
    path, origin = _write(tmp_path)
    assert trusted_report(path, origin).artifacts == (ART,)


def test_missing_tampered_or_unidentified_report_is_refused(tmp_path: Path) -> None:
    path, origin = _write(tmp_path)
    with pytest.raises(ReportRefusedError, match="ausente"):
        trusted_report(tmp_path / "x.json", origin)
    with pytest.raises(ReportRefusedError, match="SHA-256"):
        trusted_report(path, replace(origin, sha256=""))
    path.write_text(path.read_text() + " ")
    with pytest.raises(ReportRefusedError, match="SHA-256"):
        trusted_report(path, origin)


@pytest.mark.parametrize(
    ("field", "value", "what"),
    [
        ("repo", "acme/outro", "repositório"),
        ("sha", "b" * 40, "commit"),
        ("run_url", URL + "1", "execução"),
        ("run_url", None, "execução"),
    ],
)
def test_report_of_another_origin_is_refused(
    tmp_path: Path, field: str, value: str, what: str
) -> None:
    path, origin = _write(tmp_path)
    with pytest.raises(ReportRefusedError, match=what):
        trusted_report(path, replace(origin, **{field: value}))


def test_report_of_a_pull_request_is_refused(tmp_path: Path) -> None:
    path, origin = _write(tmp_path)
    run = report().run.model_copy(update={"event": Event.PULL_REQUEST})
    path.write_text(report().model_copy(update={"run": run}).model_dump_json(by_alias=True))
    with pytest.raises(ReportRefusedError, match="evento"):
        trusted_report(path, replace(origin, sha256=report_sha256(path)))


def test_report_without_run_is_refused_even_if_both_lack_it(tmp_path: Path) -> None:
    path, origin = _write(tmp_path)
    run = report().run.model_copy(update={"url": None})
    path.write_text(report().model_copy(update={"run": run}).model_dump_json(by_alias=True))
    with pytest.raises(ReportRefusedError, match="execução"):
        trusted_report(path, replace(origin, sha256=report_sha256(path), run_url=None))


def test_ci_verifies_with_the_enforcement_of_the_level_and_never_signs() -> None:
    opts = ExecOptions("loja", SHA, verify=(("api", "x@sha256:1"),))
    job = opts.signature_job(Enforcement.BLOCK)
    assert (job.enforcement, job.artifacts, job.verify) == (Enforcement.BLOCK, (), opts.verify)
    assert job.access.oidc is None


def test_execution_passes_the_level_to_the_verification(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[SignatureJob] = []

    @asynccontextmanager
    async def session(*_: object) -> AsyncIterator[None]:
        yield None

    async def none(*_: object) -> list[object]:
        return []

    async def signature(_runner: object, job: SignatureJob) -> tuple[list[object], list[object]]:
        seen.append(job)
        return [], []

    monkeypatch.setattr(execute, "session", session)
    monkeypatch.setattr(execute, "_repo_gates", none)
    monkeypatch.setattr(execute, "validate_overlays", none)
    monkeypatch.setattr(execute, "run_signature", signature)
    opts = ExecOptions("loja", SHA, line_digests={"sha256:1": "release/1.2"})
    execute.execute_plan(tmp_path, [], {Gate.SIGNATURE: Enforcement.BLOCK}, opts)
    assert (seen[0].enforcement, seen[0].lines) == (Enforcement.BLOCK, opts.line_digests)


def test_signed_report_replaces_the_placeholder_and_blocks_on_failure() -> None:
    gate = GateResult(
        gate=Gate.SIGNATURE, target="api", enforcement=Enforcement.BLOCK, status=CheckStatus.PASSED
    )
    done = signed_report(report(), [ART.model_copy(update={"signed": True})], [(gate, None)])
    assert done.gates == (gate,)
    assert (done.exit_code, done.artifacts[0].signed) == (0, True)
    down = Finding("INF001", Severity.BLOCK, FindingClass.INFRASTRUCTURE, "x", "y", "api")
    assert signed_report(report(), [], [(gate, down)]).exit_code == 4
    failed = Finding("SIG001", Severity.BLOCK, FindingClass.VALIDATION, "x", "y", "api")
    bad = signed_report(report(), [], [(gate, failed)])
    assert (bad.exit_code, bad.verdict, bad.artifacts) == (1, CheckStatus.FAILED, ())
    assert bad.findings[-1].rule_id == "SIG001"


def test_enforcement_comes_from_the_report_and_is_strict_without_it() -> None:
    identity, access = SignerIdentity("acme/hermes-engine", "acme/app"), signing.CosignAccess()
    assert signing._job(report(), identity, access).enforcement is Enforcement.BLOCK
    none = report().model_copy(update={"security": None})
    assert signing._job(none, identity, access).enforcement is Enforcement.BLOCK
    wood = SecurityInfo(level=SecurityLevel.WOOD, mode=GateMode.BLOCK)
    off = report().model_copy(update={"security": wood})
    assert signing._job(off, identity, access).enforcement is not Enforcement.BLOCK
