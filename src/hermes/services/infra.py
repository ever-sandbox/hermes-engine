"""Falha de infraestrutura no CI (INF001, código 4): não é erro do dev e não some do relatório."""

import re
from datetime import UTC, datetime

from hermes import __version__
from hermes.contracts.report import (
    EngineInfo,
    Event,
    FindingModel,
    GateResult,
    HermesReport,
    Plan,
    RunInfo,
)
from hermes.domain.findings import Finding, FindingClass, Severity, exit_code_for
from hermes.domain.levels import Enforcement, Gate
from hermes.domain.logs import summarize_log
from hermes.domain.status import CheckStatus

__all__ = ["aborted_report", "infra_finding", "infra_judged"]

_FIX = (
    "Nada a corrigir no código: reexecute o job (Re-run). Se persistir, confira o status do "
    "registry e do runner e o endereço das imagens."
)
_SHA = re.compile(r"^[0-9a-f]{40}$")
_EVENTS = {"pull_request_review": "pull_request", "workflow_dispatch": "dispatch"}


def infra_finding(
    what: str, log: str, severity: Severity = Severity.BLOCK, location: str | None = None
) -> Finding:
    """INF001: a avaliação não pôde ser feita."""
    return Finding(
        "INF001",
        severity,
        FindingClass.INFRASTRUCTURE,
        f"infraestrutura: {what} não pôde rodar:\n{summarize_log(log)}",
        _FIX,
        location,
        waivable=False,
    )


def infra_judged(
    gate: Gate, enforcement: Enforcement, what: str, log: str, target: str | None = None
) -> tuple[GateResult, Finding]:
    """Gate que não rodou (``error``). Só bloqueia se o gate bloquearia; senão, avisa."""
    result = GateResult(gate=gate, target=target, enforcement=enforcement, status=CheckStatus.ERROR)
    severity = Severity.BLOCK if enforcement is Enforcement.BLOCK else Severity.WARN
    return result, infra_finding(what, log, severity, target)


def aborted_report(
    repo: str, sha: str, event: str, engine_ref: str, url: str | None, finding: Finding
) -> HermesReport | None:
    """Relatório de uma avaliação que não terminou; ``None`` fora do CI (sem commit do evento)."""
    if not _SHA.match(sha):
        return None
    now, name = datetime.now(UTC), _EVENTS.get(event, event)
    return HermesReport(
        schema_version="hermes-report/v1",
        engine=EngineInfo(version=__version__, ref=engine_ref),
        run=RunInfo(
            repo=repo,
            sha=sha,
            event=Event(name) if name in set(Event) else Event.DISPATCH,
            url=url,
            started_at=now,
            finished_at=now,
        ),
        verdict=CheckStatus.ERROR,
        exit_code=exit_code_for([finding]),
        plan=Plan(hash="indisponivel", targets=(), waves=()),
        gates=(),
        findings=(
            FindingModel(
                rule_id=finding.rule_id,
                severity=finding.severity,
                finding_class=finding.finding_class,
                message=finding.message,
                fix=finding.fix,
                location=finding.location,
                waivable=finding.waivable,
            ),
        ),
    )
