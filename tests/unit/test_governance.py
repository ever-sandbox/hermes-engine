from datetime import date

from hermes.domain.governance import (
    SecuritySetting,
    WaiverEntry,
    compare_head,
    evaluate_waivers,
)
from hermes.domain.levels import GateMode, SecurityLevel

TODAY = date(2026, 12, 1)
NEVER = ("secrets", "critical-vuln")


def _w(rule: str = "sast", days: int = 30, start: date = date(2026, 11, 20)) -> WaiverEntry:
    return WaiverEntry(rule, None, "acme*time", start, date.fromordinal(start.toordinal() + days))


def test_valid_waiver_is_active() -> None:
    active, findings = evaluate_waivers([_w()], TODAY, 90, NEVER)
    assert len(active) == 1
    assert findings == ()


def test_waiver_rules() -> None:
    _, findings = evaluate_waivers(
        [_w("secrets"), _w(days=200), _w(start=date(2026, 1, 1))], TODAY, 90, NEVER
    )
    assert [f.rule_id for f in findings] == ["WAI003", "WAI002", "WAI001"]
    assert not any(f.waivable for f in findings)


BRONZE = SecuritySetting(SecurityLevel.BRONZE, GateMode.BLOCK)


def test_pr_cannot_weaken_security() -> None:
    weaker = SecuritySetting(SecurityLevel.WOOD, GateMode.BLOCK)
    assert [f.rule_id for f in compare_head(BRONZE, weaker, [], [], ["hermes.yml"])] == ["GOV009"]
    observe = SecuritySetting(SecurityLevel.BRONZE, GateMode.OBSERVE)
    assert [f.rule_id for f in compare_head(BRONZE, observe, [], [], [])] == ["GOV009"]


def test_pr_can_tighten() -> None:
    gold = SecuritySetting(SecurityLevel.GOLD, GateMode.BLOCK)
    assert compare_head(BRONZE, gold, [], [], ["hermes.yml"]) == ()


def test_waiver_with_code_is_blocked_but_alone_is_fine() -> None:
    added = [_w()]
    with_code = compare_head(BRONZE, BRONZE, [], added, [".hermes/waivers.yml", "apps/a.cs"])
    assert [f.rule_id for f in with_code] == ["GOV008"]
    assert compare_head(BRONZE, BRONZE, [], added, [".hermes/waivers.yml"]) == ()


def test_waiver_created_in_the_future_is_refused() -> None:
    """O limite de validade conta de uma data que já passou."""
    future = _w(days=60, start=date(2030, 1, 1))
    active, findings = evaluate_waivers([future], TODAY, 90, NEVER)
    assert active == ()
    assert [(f.rule_id, f.severity.value, f.waivable) for f in findings] == [
        ("WAI004", "block", False)
    ]
    tomorrow = _w(days=90, start=date(2026, 12, 2))
    assert evaluate_waivers([tomorrow], TODAY, 90, NEVER)[0] == ()
    today = _w(days=90, start=TODAY)
    assert evaluate_waivers([today], TODAY, 90, NEVER)[0] == (today,)
