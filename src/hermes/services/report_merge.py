"""Junta os relatórios dos jobs de gate num ``hermes-report.json`` só (ADR 0032).

O contrato do relatório não muda: o portal, o ``hermes assinar`` e a entrega leem o juntado como
liam o do job único. Um gate esperado sem relatório (job morto, cancelado) é falha de
infraestrutura, nunca aprovação.
"""

from collections.abc import Mapping, Sequence
from datetime import UTC, datetime

from hermes.contracts.report import FindingModel, GateResult, HermesReport
from hermes.domain.findings import Finding, exit_code_for
from hermes.domain.gate_jobs import GATE_LABEL, JOB_GATES, POLICY_JOB
from hermes.domain.levels import Enforcement, Gate, ResolvedSecurity
from hermes.domain.overlay_images import MIGRATION_SUFFIX
from hermes.domain.status import CheckStatus
from hermes.services.infra import infra_finding

__all__ = ["merge_reports"]

_MISSING = "o job não entregou o relatório (morreu, foi cancelado ou nem começou)"


def _model(f: Finding) -> FindingModel:
    return FindingModel(
        rule_id=f.rule_id,
        severity=f.severity,
        finding_class=f.finding_class,
        message=f.message,
        fix=f.fix,
        location=f.location,
        waivable=f.waivable,
    )


def _finding(m: FindingModel) -> Finding:
    return Finding(m.rule_id, m.severity, m.finding_class, m.message, m.fix, m.location, m.waivable)


def _owner(gate: GateResult, known: set[str]) -> str | None:
    """Target dono do gate: o build da imagem de migração (``<target>-banco``) é do target."""
    if gate.gate == Gate.BUILD and gate.target is not None and gate.target not in known:
        return gate.target.removesuffix(MIGRATION_SUFFIX)
    return gate.target


def _with_findings(part: HermesReport) -> list[GateResult]:
    """Cada gate leva os achados dele: os do alvo dele, ou todos se o gate é do repositório."""
    known = {t.id for t in part.plan.targets}
    return [
        g.model_copy(
            update={
                "findings": tuple(
                    f for f in part.findings if g.target is None or f.location == _owner(g, known)
                )
            }
        )
        for g in part.gates
        if g.gate != Gate.COMPLIANCE
    ]


def _enforcement(base: HermesReport) -> Mapping[Gate, Enforcement]:
    if base.security is None:
        return {}
    return ResolvedSecurity(base.security.level, base.security.mode, ()).effective_gates()


def _missing(gate: Gate, base: HermesReport) -> tuple[GateResult, FindingModel]:
    enforcement = _enforcement(base).get(gate, Enforcement.BLOCK)
    finding = _model(infra_finding(f"o gate {GATE_LABEL[gate]}", _MISSING, location=gate.value))
    result = GateResult(
        gate=gate, enforcement=enforcement, status=CheckStatus.ERROR, findings=(finding,)
    )
    return result, finding


def merge_reports(parts: Mapping[str, HermesReport], expected: Sequence[Gate]) -> HermesReport:
    """``parts``: job (``politica`` ou o gate) -> relatório dele."""
    if not parts:
        msg = "nenhum relatório de job para juntar"
        raise ValueError(msg)
    policy = parts.get(POLICY_JOB)
    base = policy or next(iter(parts.values()))
    alien = sorted(n for n, p in parts.items() if p.run.sha != base.run.sha)
    if alien:
        msg = f"relatórios de outro commit: {', '.join(alien)}"
        raise ValueError(msg)
    findings: list[FindingModel] = []
    gates: list[GateResult] = []
    if policy is None:
        findings.append(_model(infra_finding("o job Política", _MISSING)))
    else:
        findings += policy.findings
        gates += [
            g.model_copy(update={"findings": policy.findings}) if g.gate == Gate.COMPLIANCE else g
            for g in policy.gates
        ]
    for gate in JOB_GATES:
        part = parts.get(gate.value)
        if part is None:
            if gate in expected:
                result, finding = _missing(gate, base)
                gates.append(result)
                findings.append(finding)
            continue
        gates += _with_findings(part)
        findings += part.findings
    unique = tuple(dict.fromkeys(findings))
    code = exit_code_for(_finding(f) for f in unique)
    build = parts.get(Gate.BUILD.value)
    sbom = parts.get(Gate.SBOM.value)
    started = min(p.run.started_at for p in parts.values())
    run = base.run.model_copy(update={"started_at": started, "finished_at": datetime.now(UTC)})
    return base.model_copy(
        update={
            "run": run,
            "verdict": CheckStatus.PASSED if code == 0 else CheckStatus.FAILED,
            "exit_code": code,
            "plan": build.plan if build is not None else base.plan,
            "gates": tuple(gates),
            "findings": unique,
            "artifacts": build.artifacts if build is not None else (),
            "sbom": sbom.sbom if sbom is not None else None,
        }
    )
