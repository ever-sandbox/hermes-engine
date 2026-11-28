import pytest

from hermes.domain.findings import ExitCode, Finding, FindingClass, Severity, exit_code_for
from hermes.domain.status import CheckStatus, is_success


def _f(cls: FindingClass, sev: Severity = Severity.BLOCK) -> Finding:
    return Finding("TST001", sev, cls, "msg", "fix")


def test_no_findings_pass() -> None:
    assert exit_code_for([]) is ExitCode.PASS


def test_only_blocking_findings_count() -> None:
    assert exit_code_for([_f(FindingClass.CONFIG, Severity.WARN)]) is ExitCode.PASS


@pytest.mark.parametrize(
    ("classes", "expected"),
    [
        ([FindingClass.VALIDATION, FindingClass.POLICY], ExitCode.BLOCKED_BY_POLICY),
        ([FindingClass.POLICY, FindingClass.CONFIG], ExitCode.CONFIG_ERROR),
        ([FindingClass.CONFIG, FindingClass.INFRASTRUCTURE], ExitCode.INFRASTRUCTURE_ERROR),
        ([FindingClass.VALIDATION], ExitCode.CHECK_FAILED),
    ],
)
def test_precedence(classes: list[FindingClass], expected: ExitCode) -> None:
    assert exit_code_for(_f(c) for c in classes) is expected


def test_rule_id_format_is_enforced() -> None:
    with pytest.raises(ValueError, match="rule_id"):
        Finding("bad", Severity.BLOCK, FindingClass.CONFIG, "m", "f")


def test_unexplained_states_are_not_success() -> None:
    assert not is_success(CheckStatus.ERROR)
    assert not is_success(CheckStatus.BLOCKED)
    assert is_success(CheckStatus.SKIPPED_INERT)
