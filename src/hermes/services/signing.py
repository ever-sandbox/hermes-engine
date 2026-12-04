"""Caso de uso ``hermes assinar``: assina as imagens do relatório num job só para isso.

Só este job tem ``id-token: write``. Não constrói nada: assina os digests que o ``hermes ci``
publicou, atualiza o relatório e descarta o que não foi assinado quando o gate bloqueia.
"""

import asyncio
from pathlib import Path

from hermes.adapters.containers import CosignAccess, session
from hermes.contracts.report import Artifact, FindingModel, GateResult, HermesReport
from hermes.domain.findings import Severity, exit_code_for
from hermes.domain.levels import Enforcement, Gate, ResolvedSecurity
from hermes.domain.signature import SignerIdentity
from hermes.domain.status import CacheStatus, CheckStatus
from hermes.services.signature import Judged, SignatureJob, run_signature

__all__ = ["sign_report", "signed_report"]


def _job(report: HermesReport, identity: SignerIdentity, access: CosignAccess) -> SignatureJob:
    security = report.security
    enforcement = Enforcement.BLOCK
    if security is not None:
        resolved = ResolvedSecurity(security.level, security.mode, ())
        enforcement = resolved.effective_gates()[Gate.SIGNATURE]
    return SignatureJob(
        identity,
        access,
        enforcement,
        report.artifacts,
        reused=frozenset(t.id for t in report.plan.targets if t.cache is CacheStatus.REUSED),
    )


def _placeholder(gate: GateResult) -> bool:
    """Gate ``signature`` que o ``hermes ci`` deixou pendente para este job."""
    return (
        gate.gate is Gate.SIGNATURE
        and gate.target is None
        and gate.status is CheckStatus.SKIPPED_NOT_APPLICABLE
    )


def signed_report(
    report: HermesReport, artifacts: list[Artifact], judged: list[Judged]
) -> HermesReport:
    """Relatório com as assinaturas, os gates e os achados SIG001."""
    found = [f for _, f in judged if f is not None]
    blocked = any(f.severity is Severity.BLOCK for f in found)
    models = tuple(
        FindingModel(
            rule_id=f.rule_id,
            severity=f.severity,
            finding_class=f.finding_class,
            message=f.message,
            fix=f.fix,
            location=f.location,
            waivable=f.waivable,
        )
        for f in found
    )
    gates = tuple(g for g in report.gates if not _placeholder(g))
    update: dict[str, object] = {
        "artifacts": tuple(artifacts),
        "gates": (*gates, *(g for g, _ in judged)),
        "findings": (*report.findings, *models),
    }
    if blocked:
        update |= {"verdict": CheckStatus.FAILED, "exit_code": exit_code_for(found)}
    return report.model_copy(update=update)


async def _run(root: Path, job: SignatureJob) -> tuple[list[Artifact], list[Judged]]:
    async with session(root) as runner:
        return await run_signature(runner, job)


def sign_report(
    root: Path, report: HermesReport, identity: SignerIdentity, access: CosignAccess
) -> HermesReport:
    """Assina as imagens do relatório. Sem imagem ou com o gate desligado, nada muda."""
    job = _job(report, identity, access)
    if not job.artifacts or job.enforcement is Enforcement.OFF:
        return report
    artifacts, judged = asyncio.run(_run(root, job))
    return signed_report(report, artifacts, judged)
