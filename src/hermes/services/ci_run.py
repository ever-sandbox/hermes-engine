"""Caso de uso ``hermes ci``: avaliação de um evento de CI e o ``hermes-report.json``.

Nesta versão o engine executa o gate ``compliance`` (contratos, governança, waivers). Os
demais gates do nível aparecem como ``skipped:not-applicable`` com o motivo explícito, até
a execução em contêiner (Dagger) chegar.
"""

from dataclasses import dataclass
from datetime import UTC, date, datetime

from hermes import __version__
from hermes.adapters.git import GitRepo
from hermes.adapters.worktree import Worktree
from hermes.contracts.org_config import SecurityFloor, WaiverPolicy
from hermes.contracts.report import (
    EngineInfo,
    FindingModel,
    GateResult,
    HermesReport,
    RunInfo,
)
from hermes.domain.ci_event import EventFacts
from hermes.domain.findings import Finding, FindingClass, Severity, exit_code_for
from hermes.domain.levels import Enforcement, Gate
from hermes.domain.status import CheckStatus
from hermes.services.planning import make_plan
from hermes.services.validation import validate_worktree

__all__ = ["CiContext", "run_ci"]

_NOT_YET = "gate ainda não executado pelo engine nesta versão (execução em contêiner pendente)"


@dataclass(frozen=True)
class CiContext:
    """Parâmetros da execução vindos do ambiente do CI."""

    repo_slug: str
    facts: EventFacts
    engine_ref: str
    run_url: str | None
    floor: SecurityFloor
    waiver_policy: WaiverPolicy


def _to_model(f: Finding) -> FindingModel:
    return FindingModel(
        rule_id=f.rule_id,
        severity=f.severity,
        finding_class=f.finding_class,
        message=f.message,
        fix=f.fix,
        location=f.location,
        waivable=f.waivable,
    )


def _gates(enforcement: dict[Gate, Enforcement], findings: tuple[Finding, ...]) -> list[GateResult]:
    blocking = [f for f in findings if f.severity is Severity.BLOCK]
    compliance = GateResult(
        gate=Gate.COMPLIANCE,
        enforcement=Enforcement.BLOCK,
        status=CheckStatus.FAILED if blocking else CheckStatus.PASSED,
        findings=tuple(_to_model(f) for f in findings),
    )
    pending = GateResult(
        gate=Gate.SECRETS, enforcement=Enforcement.BLOCK, status=CheckStatus.SKIPPED_NOT_APPLICABLE
    )
    others = [
        GateResult(gate=g, enforcement=e, status=CheckStatus.SKIPPED_NOT_APPLICABLE)
        for g, e in enforcement.items()
        if g not in {Gate.COMPLIANCE, Gate.SECRETS} and e is not Enforcement.OFF
    ]
    return [compliance, pending, *others]


def run_ci(repo: GitRepo, tree: Worktree, ctx: CiContext, today: date) -> HermesReport:
    """Valida, planeja e monta o relatório. O código de saída sai de ``report.exit_code``."""
    started = datetime.now(UTC)
    facts = ctx.facts
    outcome = make_plan(repo, facts.base_sha, facts.head_sha, today, ctx.floor, ctx.waiver_policy)
    findings = (*validate_worktree(tree, None, today), *outcome.findings)
    pending = Finding(
        "ENG001",
        Severity.INFO,
        FindingClass.VALIDATION,
        _NOT_YET,
        "Nada a fazer: chega numa próxima versão do engine.",
    )
    findings = tuple(dict.fromkeys((*findings, pending)))
    code = exit_code_for(findings)
    gates = _gates(dict(outcome.security.effective_gates()), findings)
    return HermesReport(
        schema_version="hermes-report/v1",
        engine=EngineInfo(version=__version__, ref=ctx.engine_ref),
        run=RunInfo(
            repo=ctx.repo_slug,
            sha=facts.head_sha,
            base_sha=facts.base_sha,
            event=facts.event,
            url=ctx.run_url,
            started_at=started,
            finished_at=datetime.now(UTC),
        ),
        verdict=CheckStatus.PASSED if code == 0 else CheckStatus.FAILED,
        exit_code=code,
        plan=outcome.plan,
        gates=tuple(gates),
        findings=tuple(_to_model(f) for f in findings),
    )
