from dataclasses import replace
from datetime import date

from hermes.domain.findings import Finding, FindingClass, Severity
from hermes.domain.governance import WaiverEntry
from hermes.domain.levels import Gate
from hermes.domain.waiving import gate_of, waive

PATHS = {"loja-api": "apps/backend/loja-api", "web-portal": "apps/frontend/web-portal"}


def _finding(rule: str, target: str | None, message: str = "falhou") -> Finding:
    return Finding(rule, Severity.BLOCK, FindingClass.VALIDATION, message, "corrija", target)


def _waiver(rule: str, target: str | None) -> WaiverEntry:
    return WaiverEntry(rule, target, "ana", date(2026, 11, 1), date(2026, 12, 31))


def test_waiver_by_gate_and_target_downgrades_the_finding() -> None:
    findings = [_finding("SAS001", "loja-api"), _finding("SAS001", "web-portal")]
    out, waived = waive(findings, [_waiver("sast", "apps/backend/loja-api")], PATHS)
    assert out[0].severity is Severity.INFO
    assert out[0].message.startswith("dispensado por waiver de ana até 2026-12-31: ")
    assert out[1].severity is Severity.BLOCK
    assert waived == {(Gate.SAST, "loja-api")}


def test_waiver_without_target_covers_the_whole_repository() -> None:
    out, waived = waive([_finding("TST001", "web-portal")], [_waiver("test", None)], PATHS)
    assert out[0].severity is Severity.INFO
    assert waived == {(Gate.TEST, "web-portal")}


def test_critical_vulnerability_and_other_gates_are_never_waived() -> None:
    """Quem diz que há CRITICAL é o relatório estruturado (achado não dispensável)."""
    critical = replace(_finding("VUL001", None, "achados resumidos"), waivable=False)
    other = _finding("SCA001", "loja-api")
    out, waived = waive([critical, other], [_waiver("vulnerability", None)], PATHS)
    assert [f.severity for f in out] == [Severity.BLOCK, Severity.BLOCK]
    assert waived == set()
    assert gate_of("SIG002") is Gate.SIGNATURE
    assert gate_of("PRD001") is None


def test_the_word_critical_in_the_text_decides_nothing() -> None:
    high = _finding("VUL001", None, "HIGH CVE-2026-1: pacote critical-path 1.0 (CRITICAL no nome)")
    out, _ = waive([high], [_waiver("vulnerability", None)], PATHS)
    assert out[0].severity is Severity.INFO
