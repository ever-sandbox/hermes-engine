"""Linha de manutenção: regras puras, ruleset e bordas com fakes (ADR 0026)."""

import asyncio
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from hermes.adapters.containers import RunResult
from hermes.adapters.worktree import Worktree
from hermes.adapters.yaml_loader import dump_yaml
from hermes.domain.branch_protection import desired_lines_ruleset, protection_gaps
from hermes.domain.ci_event import facts_from_event
from hermes.domain.maintenance import (
    MaintenanceLine,
    downgrade_problem,
    governs,
    latest_in_series,
    parse_line,
    patch_only,
    upstream_shas,
)
from hermes.domain.org_setup import GovernanceSpec, desired_ruleset
from hermes.domain.targets import Stack, Target
from hermes.domain.versioning import Version
from hermes.services.execute import ExecOptions, _images
from hermes.services.maintenance_delivery import _supersede_same_line
from hermes.services.org_setup import plan_setup
from hermes.services.release import ReleaseItem, _notes
from hermes.services.validation import validate_worktree
from tests.unit.test_hotfix_rules import hermes_yml
from tests.unit.test_org_setup_service import HERMES_YML, ORG_YML, TODAY, FakeGitHub, _state

LINE = MaintenanceLine("release/api/1.2", "api", 1, 2)
SPEC = GovernanceSpec(1, True, False)


def test_names() -> None:
    assert parse_line("release/api/1.2") == LINE
    root = parse_line("release/1.2")
    assert root is not None and (root.target, root.prefix) == ("", "")
    for bad in ("release/api", "release/api/1.2.3", "release/api/v1.2", "release/a/b/1.2", None):
        assert parse_line(bad) is None
    assert parse_line("release/api/01.2") is None


def test_latest_is_the_one_of_the_series() -> None:
    tags = ["api/v1.2.0", "api/v1.2.10", "api/v1.3.0", "api/v1.2.11-rc.1", "v1.2.99", "web/v1.2.50"]
    assert latest_in_series(tags, LINE) == Version(1, 2, 10)
    assert latest_in_series(tags, LINE, below=Version(1, 2, 10)) == Version(1, 2, 0)
    assert latest_in_series(["api/v2.0.0"], LINE) is None


def test_messages() -> None:
    sha = "a" * 40
    assert upstream_shas(f"fix: x\n\n(cherry picked from commit {sha})") == (sha,)
    assert upstream_shas("(cherry picked from commit abc1234)") == ()
    assert patch_only("fix(api): x\n\nVersao: api=patch")
    for bad in ("feat: x", "fix!: x", "fix: x\n\n- feat(y): z", "fix: x\n\nVersão: web=major"):
        assert not patch_only(bad), bad


def test_downgrade_messages() -> None:
    new = Version(1, 2, 4)
    assert downgrade_problem(LINE, "1.2.3", new) is None
    for current in ("1.2.5", "1.3.0", "2.0.0", "1.1.0", "1.2.4", None, "1.2.3-rc.1"):
        assert downgrade_problem(LINE, current, new), current


def test_governance_files() -> None:
    assert all(governs(p) for p in ("hermes.yml", ".github/workflows/x.yml", "CODEOWNERS"))
    assert not any(governs(p) for p in (".hermes/hotfix/1.yml", "infra/x", "apps/api/hermes.yml"))


def test_line_events_are_never_trusted() -> None:
    push = {"ref": "refs/heads/release/api/1.2", "repository": {"default_branch": "main"}}
    facts = facts_from_event("push", push, "a" * 40)
    assert (facts.trusted, facts.line_branch) == (False, "release/api/1.2")
    main = facts_from_event("push", {**push, "ref": "refs/heads/main"}, "a" * 40)
    assert (main.trusted, main.line_branch) == (True, None)
    tag = facts_from_event("push", {**push, "ref": "refs/tags/release/1.2"}, "a" * 40)
    assert (tag.trusted, tag.line_branch) == (False, None)
    default = {"ref": "refs/heads/release/1", "repository": {"default_branch": "release/1"}}
    facts = facts_from_event("push", default, "a" * 40)
    assert (facts.trusted, facts.line_branch) == (True, None)


# --------------------------------------------------------------------- proteção


def test_protection_must_be_at_least_the_one_of_main() -> None:
    main, line = desired_ruleset(SPEC)["rules"], desired_lines_ruleset(SPEC)["rules"]
    assert protection_gaps(line, main) == []
    assert protection_gaps([], main)
    weaker = desired_lines_ruleset(GovernanceSpec(0, False, False))["rules"]
    gaps = protection_gaps(weaker, main)
    assert any("aprovação" in g for g in gaps)
    assert any("require_code_owner_review" in g for g in gaps)
    # o ruleset da main estendido à linha não basta: falta o check que só engine novo publica
    assert any("Hermes Linha" in g for g in protection_gaps(main, main))
    extra = {
        "type": "required_status_checks",
        "parameters": {"required_status_checks": [{"context": "auditoria"}]},
    }
    assert protection_gaps(line, [*main, extra]) == ["check obrigatório 'auditoria' ausente"]


def _lines_step(org_yml: str, yml: str) -> Any:
    gh = FakeGitHub(_state(**{"file:acme/app:hermes.yml": yml}))
    steps = {s.target: s for s in plan_setup(gh, "acme", org_yml, TODAY)}
    return steps.get("acme/app ruleset das linhas")


