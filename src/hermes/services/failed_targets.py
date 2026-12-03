"""Quais targets um build vermelho da main toca, para avisar o canal de cada um (ADR 0025)."""

from hermes.contracts.report import HermesReport
from hermes.domain.findings import Severity

__all__ = ["failure_scope"]


def failure_scope(report: HermesReport, sha: str) -> tuple[tuple[str, ...], bool]:
    """(targets que falharam, se algo falhou no repositório inteiro).

    Sem evidência deste commit (relatório de outro SHA ou sem bloqueio), a falha é do
    repositório: o aviso nunca se perde por falta de detalhe.
    """
    blocking = [f for f in report.findings if f.severity is Severity.BLOCK]
    if report.run.sha != sha or not blocking:
        return (), True
    known = {t.id for t in report.plan.targets}
    targets = {f.location for f in blocking if f.location in known}
    repo_wide = any(f.location not in known for f in blocking)
    return tuple(sorted(t for t in targets if t)), repo_wide
