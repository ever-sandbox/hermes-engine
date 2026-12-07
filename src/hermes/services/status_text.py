"""O que o status ``Hermes CI`` diz (ADR 0032): qual gate falhou e por quê, em 140 caracteres.

Também separa a espera do erro: se o único motivo é aguardar alguém (aprovação, aceite), o
status fica ``pending`` e não ``failure``. O merge continua bloqueado do mesmo jeito: o ruleset
exige ``success``.
"""

from collections.abc import Sequence
from dataclasses import dataclass

from hermes.contracts.report import HermesReport
from hermes.domain.findings import AWAITING_RULES, FindingClass, Severity
from hermes.domain.gate_jobs import GATE_LABEL
from hermes.domain.levels import Gate
from hermes.domain.status import CheckStatus

__all__ = ["StatusText", "status_text"]

_LIMIT = 140
_CONSEQUENCE = frozenset({"politica", "relatorio"})
"""Jobs que reprovam porque o relatório reprovou: o motivo está no relatório."""
_BAD = frozenset({CheckStatus.FAILED, CheckStatus.ERROR, CheckStatus.BLOCKED})


@dataclass(frozen=True)
class StatusText:
    state: str
    description: str


def _cut(text: str) -> str:
    return text if len(text) <= _LIMIT else text[: _LIMIT - 1] + "…"


def _failed_gates(report: HermesReport) -> list[str]:
    seen: dict[str, list[str]] = {}
    for gate in report.gates:
        if gate.status not in _BAD:
            continue
        label = GATE_LABEL.get(Gate(gate.gate), gate.gate)
        rules = seen.setdefault(label, [])
        blocking = (f.rule_id for f in gate.findings if f.severity == Severity.BLOCK)
        rules += [r for r in dict.fromkeys(blocking) if r not in rules]
    return [f"{name} ({', '.join(rules)})" if rules else name for name, rules in seen.items()]


def status_text(report: HermesReport | None, failures: Sequence[str]) -> StatusText | None:
    """Estado e descrição a partir do relatório; ``None`` = sem relatório, vale o dos jobs."""
    if report is None or not failures:
        return None
    if any(f.split(":")[0] not in _CONSEQUENCE for f in failures):
        return None
    blocks = [f for f in report.findings if f.severity == Severity.BLOCK]
    if blocks and all(f.rule_id in AWAITING_RULES for f in blocks):
        rules = ", ".join(dict.fromkeys(f.rule_id for f in blocks))
        return StatusText("pending", _cut(f"aguardando aprovação ({rules}); nada a corrigir"))
    infra = any(f.finding_class == FindingClass.INFRASTRUCTURE for f in blocks)
    gates = _failed_gates(report)
    if not gates and blocks:
        gates = [
            f"{GATE_LABEL[Gate.COMPLIANCE]} ({', '.join(dict.fromkeys(f.rule_id for f in blocks))})"
        ]
    if not gates:
        return None
    prefix = "infraestrutura, rode de novo: " if infra and len(gates) == 1 else ""
    noun = "gate falhou" if len(gates) == 1 else "gates falharam"
    return StatusText("failure", _cut(f"{prefix}{len(gates)} {noun}: {'; '.join(gates)}"))
