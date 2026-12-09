"""Linha de manutenção (ADR 0026): recusas e caminho feliz contra um git real."""

from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from hermes.contracts.report import Artifact
from hermes.domain.hotfix import HotfixRecord, record_path
from hermes.domain.promotion import origin_path, overlay_path
from hermes.domain.versioning import Version
from hermes.services.candidate import ReleaseContext
from hermes.services.hotfix_pr import HotfixInput
from hermes.services.maintenance import (
    history_problems,
    line_next,
    line_upstreams,
    open_line,
    protection_problems,
)
from hermes.services.maintenance_delivery import LineGate, delivery_problem, open_line_hotfix
from hermes.services.maintenance_pr import LinePr, line_pr_findings
from hermes.services.versioning import target_versions
from tests.integration.maintenance_repo import (
    BRANCH,
    D2,
    D3,
    HERMES_YML,
    IMAGE,
    TITLE,
    Repo,
    build,
)
from tests.integration.test_cli import git

LOGIN = "apps/backend/api/Login.cs"


@pytest.fixture
def repo(tmp_path: Path) -> Repo:
    return build(tmp_path)


def _rules(repo: Repo, head: str) -> list[str]:
    return [p.rule for p in history_problems(repo.line(head), repo.prs)]


def _pr(repo: Repo, head: str, title: str = TITLE, body: str | None = None, **kw: Any) -> list[str]:
    """Regras do PR ``head`` para a linha, cuja ponta é o nascimento (nada mergeado)."""
    text = body if body is not None else f"(cherry picked from commit {repo.upstream})"
    pr = LinePr(9, title, text, kw.get("author", "dora"), head, "2026-11-20T10:00:00Z")
    line = repo.line(kw.get("base", repo.born))
    found = line_pr_findings(repo.prs, line, pr, kw.get("config", repo.config()), "main")
    return [f"{f.rule_id}:{f.severity.value}" for f in found]


def _branch(repo: Repo, files: dict[str, str], base: str | None = None) -> str:
    git(repo.root, "checkout", "-q", "-B", "fix/pr", base or repo.born)
    return repo.on("fix/pr", "fix(api): wip", files)


# --------------------------------------------------------------------- caminho feliz


def test_valid_line_bumps_only_the_patch_of_its_own_series(repo: Repo) -> None:
    git(repo.root, "tag", "api/v2.0.0", repo.main)  # a maior global não conta
    line = repo.line()
    assert history_problems(line, repo.prs) == []
    assert line_next(line) == Version(1, 2, 1)
    assert line_upstreams(line) == (repo.upstream,)
    assert line_next(repo.line(repo.born)) is None  # recém-nascida: nada a liberar


def test_valid_pr_passes(repo: Repo) -> None:
    assert _pr(repo, _branch(repo, {LOGIN: "login v2\n"})) == []


def test_adapted_cherry_pick_is_only_a_warning(repo: Repo) -> None:
    assert _pr(repo, _branch(repo, {LOGIN: "login v2 adaptado\n"})) == ["LIN010:warn"]


def test_internal_library_of_the_target_is_allowed(repo: Repo) -> None:
    core = "shared/libraries/core/Core.cs"
    sha = repo.on("main", "fix(core): nulo", {core: "core\n"})
    body = f"(cherry picked from commit {sha})"
    assert _pr(repo, _branch(repo, {core: "core\n"}), body=body) == []


# --------------------------------------------------------------------- só patch


@pytest.mark.parametrize(
    "title",
    ["feat(api): novo [INC-1]", "fix(api)!: quebra [INC-1]", "chore(api): x [INC-1]"],
)
def test_non_patch_title_is_refused(repo: Repo, title: str) -> None:
    found = _pr(repo, _branch(repo, {LOGIN: "login v2\n"}), title=title)
    assert "LIN003:block" in found and "HOT004:block" in found


@pytest.mark.parametrize(
    "extra",
    ["BREAKING CHANGE: muda", "* feat(api): carona", "Versao: api=minor", "Versao: api=nenhuma"],
)
def test_non_patch_body_is_refused(repo: Repo, extra: str) -> None:
    body = f"(cherry picked from commit {repo.upstream})\n\n{extra}"
    assert "LIN003:block" in _pr(repo, _branch(repo, {LOGIN: "login v2\n"}), body=body)


