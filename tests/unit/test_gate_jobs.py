"""Um job por gate (ADR 0032): lista de jobs, execução de um gate só, juntar e o status."""

import io
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path

import pytest

from hermes.adapters.containers import RunResult
from hermes.contracts.report import (
    FindingModel,
    GateResult,
    HermesReport,
    Plan,
    RunInfo,
    SecurityInfo,
)
from hermes.domain.findings import ExitCode, FindingClass, Severity
from hermes.domain.gate_jobs import JOB_GATES, gate_list, jobs_to_run, parse_gate_list
from hermes.domain.levels import Enforcement, Gate, GateMode, SecurityLevel
from hermes.domain.scan_reports import ScanHit, ScanResult
from hermes.domain.status import CheckStatus
from hermes.entrypoints.actions_log import planned_gates, print_evidence
from hermes.services import execute
from hermes.services.execute import Evidence, ExecOptions
from hermes.services.report_markdown import gate_markdown, report_markdown
from hermes.services.report_merge import merge_reports
from hermes.services.status_text import status_text

SHA = "a" * 40
NOW = datetime(2026, 12, 7, tzinfo=UTC)
BLOCK, WARN, OFF = Enforcement.BLOCK, Enforcement.WARN, Enforcement.OFF


def _finding(rule: str, location: str | None = None, **kw: object) -> FindingModel:
    base = {
        "rule_id": rule,
        "severity": Severity.BLOCK,
        "finding_class": FindingClass.VALIDATION,
        "message": f"{rule} aconteceu",
        "fix": "corrija",
        "location": location,
    }
    return FindingModel.model_validate({**base, **kw})


def _part(
    gates: tuple[GateResult, ...] = (),
    findings: tuple[FindingModel, ...] = (),
    sha: str = SHA,
    started: datetime = NOW,
) -> HermesReport:
    blocked = any(f.severity == Severity.BLOCK for f in findings)
    return HermesReport(
        schema_version="hermes-report/v1",
        engine={"version": "0.38.0", "ref": "hermes/v0.38.0"},
        run=RunInfo(
            repo="acme/app", sha=sha, event="pull_request", started_at=started, finished_at=started
        ),
        verdict=CheckStatus.FAILED if blocked else CheckStatus.PASSED,
        exit_code=ExitCode.CHECK_FAILED if blocked else ExitCode.PASS,
        plan=Plan(hash="h", targets=(), waves=()),
        gates=gates,
        findings=findings,
        security=SecurityInfo(level=SecurityLevel.SILVER, mode=GateMode.BLOCK),
    )


def _gate(gate: Gate, status: CheckStatus, target: str | None = None) -> GateResult:
    return GateResult(gate=gate, target=target, enforcement=BLOCK, status=status)


COMPLIANCE_OK = _gate(Gate.COMPLIANCE, CheckStatus.PASSED)


# ------------------------------------------------------------------ lista de jobs


def test_only_enabled_gates_get_a_job_and_build_runs_when_publishing() -> None:
    enforcement = {Gate.SECRETS: BLOCK, Gate.TEST: WARN, Gate.SAST: OFF, Gate.BUILD: OFF}
    assert jobs_to_run(enforcement, publishes=False) == (Gate.SECRETS, Gate.TEST)
    assert jobs_to_run(enforcement, publishes=True) == (Gate.SECRETS, Gate.TEST, Gate.BUILD)


def test_gate_list_never_confuses_one_gate_with_another() -> None:
    text = gate_list((Gate.SBOM, Gate.TEST))
    assert text == ",sbom,test,"
    assert parse_gate_list(text) == (Gate.SBOM, Gate.TEST)
    assert parse_gate_list(",") == ()
    with pytest.raises(ValueError, match="desconhecido"):
        parse_gate_list(",secrets,rm -rf,")


