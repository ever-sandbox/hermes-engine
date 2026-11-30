"""Avisos para quem segue o tutorial num repositório fora da governança da org."""

from typing import Any

import pytest

from hermes.adapters.github import GitHubError
from hermes.adapters.github_prs import PullRequests
from hermes.domain.ci_event import EventFacts
from hermes.domain.org_setup import ungoverned_finding
from hermes.domain.promotion import EnvSpec
from hermes.entrypoints.event_context import governance_findings
from hermes.services.ci_run import _pr_preview
from hermes.services.overlays import HermesPr, open_hermes_pr_numbered, try_auto_merge
from hermes.services.pr_texts import auto_merge_warning, promotion_body
from hermes.services.versioning import PrPreview
from tests.unit.test_pr_texts import BRAND
from tests.unit.test_promotion import FakePRs

ORG = """
version: 1
engine: {repo: acme/hermes-engine, ref: hermes/v0.1.0}
registry: ghcr.io/acme
aprovadores_padrao: [ana]
governanca: {repositorios: [loja]}
"""

REFUSED = "GitHub recusou o auto-merge: Pull request Auto merge is not allowed for this repository"


def test_ungoverned_repo_is_a_warning_with_the_fix() -> None:
    assert ungoverned_finding("loja", ["loja"]) is None
    assert ungoverned_finding("Loja", ["loja"]) is None
    found = ungoverned_finding("tutorial", ["loja"])
    assert found is not None
    assert (found.rule_id, found.severity) == ("GOV002", "warn")
    assert "'Hermes CI'" in found.message
    assert "auto-merge" in found.message
    assert "squash" in found.message
    assert "hermes setup org --apply" in found.fix


def test_governance_findings_only_in_ci_with_org_config(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("GITHUB_REPOSITORY", raising=False)
    assert governance_findings(ORG, "org", "acme/tutorial") == ()
    monkeypatch.setenv("GITHUB_REPOSITORY", "acme/tutorial")
    assert governance_findings(None, "org", "acme/tutorial") == ()
    assert governance_findings(ORG, "org", "acme/loja") == ()
    assert [f.rule_id for f in governance_findings(ORG, "org", "acme/tutorial")] == ["GOV002"]


class GraphQlGh:
    def __init__(self, answer: Any) -> None:
        self.answer = answer

    def call(self, method: str, path: str, body: Any = None) -> Any:
        return self.answer


def test_enable_auto_merge_raises_on_graphql_errors() -> None:
    def prs(answer: Any) -> PullRequests:
        return PullRequests(GraphQlGh(answer), "acme/x")  # type: ignore[arg-type]

    ok = {"data": {"enablePullRequestAutoMerge": {"pullRequest": {"number": 9}}}}
    prs(ok).enable_auto_merge("n")
    refused = {"errors": [{"message": "Auto merge is not allowed for this repository"}]}
    with pytest.raises(GitHubError, match="not allowed"):
        prs(refused).enable_auto_merge("n")


class RefusingPRs(FakePRs):
    def enable_auto_merge(self, node_id: str) -> None:
        raise GitHubError(REFUSED)


def _pr() -> HermesPr:
    return HermesPr("hermes/promover-dev", "a" * 40, "main", {}, "t", "b", "hermes/", True)


def test_auto_merge_refused_is_logged_and_does_not_crash() -> None:
    number, lines = open_hermes_pr_numbered(RefusingPRs(), _pr())  # type: ignore[arg-type]
    assert number == 9
    assert lines[1] == (
        "⚠ PR #9: auto-merge não ligou: o repositório não permite auto-merge "
        "(Settings → Allow auto-merge). Faça o merge manual ou rode hermes setup org"
    )
    ok = FakePRs()
    _, lines = open_hermes_pr_numbered(ok, _pr())  # type: ignore[arg-type]
    assert "auto-merge" in ok.calls
    assert not any("não ligou" in line for line in lines)


def test_try_auto_merge_turns_refusal_into_a_line() -> None:
    assert try_auto_merge(RefusingPRs(), 7, "n")[0].startswith("⚠ PR #7")  # type: ignore[arg-type]
    assert try_auto_merge(FakePRs(), 7, "n") == []  # type: ignore[arg-type]


def test_other_refusals_show_the_github_message() -> None:
    line = auto_merge_warning(3, "GitHub recusou o auto-merge: Pull request is in clean status")
    assert "o GitHub recusou (GitHub recusou o auto-merge: Pull request is in clean status)" in line
    assert line.endswith("Faça o merge manual ou rode hermes setup org")


def test_promotion_body_does_not_claim_auto_merge_is_on() -> None:
    env = EnvSpec("dev", None, True, False, (), True, ())
    body = promotion_body(BRAND, env, "build", "b" * 40, [])
    assert "Auto-merge ligado" not in body
    assert "**Auto-merge pedido.**" in body
    assert "o merge é manual" in body


def test_version_preview_uses_pr_title_only_on_pr_events() -> None:
    a, b = "a" * 40, "b" * 40
    pr = EventFacts("pull_request", a, b, 7, pr_title="feat: tela")
    assert _pr_preview(pr) == PrPreview(b, "feat: tela")
    queue = EventFacts("merge_group", a, b, 7, pr_title="fix: ajuste")
    assert _pr_preview(queue) == PrPreview(b, "fix: ajuste")
    assert _pr_preview(EventFacts("push", a, b, trusted=True)) is None
    assert _pr_preview(EventFacts("pull_request", a, b, 7)) is None
    assert _pr_preview(EventFacts("pull_request", a, None, 7, pr_title="feat: x")) is None


def test_delivery_warnings_become_actions_annotations(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from hermes.entrypoints.delivery_commands import _write_lines  # noqa: PLC0415

    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    _write_lines(["tag criada", "⚠ a versão 1.0.0 já existe"])
    assert capsys.readouterr().out == "tag criada\n⚠ a versão 1.0.0 já existe\n"
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    _write_lines(["⚠ a versão 1.0.0 já existe"])
    assert capsys.readouterr().out == "::warning title=Hermes::a versão 1.0.0 já existe\n"
