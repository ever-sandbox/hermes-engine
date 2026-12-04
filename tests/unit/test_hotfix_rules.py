"""Regras de hotfix no CI do PR (``services/hotfix_rules``), com a política lida da base."""

from collections.abc import Mapping, Sequence
from datetime import timedelta
from typing import Any

from hermes.adapters.github_prs import PrSummary
from hermes.adapters.yaml_loader import dump_yaml
from hermes.domain.freeze import PrIdentity
from hermes.domain.hotfix import record_path
from hermes.domain.promotion import origin_path, overlay_path, with_image_digest
from hermes.services.hotfix_rules import HotfixCheck, base_hotfix, hotfix_findings, overdue_warning
from tests.unit.pr_fakes import PeopleFakes
from tests.unit.test_hotfix import D1, MERGED, record
from tests.unit.test_promotion import CONFIG

NOW = MERGED + timedelta(hours=1)
LATE = MERGED + timedelta(hours=49)
DECLARE = PrIdentity(5, "fix(api): corrige login [INC-123]", "hotfix/login")
URGENT = PrIdentity(6, "hermes: hotfix 1 para prod (ccccccc)", "hermes/hotfix-1-ccccccc")
COMMON = PrIdentity(7, "docs: pós-mortem do hotfix 1", "docs/posmortem")


def hermes_yml(hotfix: bool = True, channel: bool = True) -> str:
    data = CONFIG.model_dump(mode="json", by_alias=True, exclude_none=True)
    if hotfix:
        data["ciclo"]["hotfix"] = {"declarantes": ["acme*plantao"], "aprovadores": ["lia", "dora"]}
    if channel:
        data["ciclo"]["canais"] = ["pull_request", "merge_main", "hotfix_pr"]
    return dump_yaml(data)


class FakePRs(PeopleFakes):
    def __init__(
        self,
        reviews: Sequence[tuple[str, str]] = (),
        origin: PrSummary | None = None,
        team: Sequence[str] = ("dora",),
    ) -> None:
        self.reviews = list(reviews)
        self.origin = origin
        self.team = set(team)

    def author_and_reviews(self, number: int) -> tuple[str, list[tuple[str, str]]]:
        return "hermes-pat", self.reviews

    def is_team_member(self, org: str, team: str, user: str) -> bool:
        return user in self.team

    def current_labelers(self, number: int, label: str) -> list[str]:
        return ["hermes-pat"]

    def summary(self, number: int) -> PrSummary | None:
        return self.origin


ORIGIN = PrSummary(42, "fix(api): corrige login [INC-123]", "dora", "hotfix/login", True)


def check(
    pr: PrIdentity,
    base: Mapping[str, str],
    head: Mapping[str, str] | None = None,
    author: str = "dora",
    now: Any = NOW,
    dev_mode: bool = False,
) -> HotfixCheck:
    head = dict(base) | dict(head or {})
    changed = sorted(p for p in head if base.get(p) != head.get(p))
    changed += sorted(p for p in base if p not in head)
    return HotfixCheck(pr, author, changed, frozenset(base), base.get, head.get, now, dev_mode)


def rules(prs: Any, c: HotfixCheck) -> list[str]:
    return [f.rule_id for f in hotfix_findings(prs, c).findings]


def test_policy_comes_from_the_base_and_fails_closed() -> None:
    assert base_hotfix({"hermes.yml": hermes_yml()}.get).enabled
    assert base_hotfix({"hermes.yml": hermes_yml()}.get).production == "prod"
    assert not base_hotfix({"hermes.yml": hermes_yml(channel=False)}.get).enabled
    assert not base_hotfix({"hermes.yml": "não é: [yaml"}.get).enabled
    assert not base_hotfix({}.get).enabled


def test_declaring_a_hotfix() -> None:
    base = {"hermes.yml": hermes_yml()}
    assert rules(FakePRs(), check(DECLARE, base)) == []
    assert rules(FakePRs(), check(DECLARE, base, author="eva")) == ["HOT002"]
    turned_on_in_the_pr = check(DECLARE, {"hermes.yml": hermes_yml(False, False)}, base)
    assert rules(FakePRs(), turned_on_in_the_pr) == ["HOT001"]


def test_overdue_post_mortem_blocks_new_hotfix_and_warns_elsewhere() -> None:
    base = {"hermes.yml": hermes_yml(), record_path(1): dump_yaml(record().to_doc())}
    late = hotfix_findings(FakePRs(), check(DECLARE, base, now=LATE)).findings
    assert [(f.rule_id, f.severity.value) for f in late] == [("HOT005", "block")]
    other = hotfix_findings(FakePRs(), check(COMMON, base, now=LATE)).findings
    assert [(f.rule_id, f.severity.value) for f in other] == [("HOT005", "warn")]
    assert rules(FakePRs(), check(DECLARE, base, now=NOW)) == []
    assert [f.rule_id for f in overdue_warning(base.get, base, LATE)] == ["HOT005"]