def test_feature_upstream_cannot_be_smuggled_as_fix(repo: Repo) -> None:
    sha = repo.on("main", "feat(api): tela\n\nVersao: api=patch", {LOGIN: "login v3\n"})
    body = f"(cherry picked from commit {sha})"
    assert _pr(repo, _branch(repo, {LOGIN: "login v3\n"}), body=body) == ["LIN003:block"]


# --------------------------------------------------------------------- upstream first


def test_without_upstream_is_refused(repo: Repo) -> None:
    assert _pr(repo, _branch(repo, {LOGIN: "login v2\n"}), body="") == ["LIN004:block"]


def test_upstream_outside_main_is_refused(repo: Repo) -> None:
    own = _branch(repo, {LOGIN: "login v2\n"})
    for sha in (own, "f" * 40):
        assert "LIN004:block" in _pr(repo, own, body=f"(cherry picked from commit {sha})")


def test_upstream_already_in_the_line_is_refused(repo: Repo) -> None:
    body = f"(cherry picked from commit {repo.born})"
    assert "LIN004:block" in _pr(repo, _branch(repo, {LOGIN: "login v2\n"}), body=body)


def test_files_beyond_the_upstream_or_the_target_are_refused(repo: Repo) -> None:
    extra = _branch(repo, {LOGIN: "login v2\n", "apps/backend/api/Novo": "x\n"})
    assert _pr(repo, extra) == ["LIN005:block"]
    other = _branch(repo, {LOGIN: "login v2\n", "apps/backend/web/Web.cs": "x\n"})
    assert "LIN005:block" in _pr(repo, other)
    infra = _branch(repo, {LOGIN: "login v2\n", overlay_path("api", "prod"): "images: []\n"})
    assert "LIN005:block" in _pr(repo, infra)
    record = _branch(repo, {LOGIN: "login v2\n", record_path(1): "hotfix: 1\n"})
    assert "LIN005:block" in _pr(repo, record)


# --------------------------------------------------------------------- quem declara, governança


def test_declaration_rules_come_from_main(repo: Repo) -> None:
    head = _branch(repo, {LOGIN: "login v2\n"})
    assert _pr(repo, head, author="eva") == ["HOT002:block"]
    assert _pr(repo, head, title="fix(api): corrige login") == ["HOT003:block"]


def test_looser_hermes_yml_in_the_line_is_refused(repo: Repo) -> None:
    loose = HERMES_YML.replace("silver, modo: block", "wood, modo: observe")
    head = _branch(repo, {LOGIN: "login v2\n", "hermes.yml": loose})
    assert _pr(repo, head) == ["LIN006:block", "LIN006:block"]  # difere e nunca esteve na main


def test_old_governance_must_be_synced_in_the_same_pr(repo: Repo) -> None:
    """A main endureceu depois do nascimento: a linha só recebe PR com a governança atual."""
    strict = HERMES_YML.replace("silver", "gold")
    repo.on("main", "chore: endurece", {"hermes.yml": strict, "CODEOWNERS": "* @acme/lideres\n"})
    assert _pr(repo, _branch(repo, {LOGIN: "login v2\n"})) == ["LIN006:block"]
    synced = {LOGIN: "login v2\n", "hermes.yml": strict, "CODEOWNERS": "* @acme/lideres\n"}
    assert _pr(repo, _branch(repo, synced)) == []


def test_other_engine_version_is_refused(repo: Repo) -> None:
    config = repo.config()
    engine = config.engine.model_copy(update={"ref": "hermes/v99.0.0"})
    head = _branch(repo, {LOGIN: "login v2\n"})
    found = _pr(repo, head, config=config.model_copy(update={"engine": engine}))
    assert found == ["LIN006:block"]


def test_unprotected_line_is_refused(repo: Repo) -> None:
    head = _branch(repo, {LOGIN: "login v2\n"})
    repo.gh.rules[BRANCH] = []  # type: ignore[attr-defined]
    assert _pr(repo, head) == ["LIN007:block"]
    assert protection_problems(repo.prs, BRANCH, "main")[0].rule == "LIN007"


# --------------------------------------------------------------------- histórico e base


