"""Garantias trunk-based (ADR 0035): regras puras, isenções, waivers e afrouxamento."""

from datetime import date

import pytest

from hermes.domain.findings import Severity
from hermes.domain.governance import WaiverEntry
from hermes.domain.loosening import CycleView, loosened
from hermes.domain.trunk import (
    DEFAULT_IGNORE,
    MainState,
    PrShape,
    TrunkMode,
    TrunkPolicy,
    TrunkPrefs,
    age_days,
    counted_lines,
    main_state,
    resolve_trunk,
    trunk_findings,
    trunk_loosened,
    waive_trunk,
)

RED = MainState(red=True, since="a" * 40, culprit="feat: quebra (#7)")


def _pr(**over: object) -> PrShape:
    base: dict[str, object] = {
        "title": "feat: algo",
        "branch": "feat/algo",
        "age_days": 1,
        "lines": 10,
        "main": MainState(red=False),
    }
    return PrShape(**{**base, **over})  # type: ignore[arg-type]


def _rules(policy: TrunkPolicy, pr: PrShape) -> dict[str, Severity]:
    return {f.rule_id: f.severity for f in trunk_findings(policy, pr)}


def test_small_fresh_pr_on_green_main_has_nothing() -> None:
    assert trunk_findings(TrunkPolicy(), _pr()) == []


def test_defaults_warn_with_the_numbers() -> None:
    found = trunk_findings(TrunkPolicy(), _pr(age_days=5, lines=900, main=RED))
    assert {f.rule_id: f.severity for f in found} == {
        "TBD001": Severity.WARN,
        "TBD002": Severity.WARN,
        "TBD003": Severity.WARN,
    }
    text = " | ".join(f.message for f in found)
    assert "branch com 5 dias; o limite é 3" in text
    assert "PR com 900 linhas alteradas; o limite é 400" in text
    assert "vermelha desde aaaaaaa: feat: quebra (#7)" in text
    assert "aviso: ainda não reprova" in text
    assert "git revert aaaaaaa" in found[2].fix


def test_limit_itself_passes() -> None:
    assert trunk_findings(TrunkPolicy(), _pr(age_days=3, lines=400)) == []


def test_block_mode_blocks_and_has_no_warning_note() -> None:
    policy = TrunkPolicy(mode=TrunkMode.BLOCK, red_main=TrunkMode.BLOCK)
    found = trunk_findings(policy, _pr(lines=401, main=RED))
    assert {f.severity for f in found} == {Severity.BLOCK}
    assert all("aviso" not in f.message for f in found)


def test_red_main_has_its_own_mode() -> None:
    policy = TrunkPolicy(mode=TrunkMode.OFF, red_main=TrunkMode.BLOCK)
    assert _rules(policy, _pr(age_days=9, lines=9000, main=RED)) == {"TBD003": Severity.BLOCK}
    assert _rules(TrunkPolicy(red_main=TrunkMode.OFF), _pr(main=RED)) == {}


@pytest.mark.parametrize(
    "title", ["fix: conserta", "fix(api)!: conserta", "revert: volta x", 'Revert "feat: quebra"']
)
def test_fix_and_revert_enter_a_red_main(title: str) -> None:
    assert trunk_findings(TrunkPolicy(), _pr(title=title, main=RED)) == []


def test_red_main_from_a_promotion_points_to_the_code_prs() -> None:
    culprit = "hermes: promover dev (38df579) · etapa 2/5 · root 0.5.1 (#250)"
    red = MainState(red=True, since="b" * 40, culprit=culprit, causes=(249,))
    [found] = trunk_findings(TrunkPolicy(), _pr(main=red))
    assert "reverta o PR de código que a promoção levou, #249" in found.fix
    assert "git revert bbbbbbb" not in found.fix
    unknown = MainState(red=True, since="b" * 40, culprit=culprit)
    [found] = trunk_findings(TrunkPolicy(), _pr(main=unknown))
    assert "reverta o PR de código que a promoção levou (botão Revert" in found.fix


def test_unknown_main_is_not_red() -> None:
    assert trunk_findings(TrunkPolicy(), _pr(main=None)) == []


@pytest.mark.parametrize("over", [{"branch": "hermes/promover-dev-abc"}, {"line_pr": True}])
def test_robot_and_line_prs_are_exempt(over: dict[str, object]) -> None:
    assert trunk_findings(TrunkPolicy(), _pr(age_days=30, lines=9000, main=RED, **over)) == []


