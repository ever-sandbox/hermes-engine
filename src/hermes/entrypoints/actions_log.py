"""Log do job no GitHub Actions: grupos recolhíveis e anotações na linha do arquivo (ADR 0032).

Só escreve no stdout; fora do Actions os comandos aparecem como texto e não fazem mal.
"""

import sys
from collections.abc import Sequence
from typing import TextIO

from hermes.contracts.report import HermesReport
from hermes.domain.gate_jobs import gate_list, jobs_to_run
from hermes.domain.levels import Enforcement, ResolvedSecurity
from hermes.services.execute import Evidence

__all__ = ["planned_gates", "print_evidence"]

_ANNOTATION_LIMIT = 50
"""O Actions mostra no máximo 50 anotações de erro por job; o resto fica no grupo do log."""


def _data(text: str) -> str:
    return text.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")


def _property(text: str) -> str:
    return _data(text).replace(":", "%3A").replace(",", "%2C")


def print_evidence(
    evidence: Sequence[Evidence], enforcement: Enforcement, out: TextIO = sys.stdout
) -> None:
    """Um grupo por alvo ou scanner, com a saída inteira, e uma anotação por achado com linha.

    Gate que bloqueia anota como erro; o que só avisa ou observa, como aviso.
    """
    level = "error" if enforcement is Enforcement.BLOCK else "warning"
    annotated = 0
    for item in evidence:
        mark = "❌" if item.failed else "✅"
        out.write(f"::group::{mark} {item.title}\n{item.log.rstrip()}\n::endgroup::\n")
        for hit in item.hits:
            if annotated >= _ANNOTATION_LIMIT:
                break
            where = f"file={_property(hit.path)},line={hit.line},title={_property(item.title)}"
            out.write(f"::{level} {where}::{_data(hit.text)}\n")
            annotated += 1
    out.flush()


def planned_gates(report: HermesReport, delivering: bool) -> str:
    """Saída ``gates`` do job ``politica``: os jobs de gate que rodam nesta execução."""
    if report.security is None:
        return gate_list(())
    security = ResolvedSecurity(report.security.level, report.security.mode, ())
    return gate_list(jobs_to_run(security.effective_gates(), delivering))