def test_wrong_names_are_refused(repo: Repo) -> None:
    for branch in (
        "release/1.2.0",
        "release/api",
        "release/api/1.2/x",
        "release/x/1.2",
        "release/1.2",
    ):
        line, problems = open_line(repo.git, branch, repo.main, repo.fixed, True)
        assert line is None and [p.rule for p in problems] == ["LIN001"], branch
    line, problems = open_line(repo.git, BRANCH, repo.main, repo.fixed, False)
    assert line is None and "hotfix" in problems[0].message


def test_line_born_outside_the_tag_is_refused(repo: Repo) -> None:
    git(repo.root, "checkout", "-q", "-B", BRANCH, repo.upstream)
    assert _rules(repo, repo.upstream) == ["LIN002"]
    git(repo.root, "tag", "api/v1.3.0", repo.upstream)  # tag de outra série também não serve
    assert _rules(repo, repo.upstream) == ["LIN002"]


def test_commit_without_pr_or_with_pr_to_another_base_is_refused(repo: Repo) -> None:
    repo.gh.by_commit.clear()  # type: ignore[attr-defined]
    assert _rules(repo, repo.fixed) == ["LIN002"]
    repo.gh.add_pr(7, repo.fixed, base={"ref": "main"})
    assert _rules(repo, repo.fixed) == ["LIN002"]


def test_direct_commit_without_upstream_is_refused_at_push(repo: Repo) -> None:
    sha = repo.pick("fix(api): direto", {LOGIN: "login v9\n"}, 8)
    assert _rules(repo, sha) == ["LIN004"]


def test_merge_commit_is_refused(repo: Repo) -> None:
    git(repo.root, "checkout", "-q", BRANCH)
    git(repo.root, "merge", "-q", "--no-ff", "-m", "merge", "main")
    assert "LIN002" in _rules(repo, git(repo.root, "rev-parse", "HEAD"))


def test_series_that_moved_on_main_is_refused(repo: Repo) -> None:
    git(repo.root, "tag", "api/v1.2.1", repo.upstream)  # liberada pela main
    assert _rules(repo, repo.fixed) == ["LIN002"]


# --------------------------------------------------------------------- versão da main


def _main_version(repo: Repo, lines: bool, head: str) -> str:
    targets = repo.line().targets
    api = [t for t in targets if t.id == "api"]
    return target_versions(repo.git, head, api, ["api", "web", "core"], None, lines)[0].version


def test_main_ignores_line_tags_and_never_collides(tmp_path: Path) -> None:
    repo = build(tmp_path)
    assert _main_version(repo, True, repo.main) == "1.3.0"  # feat
    git(repo.root, "tag", "api/v1.3.0", repo.main)
    git(repo.root, "tag", "api/v1.2.1", repo.fixed)
    head = repo.on("main", "fix(api): outro", {LOGIN: "login v3\n"})
    assert _main_version(repo, True, head) == "1.3.1"
    git(repo.root, "branch", "release/api/1.3", "api/v1.3.0")  # a série 1.3 vira da linha
    repo.sync()
    assert _main_version(repo, True, head) == "1.4.0"
    assert _main_version(repo, False, head) == "1.3.1"  # desligada: como sempre


def test_line_tag_is_not_the_base_of_main_even_without_the_branch(repo: Repo) -> None:
    git(repo.root, "tag", "api/v1.2.1", repo.fixed)
    git(repo.root, "checkout", "-q", "-B", "so-fix", repo.born)
    head = repo.on("so-fix", "fix(api): a mesma", {LOGIN: "login v2\n"})
    git(repo.root, "update-ref", "-d", f"refs/remotes/origin/{BRANCH}")
    assert _main_version(repo, True, head) == "1.3.0"  # 1.2.1 já é da linha


# --------------------------------------------------------------------- entrega


def _report(digest: str = D2) -> Any:
    artifact = Artifact(target="api", image=IMAGE, digest=digest, version="1.2.1", signed=True)
    plan = SimpleNamespace(targets=[SimpleNamespace(id="api", selected=True, resumed=False)])
    return SimpleNamespace(
        artifacts=(artifact,), plan=plan, run=SimpleNamespace(sha="", url="https://ci/7")
    )


def _deliver(repo: Repo, digest: str = D2) -> list[str]:
    report = _report(digest)
    report.run.sha = repo.fixed
    ctx = ReleaseContext(repo.fixed, "main")
    main = repo.git.resolve("main")
    data = HotfixInput(repo.config(), report, ctx, from_sha=main)
    return open_line_hotfix(repo.prs, repo.line(main=main), data, "main")