def test_hotfix_is_exempt_only_from_branch_age() -> None:
    found = _rules(TrunkPolicy(), _pr(branch="hotfix/pix", age_days=30, lines=9000))
    assert found == {"TBD002": Severity.WARN}


def test_counted_lines_skip_binaries_and_ignored() -> None:
    numstat = [
        ("api/Program.cs", 120),
        ("web/package-lock.json", 5000),
        ("api/obj/generated/Api.g.cs", 800),
        ("go.sum", 300),
        ("api/packages.lock.json", 700),
        ("logo.png", None),
        ("docs/a.md", 3),
    ]
    assert counted_lines(numstat, DEFAULT_IGNORE) == 123
    assert counted_lines(numstat, ()) == 120 + 5000 + 800 + 300 + 700 + 3
    assert counted_lines([("docs/x/y.md", 9), ("docs/z.md", 1)], ("docs/*.md",)) == 9


def test_main_state_skips_pending_and_finds_the_culprit() -> None:
    history = [
        ("c3", "feat: c (#3)", "pending"),
        ("c2", "feat: b (#2)", "failure"),
        ("c1", "feat: a (#1)", "error"),
        ("c0", "feat: z (#0)", "success"),
    ]
    assert main_state(history) == MainState(red=True, since="c1", culprit="feat: a (#1)")
    assert main_state([("c", "x", "success"), ("b", "y", "failure")]) == MainState(red=False)
    assert main_state([("c", "x", "pending"), ("b", "y", None)]) is None


def test_age_is_counted_from_the_oldest_commit() -> None:
    day = 86_400
    assert age_days([10 * day, 6 * day], 10 * day + 5) == 4
    assert age_days([], 0) is None


def test_resolve_org_then_repo_field_by_field() -> None:
    org = TrunkPrefs(mode=TrunkMode.BLOCK, max_lines=600)
    repo = TrunkPrefs(max_lines=300, ignore=("**/*.snap",))
    policy = resolve_trunk(org, None, repo)
    assert policy == TrunkPolicy(TrunkMode.BLOCK, 3, 300, ("**/*.snap",), TrunkMode.WARN)


def _waiver(rule: str, target: str | None = None) -> WaiverEntry:
    return WaiverEntry(rule, target, "ana", date(2026, 12, 1), date(2026, 12, 30))


def test_waiver_per_rule_turns_it_into_info() -> None:
    found = trunk_findings(TrunkPolicy(mode=TrunkMode.BLOCK), _pr(age_days=9, lines=999))
    waived = waive_trunk(found, [_waiver("pr-grande"), _waiver("sast")])
    by_rule = {f.rule_id: f for f in waived}
    assert by_rule["TBD002"].severity is Severity.INFO
    assert by_rule["TBD002"].message.startswith("dispensado por waiver de ana até 2026-12-30")
    assert by_rule["TBD001"].severity is Severity.BLOCK


def test_waiver_with_target_does_not_apply() -> None:
    found = trunk_findings(TrunkPolicy(), _pr(lines=999))
    assert waive_trunk(found, [_waiver("pr-grande", "api")])[0].severity is Severity.WARN


def test_loosening_trunk_is_listed() -> None:
    before = TrunkPolicy(mode=TrunkMode.BLOCK, red_main=TrunkMode.BLOCK)
    after = TrunkPolicy(
        mode=TrunkMode.WARN,
        max_days=7,
        max_lines=1000,
        ignore=(*DEFAULT_IGNORE, "src/**"),
        red_main=TrunkMode.OFF,
    )
    assert trunk_loosened(before, after) == [
        "trunk.modo de block para warn",
        "trunk.main_vermelha de block para desligado",
        "aumenta a idade máxima da branch para 7 dias",
        "aumenta o tamanho máximo do PR para 1000 linhas",
        "ignora no tamanho do PR: src/**",
    ]
    assert trunk_loosened(after, before) == []


def test_loosening_trunk_reaches_gov010() -> None:
    base = CycleView(trunk=TrunkPolicy(mode=TrunkMode.BLOCK))
    assert loosened(base, CycleView(), ()) == ["trunk.modo de block para warn"]


def test_waiver_hint_says_how_and_where() -> None:
    found = trunk_findings(TrunkPolicy(), _pr(age_days=5, lines=900))
    fixes = {f.rule_id: f.fix for f in found}
    assert "Abra um PR só com o `.hermes/waivers.yml` (regra `branch-longa`" in fixes["TBD001"]
    assert "(regra `pr-grande`, com dono, motivo e validade)" in fixes["TBD002"]
    assert "Peça o waiver" not in " ".join(fixes.values())