def test_setup_protects_release_only_when_on() -> None:
    assert _lines_step(ORG_YML, HERMES_YML) is None
    on = HERMES_YML.replace("ciclo:\n", "ciclo:\n  linhas_de_manutencao: true\n")
    step = _lines_step(ORG_YML, on)
    body = step.apply.args[2]
    assert (step.status, body["name"], body["bypass_actors"]) == ("criar", "hermes-linhas", [])
    assert "refs/heads/release/**/*" in body["conditions"]["ref_name"]["include"]
    org = ORG_YML + "  linhas_de_manutencao: true\n"
    assert _lines_step(org, HERMES_YML) is not None
    assert _lines_step(org, on.replace("true", "false")) is None


def test_main_ruleset_did_not_change() -> None:
    kinds = [r["type"] for r in desired_ruleset(SPEC)["rules"]]
    assert kinds == [
        "deletion",
        "non_fast_forward",
        "required_linear_history",
        "pull_request",
        "required_status_checks",
    ]


# --------------------------------------------------------------------- bordas


def test_line_publishes_only_its_target(tmp_path: Path) -> None:
    for name in ("api", "web"):
        (tmp_path / name).mkdir()
        (tmp_path / name / "Dockerfile").write_text("FROM scratch\n")
    published: list[str] = []

    class Runner:
        async def publish_image(self, dockerfile: str, address: str, *_: str) -> RunResult:
            published.append(address)
            return RunResult(True, 0, f"{address}@sha256:{'1' * 64}", 0)

        async def crane(self, args: Any, *_: Any) -> Any:
            return SimpleNamespace(ok=True, log="")

    targets = [Target(n, Stack.DOTNET, f"{n}/x.csproj") for n in ("api", "web")]
    opts = ExecOptions("loja", "a" * 40, "ghcr.io/acme", True, repo="acme/loja", token="t")
    asyncio.run(_images(Runner(), tmp_path, targets, opts))  # type: ignore[arg-type]
    assert len(published) == 2
    published.clear()
    only = ExecOptions(
        "loja",
        "a" * 40,
        "ghcr.io/acme",
        True,
        token="t",
        publish_only=frozenset({"api"}),
        repo="acme/loja",
    )
    asyncio.run(_images(Runner(), tmp_path, targets, only))  # type: ignore[arg-type]
    assert [a.split(":")[0] for a in published] == ["ghcr.io/acme/loja/api"]


def test_release_notes_of_a_line_start_at_the_previous_patch() -> None:
    asked: list[str | None] = []

    class Repo:
        def tags(self) -> tuple[str, ...]:
            return ("api/v1.2.3", "api/v1.2.4", "api/v2.0.0")

        def messages(self, since: str | None, head: str, paths: Any) -> tuple[str, ...]:
            asked.append(since)
            return ("fix(api): x",)

    target = Target("apps/backend/api", Stack.DOTNET, "x")
    item = ReleaseItem(target, "i", "sha256:1", "1.2.4", "c" * 40, 1, line="release/api/1.2")
    assert "desde `api/v1.2.3`" in _notes(Repo(), item, ["api"])  # type: ignore[arg-type]
    _notes(Repo(), ReleaseItem(target, "i", "d", "2.0.1", "c" * 40, 1), ["api"])  # type: ignore[arg-type]
    assert asked == ["api/v1.2.3", "api/v2.0.0"]


def test_newer_urgent_pr_closes_the_one_of_the_same_line() -> None:
    closed: list[str] = []

    class PRs:
        def open_prs_with_prefix(self, prefix: str) -> list[tuple[int, str]]:
            return [(10, "hermes/hotfix-1-a"), (11, "hermes/hotfix-2-b"), (12, "hermes/hotfix-3-c")]

        def files_at(self, number: int, branch: str) -> dict[str, str | None]:
            line = {10: LINE.branch, 11: ""}[number]
            return {f".hermes/hotfix/{number}.yml": dump_yaml({"linha": line}), "x": None}

        def close_open_with_prefix(self, head: str, *_: Any) -> list[int]:
            closed.append(head)
            return [10]

    data = SimpleNamespace(ctx=SimpleNamespace(brand=_brand()))
    lines = _supersede_same_line(PRs(), data, LINE.branch, 12)  # type: ignore[arg-type]
    assert closed == ["hermes/hotfix-1-a"]
    assert lines == ["PR #10 fechado (substituído pelo da mesma linha)"]


def _brand() -> Any:
    from hermes.domain.branding import DEFAULT_BRAND  # noqa: PLC0415

    return DEFAULT_BRAND


@pytest.mark.parametrize(("hotfix", "caller", "expected"), [(True, True, 0), (False, False, 2)])
def test_incomplete_config_is_warned(
    tmp_path: Path, hotfix: bool, caller: bool, expected: int
) -> None:
    text = hermes_yml(hotfix, hotfix).replace("ciclo:\n", "ciclo:\n  linhas_de_manutencao: true\n")
    (tmp_path / "hermes.yml").write_text(text)
    workflow = tmp_path / ".github/workflows/hermes.yml"
    workflow.parent.mkdir(parents=True)
    workflow.write_text("branches: [main, 'release/**']" if caller else "branches: [main]")
    found = validate_worktree(Worktree(tmp_path), None, date(2026, 12, 1))
    assert [f.rule_id for f in found if f.rule_id == "LIN009"] == ["LIN009"] * expected
