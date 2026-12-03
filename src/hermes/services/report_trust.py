"""O relatório que outro job gravou é mesmo o deste commit e desta execução? (ADR 0027)

O artefato do Actions não é confiável só por existir: qualquer job da execução pode gravar um.
Quem produz o relatório publica o SHA-256 dele como saída do job; quem consome confere o
SHA-256, o repositório, o commit, o evento e a execução.
"""

import hashlib
from dataclasses import dataclass
from pathlib import Path

from pydantic import ValidationError

from hermes.contracts.report import Event, HermesReport

__all__ = ["ReportOrigin", "ReportRefusedError", "report_sha256", "trusted_report"]


class ReportRefusedError(RuntimeError):
    """Relatório ausente, adulterado ou de outra execução: nada é assinado nem entregue."""


@dataclass(frozen=True)
class ReportOrigin:
    """De onde o relatório tem de ter vindo."""

    sha256: str
    repo: str
    sha: str
    run_url: str | None


def report_sha256(path: Path) -> str:
    """SHA-256 (hex) do arquivo."""
    return hashlib.sha256(path.read_bytes()).hexdigest()


def trusted_report(path: Path, origin: ReportOrigin) -> HermesReport:
    """Relatório conferido; qualquer diferença levanta ``ReportRefusedError``."""
    if not path.is_file():
        msg = f"relatório {path} ausente"
        raise ReportRefusedError(msg)
    data = path.read_bytes()
    if not origin.sha256 or hashlib.sha256(data).hexdigest() != origin.sha256:
        msg = "relatório diferente do que o job anterior produziu (SHA-256)"
        raise ReportRefusedError(msg)
    try:
        report = HermesReport.model_validate_json(data)
    except ValidationError as exc:
        msg = f"relatório inválido ({exc.error_count()} erro(s))"
        raise ReportRefusedError(msg) from exc
    run = report.run
    checks = {
        "repositório": run.repo == origin.repo,
        "commit": run.sha == origin.sha,
        "evento": run.event is Event.PUSH,
        "execução": origin.run_url is not None and run.url == origin.run_url,
    }
    wrong = [name for name, ok in checks.items() if not ok]
    if wrong:
        msg = f"relatório de outra origem ({', '.join(wrong)})"
        raise ReportRefusedError(msg)
    return report