def test_policy_job_lists_the_gates_of_the_level() -> None:
    listed = parse_gate_list(planned_gates(_part(), delivering=True))
    assert Gate.SECRETS in listed
    assert Gate.BUILD in listed
    assert set(listed) <= set(JOB_GATES)


# ------------------------------------------------------------------ um gate só


def test_one_gate_job_runs_only_its_gate_with_the_whole_log(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ran: list[str] = []

    class Runner:
        async def run(self, recipe: object) -> RunResult:
            ran.append(str(getattr(recipe, "image", "")))
            return RunResult(False, 1, "linha\n" * 500 + "o fim", 2.5)

    @asynccontextmanager
    async def session(*_: object) -> AsyncIterator[Runner]:
        yield Runner()

    monkeypatch.setattr(execute, "session", session)
    opts = ExecOptions("loja", SHA, only=Gate.SAST)
    enforcement = {Gate.SAST: BLOCK, Gate.SECRETS: BLOCK, Gate.TEST: BLOCK}
    outcome = execute.execute_plan(tmp_path, [], enforcement, opts)
    assert len(ran) == 1
    assert [g.gate for g in outcome.gates] == [Gate.SAST]
    assert outcome.gates[0].seconds == 2.5
    assert outcome.evidence[0].log.endswith("o fim")
    assert outcome.evidence[0].log.count("linha") == 500
    assert outcome.evidence[0].failed


def test_scan_hits_point_to_file_and_line() -> None:
    scan = ScanResult(("app/a.py:12: regra (ERROR): ruim", "CRITICAL CVE-1: pkg 1 em x"))
    assert scan.hits() == (ScanHit("app/a.py", 12, "regra (ERROR): ruim"),)


def test_job_log_has_one_group_per_item_and_annotations() -> None:
    out = io.StringIO()
    hits = (ScanHit("a, b.py", 3, "segredo: 100%"),)
    print_evidence((Evidence("secrets", "saída\ninteira", hits, failed=True),), BLOCK, out)
    text = out.getvalue()
    assert "::group::❌ secrets\nsaída\ninteira\n::endgroup::" in text
    assert "::error file=a%2C b.py,line=3,title=secrets::segredo: 100%25" in text
    warned = io.StringIO()
    print_evidence((Evidence("sast", "", hits),), WARN, warned)
    assert "::warning " in warned.getvalue()


# ------------------------------------------------------------------ juntar


def test_merge_keeps_the_contract_and_each_gate_carries_its_findings() -> None:
    policy = _part((COMPLIANCE_OK,))
    secrets = _part(
        (_gate(Gate.SECRETS, CheckStatus.FAILED),),
        (_finding("SEC001"),),
        started=datetime(2026, 12, 6, tzinfo=UTC),
    )
    tests = _part(
        (_gate(Gate.TEST, CheckStatus.FAILED, "api"), _gate(Gate.TEST, CheckStatus.PASSED, "web")),
        (_finding("TST001", "api"),),
    )
    merged = merge_reports(
        {"politica": policy, "secrets": secrets, "test": tests}, (Gate.SECRETS, Gate.TEST)
    )
    assert [g.gate for g in merged.gates] == [Gate.COMPLIANCE, Gate.SECRETS, Gate.TEST, Gate.TEST]
    assert [f.rule_id for f in merged.gates[1].findings] == ["SEC001"]
    assert [f.rule_id for f in merged.gates[2].findings] == ["TST001"]
    assert merged.gates[3].findings == ()
    assert merged.exit_code == ExitCode.CHECK_FAILED
    assert merged.verdict == CheckStatus.FAILED
    assert merged.run.started_at == datetime(2026, 12, 6, tzinfo=UTC)
    HermesReport.model_validate_json(merged.model_dump_json(by_alias=True))


def test_a_gate_that_never_reported_is_infrastructure_not_approval() -> None:
    merged = merge_reports({"politica": _part((COMPLIANCE_OK,))}, (Gate.SAST,))
    assert merged.exit_code == ExitCode.INFRASTRUCTURE_ERROR
    assert merged.gates[-1].status == CheckStatus.ERROR
    assert merged.findings[-1].rule_id == "INF001"


def test_missing_policy_or_another_commit_never_passes() -> None:
    merged = merge_reports({"secrets": _part((_gate(Gate.SECRETS, CheckStatus.PASSED),))}, ())
    assert merged.exit_code == ExitCode.INFRASTRUCTURE_ERROR
    with pytest.raises(ValueError, match="outro commit"):
        merge_reports({"politica": _part(), "sast": _part(sha="b" * 40)}, ())
    with pytest.raises(ValueError, match="nenhum"):
        merge_reports({}, ())


# ------------------------------------------------------------------ o que o humano lê


def test_status_names_the_gate_and_the_rule() -> None:
    merged = merge_reports(
        {
            "politica": _part((COMPLIANCE_OK,)),
            "secrets": _part((_gate(Gate.SECRETS, CheckStatus.FAILED),), (_finding("SEC001"),)),
        },
        (Gate.SECRETS,),
    )
    told = status_text(merged, ["relatorio: failure"])
    assert told is not None
    assert (told.state, told.description) == ("failure", "1 gate falhou: Segredos (SEC001)")


def test_waiting_for_approval_is_pending_not_failure() -> None:
    waiting = _finding("PRD001", finding_class=FindingClass.POLICY)
    policy = _part((_gate(Gate.COMPLIANCE, CheckStatus.FAILED),), (waiting,))
    merged = merge_reports({"politica": policy}, ())
    told = status_text(merged, ["politica: failure", "relatorio: failure"])
    assert told is not None
    assert told.state == "pending"
    assert "aguardando aprovação (PRD001)" in told.description
    assert "Nada a corrigir" in report_markdown(merged)


def test_a_dead_delivery_job_keeps_the_job_description() -> None:
    assert status_text(_part(), ["entrega: failure"]) is None
    assert status_text(None, ["relatorio: failure"]) is None
    assert status_text(_part(), []) is None


def test_infrastructure_is_labelled_as_not_your_code() -> None:
    infra = _finding("INF001", finding_class=FindingClass.INFRASTRUCTURE)
    part = _part((_gate(Gate.SAST, CheckStatus.ERROR),), (infra,))
    text = gate_markdown(part, "sast")
    assert "infraestrutura, não é o seu código" in text
    assert "Análise estática (SAST)" in text
    merged = merge_reports({"politica": _part((COMPLIANCE_OK,)), "sast": part}, (Gate.SAST,))
    told = status_text(merged, ["relatorio: failure"])
    assert told is not None
    assert told.description.startswith("infraestrutura, rode de novo:")


def test_gate_table_shows_how_long_each_gate_took() -> None:
    gate = _gate(Gate.TEST, CheckStatus.PASSED, "api").model_copy(update={"seconds": 75.0})
    text = report_markdown(_part((COMPLIANCE_OK, gate)))
    assert "1 min 15 s" in text
    assert "Build e testes · `api`" in text


def test_gate_with_nothing_to_do_never_starts_dagger(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def no_session(*_: object) -> None:
        raise AssertionError("o Dagger não devia subir")

    monkeypatch.setattr(execute, "session", no_session)
    enforcement = {Gate.SIGNATURE: BLOCK, Gate.TEST: BLOCK, Gate.BUILD: BLOCK}
    signature = execute.execute_plan(
        tmp_path, [], enforcement, ExecOptions("loja", SHA, only=Gate.SIGNATURE)
    )
    assert [g.status for g in signature.gates] == [CheckStatus.SKIPPED_NOT_APPLICABLE]
    for gate in (Gate.TEST, Gate.BUILD):
        outcome = execute.execute_plan(
            tmp_path, [], enforcement, ExecOptions("loja", SHA, only=gate)
        )
        assert outcome.gates == ()