def test_post_mortem_pr_may_only_fill_the_url() -> None:
    base = {"hermes.yml": hermes_yml(), record_path(1): dump_yaml(record().to_doc())}
    filled = dump_yaml(record(url="https://wiki.example/pm/1").to_doc())
    assert rules(FakePRs(), check(COMMON, base, {record_path(1): filled})) == []
    forged = dump_yaml(record(2).to_doc())
    assert rules(FakePRs(), check(COMMON, base, {record_path(2): forged})) == ["HOT007"]


def _urgent_head(digest: str = D1, extra: Mapping[str, str] | None = None) -> dict[str, str]:
    overlay = dump_yaml(with_image_digest({}, "ghcr.io/acme/api", digest, "apps-api"))
    return {
        record_path(1): dump_yaml(record().to_doc()),
        overlay_path("apps-api", "prod"): overlay,
        origin_path("apps-api", "prod"): "alvo: apps-api\n",
        **(extra or {}),
    }


def test_valid_urgent_pr_releases_its_digests_after_approval() -> None:
    base = {"hermes.yml": hermes_yml()}
    approved = FakePRs([("lia", "APPROVED")], ORIGIN)
    outcome = hotfix_findings(approved, check(URGENT, base, _urgent_head(), author="hermes-pat"))
    assert outcome.findings == ()
    assert outcome.allowed == frozenset({("apps-api", D1)})


def test_urgent_pr_approval_excludes_author_and_declarant() -> None:
    base = {"hermes.yml": hermes_yml()}
    head = _urgent_head()
    by_declarant = FakePRs([("dora", "APPROVED")], ORIGIN)
    found = hotfix_findings(by_declarant, check(URGENT, base, head, author="hermes-pat"))
    assert [f.rule_id for f in found.findings] == ["HOT006"]
    assert found.allowed == frozenset({("apps-api", D1)})  # o REL002 libera; o HOT006 barra
    # modo dev: como no PRD001, a etiqueta hermes:aprovado do autor vale, e o declarante conta
    dev = check(URGENT, base, head, author="hermes-pat", dev_mode=True)
    assert rules(FakePRs([], ORIGIN, team=()), dev) == []
    assert rules(FakePRs([("dora", "APPROVED")], ORIGIN), dev) == []


def test_tampered_urgent_pr_is_refused() -> None:
    base = {"hermes.yml": hermes_yml()}
    ok = FakePRs([("lia", "APPROVED")], ORIGIN)
    other = "sha256:" + "9" * 64
    tampered = check(URGENT, base, _urgent_head(other), author="hermes-pat")
    outcome = hotfix_findings(ok, tampered)
    assert [f.rule_id for f in outcome.findings] == ["HOT008"]
    assert outcome.allowed == frozenset()
    extra = check(URGENT, base, _urgent_head(extra={"apps/api/x.cs": "x"}), author="hermes-pat")
    assert rules(ok, extra) == ["HOT008"]
    not_hotfix = FakePRs([("lia", "APPROVED")], PrSummary(42, "fix: x", "dora", "fix/x", True))
    assert rules(not_hotfix, check(URGENT, base, _urgent_head(), author="hermes-pat")) == ["HOT008"]
    disabled = check(URGENT, {"hermes.yml": hermes_yml(False, False)}, _urgent_head())
    assert rules(ok, disabled) == ["HOT008"]


def test_urgent_pr_is_exactly_what_hermes_would_open() -> None:
    base = {"hermes.yml": hermes_yml()}
    approved = FakePRs([("lia", "APPROVED")], ORIGIN)
    folder = overlay_path("apps-api", "prod").rsplit("/", 1)[0]
    plain = with_image_digest({}, "ghcr.io/acme/api", D1, "apps-api")
    renamed = [{**plain["images"][0], "newName": "ghcr.io/evil/x"}]
    for extra in (
        {f"{folder}/patch.yaml": "x: 1\n"},
        {f"{folder}/kustomization.yml": dump_yaml(plain)},
        {overlay_path("apps-api", "prod"): dump_yaml({**plain, "patches": [{"path": "p"}]})},
        {overlay_path("apps-api", "prod"): dump_yaml({**plain, "images": renamed})},
    ):
        c = check(URGENT, base, _urgent_head(extra=extra), author="hermes-pat")
        found = hotfix_findings(approved, c)  # type: ignore[arg-type]
        assert [f.rule_id for f in found.findings] == ["HOT008"], extra
        assert found.allowed == frozenset()