def _record(repo: Repo) -> HotfixRecord:
    from hermes.adapters.yaml_loader import load_yaml  # noqa: PLC0415

    return HotfixRecord.from_doc(load_yaml(repo.gh.written[record_path(1)], "r"))  # type: ignore[attr-defined]


def _gate(repo: Repo, record: HotfixRecord) -> list[str]:
    main = repo.git.resolve("main")

    def line_at(branch: str, sha: str) -> Any:
        line, problems = open_line(repo.git, branch, main, sha, True)
        return line, [p.message for p in problems]

    gate = LineGate(repo.prs, line_at, lambda b: f"refs/remotes/origin/{b}", repo.config(), "main")
    return gate(record, repo.gh.written.get)  # type: ignore[attr-defined]


def test_line_is_delivered_by_an_urgent_pr_to_main(repo: Repo) -> None:
    lines = _deliver(repo)
    assert lines[0] == f"hotfix 1 da linha {BRANCH} (PR #7)"
    created = repo.gh.created[0]  # type: ignore[attr-defined]
    assert created["base"] == "main"
    assert created["title"] == f"hermes: hotfix 1 para prod ({repo.fixed[:7]})"
    assert BRANCH in created["body"]
    assert repo.gh.written["parents"] == [repo.git.resolve("main")]  # type: ignore[attr-defined]
    record = _record(repo)
    assert (record.line, record.upstream, record.pr) == (BRANCH, (repo.upstream,), 7)
    assert record.targets["api"].version == "1.2.1"
    origin_text = repo.gh.written[origin_path("api", "prod")]  # type: ignore[attr-defined]
    assert f"commit: {repo.fixed}" in origin_text
    assert _gate(repo, record) == []


@pytest.mark.parametrize(
    ("version", "expected"),
    [
        ("2.0.0", "rebaixaria a produção"),
        ("1.3.0", "rebaixaria a produção"),
        ("1.1.9", "fora da série"),
        ("1.2.1", "já está em 1.2.1"),
    ],
)
def test_downgrade_is_refused_explicitly(repo: Repo, version: str, expected: str) -> None:
    repo.production(version, repo.born)
    problem = delivery_problem(repo.line(), repo.config(), Version(1, 2, 1))
    assert problem is not None and expected in problem.message
    lines = _deliver(repo)
    assert lines[0].startswith("⚠ LIN008") and expected in lines[0]
    assert repo.gh.created == []  # type: ignore[attr-defined]


def test_production_on_another_commit_or_unknown_version_is_refused(repo: Repo) -> None:
    repo.production("1.2.0", repo.upstream)
    assert "não é o de nascimento" in _deliver(repo)[0]
    (repo.root / origin_path("api", "prod")).unlink()
    repo.on("main", "chore: sem origem", {})
    assert "desconhecida" in _deliver(repo)[0]


def test_delivery_rechecks_protection_and_history(repo: Repo) -> None:
    repo.gh.rules[BRANCH] = []  # type: ignore[attr-defined]
    repo.gh.by_commit.clear()  # type: ignore[attr-defined]
    assert [line.split(":")[0] for line in _deliver(repo)] == ["⚠ LIN007", "⚠ LIN002"]
    assert repo.gh.created == []  # type: ignore[attr-defined]


def test_gate_refuses_a_forged_record(repo: Repo) -> None:
    _deliver(repo)
    record = _record(repo)
    assert any("upstream" in p for p in _gate(repo, replace(record, upstream=())))
    assert any("não veio do PR" in p for p in _gate(repo, replace(record, pr=8)))
    assert any("não tem correção" in p for p in _gate(repo, replace(record, commit=repo.born)))
    other = replace(record.targets["api"], version="1.2.9")
    assert any(
        "1.2.1, não 1.2.9" in p for p in _gate(repo, replace(record, targets={"api": other}))
    )
    swapped = replace(record.targets["api"], digest=D3)
    assert any("não bate" in p for p in _gate(repo, replace(record, targets={"api": swapped})))
    two = {**record.targets, "web": record.targets["api"]}
    assert any("só o target api" in p for p in _gate(repo, replace(record, targets=two)))
    git(repo.root, "update-ref", f"refs/remotes/origin/{BRANCH}", repo.born)
    assert any("não está em" in p for p in _gate(repo, record))
