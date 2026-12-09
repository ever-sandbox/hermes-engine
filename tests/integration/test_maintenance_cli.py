"""Linha de manutenção pela CLI (``ci``, ``status``, ``promote``) e a prova de que, desligada,
nada muda (ADR 0026)."""

import argparse
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from hermes.adapters.worktree import Worktree
from hermes.adapters.yaml_loader import dump_yaml
from hermes.contracts.report import Artifact, HermesReport
from hermes.domain.hotfix import HotfixRecord, HotfixTarget, record_path
from hermes.domain.promotion import Origin, origin_path, overlay_path
from hermes.entrypoints import delivery_commands, event_context, live_pr, platform_commands, tokens
from hermes.entrypoints.cli import main
from hermes.entrypoints.maintenance_context import line_checks_enabled, line_event
from hermes.services.line_signers import line_digests
from hermes.services.report_trust import report_sha256
from tests.integration.maintenance_repo import (
    BRANCH,
    D1,
    D2,
    D3,
    HERMES_YML,
    IMAGE,
    TITLE,
    Repo,
    build,
)
from tests.integration.test_cli import git

SKIPPED = {"result": "skipped"}
NEEDS = json.dumps({"plan": {"result": "success"}, "assinar": SKIPPED, "entrega": SKIPPED})
LOGIN = "apps/backend/api/Login.cs"
OFF = HERMES_YML.replace("  linhas_de_manutencao: true\n", "")


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Repo:
    found = build(tmp_path / "repo")
    for module in (platform_commands, event_context, live_pr, tokens):
        monkeypatch.setattr(module, "client_from_env", lambda *_: found.gh)
    monkeypatch.setattr(delivery_commands, "GitHubClient", lambda _token: found.gh)
    for name in ("GITHUB_STEP_SUMMARY", "GITHUB_RUN_NUMBER"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("GITHUB_REPOSITORY", "acme/loja")
    monkeypatch.setenv("GITHUB_TOKEN", "x")
    monkeypatch.setenv("HERMES_TOKEN", "ghs_app")
    monkeypatch.setenv("GITHUB_RUN_ID", "7")
    return found


@pytest.fixture(autouse=True)
def _root(tmp_path: Path) -> None:
    (tmp_path / "repo").mkdir()


def _event(repo: Repo, monkeypatch: pytest.MonkeyPatch, name: str, payload: dict[str, Any]) -> None:
    path = repo.root.parent / "event.json"
    path.write_text(json.dumps({"repository": {"default_branch": "main"}, **payload}))
    monkeypatch.setenv("GITHUB_EVENT_NAME", name)
    monkeypatch.setenv("GITHUB_EVENT_PATH", str(path))
    sha = payload.get("after") or payload["pull_request"]["head"]["sha"]
    monkeypatch.setenv("GITHUB_SHA", sha)


def _push(repo: Repo, monkeypatch: pytest.MonkeyPatch) -> None:
    git(repo.root, "checkout", "-q", BRANCH)
    payload = {"ref": f"refs/heads/{BRANCH}", "before": repo.born, "after": repo.fixed}
    _event(repo, monkeypatch, "push", payload)


def _pull(
    repo: Repo, monkeypatch: pytest.MonkeyPatch, sha: str, base_sha: str, **over: Any
) -> None:
    pr = {
        "number": 9,
        "title": TITLE,
        "body": f"(cherry picked from commit {repo.upstream})",
        "user": {"login": "dora"},
        "head": {"sha": sha, "ref": "fix/login-1.2"},
        "base": {"sha": base_sha, "ref": BRANCH},
        **over,
    }
    repo.gh.pulls[9] = {**pr, "merged": False}  # type: ignore[attr-defined]
    _event(repo, monkeypatch, "pull_request", {"pull_request": pr})


def _ci(repo: Repo) -> tuple[int, HermesReport]:
    path = repo.root.parent / "hermes-report.json"
    code = main(["ci", "--repo", str(repo.root), "--report", str(path)])
    return code, HermesReport.model_validate_json(path.read_text())


def _ids(report: HermesReport, prefix: str = "") -> list[str]:
    return [f.rule_id for f in report.findings if f.rule_id.startswith(prefix)]


def _line_pr_head(repo: Repo, files: dict[str, str]) -> str:
    git(repo.root, "checkout", "-q", "-B", "fix/login-1.2", repo.born)
    git(repo.root, "branch", "-f", BRANCH, repo.born)
    return repo.on("fix/login-1.2", "wip", files)


# --------------------------------------------------------------------- ligada


def test_pr_to_the_line_is_governed_by_main(repo: Repo, monkeypatch: pytest.MonkeyPatch) -> None:
    """Política efetiva e versão prevista vêm da main e da série da linha."""
    head = _line_pr_head(repo, {LOGIN: "login v2\n"})
    _pull(repo, monkeypatch, head, repo.born)
    code, report = _ci(repo)
    assert (code, _ids(report, "LIN")) == (0, [])
    assert report.security is not None and report.security.level.value == "silver"
    assert [(v.target, v.version) for v in report.versions] == [("api", "1.2.1")]


def test_loosened_line_does_not_change_the_effective_policy(
    repo: Repo, monkeypatch: pytest.MonkeyPatch
) -> None:
    loose = HERMES_YML.replace("silver, modo: block", "wood, modo: observe")
    base = _line_pr_head(repo, {"hermes.yml": loose})
    git(repo.root, "branch", "-f", BRANCH, base)
    head = repo.on("fix/login-1.2", "wip", {LOGIN: "login v2\n"})
    _pull(repo, monkeypatch, head, base)
    code, report = _ci(repo)
    assert code == 3
    assert "LIN006" in _ids(report)
    assert report.security is not None and report.security.level.value == "silver"


def test_status_publishes_the_line_context_only_on_lines(
    repo: Repo, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("NEEDS_JSON", NEEDS)
    _pull(repo, monkeypatch, repo.fixed, repo.born)
    assert main(["status"]) == 0
    assert repo.gh.statuses == [  # type: ignore[attr-defined]
        ("Hermes CI", "success"),
        ("Hermes Linha", "success"),
    ]


def test_push_publishes_only_after_the_line_is_verified(
    repo: Repo, monkeypatch: pytest.MonkeyPatch
) -> None:
    _push(repo, monkeypatch)
    code, report = _ci(repo)
    assert (code, _ids(report, "LIN")) == (0, [])
    args = argparse.Namespace(repo=repo.root)
    facts = event_context.event_facts(args)
    assert not facts.trusted  # a confiança do push continua só da main
    event = line_event(args, facts, (None, "org"))
    assert event is not None
    findings = event.findings(repo.prs)
    assert event.may_publish(findings)
    repo.gh.rules[BRANCH] = []  # type: ignore[attr-defined]
    assert not event.may_publish(event.findings(repo.prs))
    code, report = _ci(repo)
    assert (code, _ids(report, "LIN")) == (3, ["LIN007"])


def test_promote_opens_the_urgent_pr_to_main(repo: Repo, monkeypatch: pytest.MonkeyPatch) -> None:
    _push(repo, monkeypatch)
    _, report = _ci(repo)
    built = Artifact(target="api", image=IMAGE, digest=D2, version="1.2.1", signed=True)
    path = repo.root.parent / "hermes-report.json"
    path.write_text(
        report.model_copy(update={"artifacts": (built,)}).model_dump_json(by_alias=True)
    )
    monkeypatch.setenv("HERMES_RELATORIO_SHA256", report_sha256(path))
    assert main(["promote", "--repo", str(repo.root), "--report", str(path)]) == 0
    assert [c["base"] for c in repo.gh.created] == ["main"]  # type: ignore[attr-defined]
    assert record_path(1) in repo.gh.written  # type: ignore[attr-defined]
    after = HermesReport.model_validate_json(path.read_text())
    assert after.delivery[0] == f"hotfix 1 da linha {BRANCH} (PR #7)"


def _urgent(repo: Repo, record_line: str = BRANCH) -> str:
    """Branch do PR urgente como o Hermes a grava, sobre a main."""
    record = HotfixRecord.create(
        1,
        datetime(2026, 11, 20, 10, tzinfo=UTC),
        48,
        incident="INC-1",
        declarant="dora",
        pr=7,
        reason=TITLE,
        environment="prod",
        commit=repo.fixed,
        targets={"api": HotfixTarget(IMAGE, D2, "1.2.1")},
        line=record_line,
        upstream=(repo.upstream,),
    )
    origin = Origin("api", IMAGE, D2, repo.fixed, None, True, version="1.2.1")
    git(repo.root, "checkout", "-q", "-B", "hermes/hotfix-1-x", "main")
    return repo.on(
        "hermes/hotfix-1-x",
        "chore(hermes): hotfix 1 para prod",
        {
            record_path(1): dump_yaml(record.to_doc()),
            overlay_path("api", "prod"): dump_yaml({"images": [{"name": IMAGE, "digest": D2}]}),
            origin_path("api", "prod"): dump_yaml(origin.to_doc()),
        },
    )


def _urgent_pull(repo: Repo, monkeypatch: pytest.MonkeyPatch, head: str) -> None:
    _pull(
        repo,
        monkeypatch,
        head,
        git(repo.root, "rev-parse", "main"),
        title="hermes: hotfix 1 para prod (abc1234)",
        body="",
        user={"login": "hermes-pat"},
        head={"sha": head, "ref": "hermes/hotfix-1-x"},
        base={"sha": git(repo.root, "rev-parse", "main"), "ref": "main"},
    )


@pytest.mark.lento
def test_urgent_pr_of_the_line_needs_hotfix_approval(
    repo: Repo, monkeypatch: pytest.MonkeyPatch
) -> None:
    head = _urgent(repo)
    _urgent_pull(repo, monkeypatch, head)
    repo.gh.pulls[9] = {  # type: ignore[attr-defined]
        "user": {"login": "hermes-pat"},
        "title": "hermes: hotfix 1 para prod (abc1234)",
        "head": {"sha": head, "ref": "hermes/hotfix-1-x", "repo": {"full_name": "acme/loja"}},
        "base": {"ref": "main", "repo": {"full_name": "acme/loja"}},
    }
    approved = {"state": "APPROVED", "commit_id": head}
    assert _ids(_ci(repo)[1], "HOT") == ["HOT006"]
    repo.gh.reviews[9] = [{"user": {"login": "dora"}, **approved}]  # type: ignore[attr-defined]
    assert _ids(_ci(repo)[1], "HOT") == ["HOT006"]  # declarante não conta
    repo.gh.reviews[9] = [{"user": {"login": "lia"}, **approved}]  # type: ignore[attr-defined]
    found = _ids(_ci(repo)[1])
    assert not [r for r in found if r[:3] in {"HOT", "LIN", "REL", "PRD"}]


def test_urgent_pr_downgrading_production_is_refused(
    repo: Repo, monkeypatch: pytest.MonkeyPatch
) -> None:
    head = _urgent(repo)
    repo.production("2.0.0", repo.main)
    git(repo.root, "checkout", "-q", "hermes/hotfix-1-x")
    _urgent_pull(repo, monkeypatch, head)
    _, report = _ci(repo)
    messages = [f.message for f in report.findings if f.rule_id == "HOT008"]
    assert any("rebaixaria a produção" in m for m in messages)
    assert "REL002" in _ids(report)


def test_common_record_cannot_come_from_a_line(repo: Repo, monkeypatch: pytest.MonkeyPatch) -> None:
    repo.gh.pulls[7]["head"] = {"ref": "hotfix/x"}  # type: ignore[attr-defined]
    _urgent_pull(repo, monkeypatch, _urgent(repo, record_line=""))
    messages = [f.message for f in _ci(repo)[1].findings if f.rule_id == "HOT008"]
    assert any("entrou na linha" in m for m in messages)


def _promotion(
    repo: Repo, commit: str, version: str, digest: str = D3, candidate: int | None = 1
) -> str:
    git(repo.root, "checkout", "-q", "-B", "hermes/promover-prod-x", "main")
    origin = Origin("api", IMAGE, digest, commit, None, True, candidate, version)
    return repo.on(
        "hermes/promover-prod-x",
        "hermes: promover prod",
        {
            overlay_path("api", "prod"): dump_yaml({"images": [{"name": IMAGE, "digest": digest}]}),
            origin_path("api", "prod"): dump_yaml(origin.to_doc()),
        },
    )


def _promotion_pull(repo: Repo, monkeypatch: pytest.MonkeyPatch, head: str, **over: Any) -> None:
    base = {"sha": git(repo.root, "rev-parse", "main"), "ref": "main"}
    ref = over.pop("ref", "hermes/promover-prod-x")
    title = over.pop("title", "hermes: promover prod (abc1234)")
    _pull(
        repo, monkeypatch, head, base["sha"], title=title, head={"sha": head, "ref": ref}, base=base
    )


@pytest.mark.lento
def test_candidate_without_the_line_fix_is_refused(
    repo: Repo, monkeypatch: pytest.MonkeyPatch
) -> None:
    head = _urgent(repo)
    git(repo.root, "checkout", "-q", "main")
    git(repo.root, "merge", "-q", "--ff-only", head)
    repo.sync()
    old = git(repo.root, "rev-parse", f"{repo.upstream}~1")
    _promotion_pull(repo, monkeypatch, _promotion(repo, old, "1.3.0"))
    assert "LIN008" in _ids(_ci(repo)[1])
    _promotion_pull(repo, monkeypatch, _promotion(repo, repo.upstream, "1.3.0"))
    assert "LIN008" not in _ids(_ci(repo)[1])
    named = {"ref": "hermes/rollback-prod-x", "title": "hermes: rollback prod (abc1234)"}
    # Só o nome de rollback não basta: este digest nunca esteve em prod.
    _promotion_pull(repo, monkeypatch, _promotion(repo, old, "1.2.0"), **named)
    assert "LIN008" in _ids(_ci(repo)[1])
    # Rollback de verdade (digest e origem que prod já teve): escolha explícita, com PRD001.
    back = _promotion(repo, repo.born, "1.2.0", D1, candidate=None)
    _promotion_pull(repo, monkeypatch, back, **named)
    found = _ids(_ci(repo)[1])
    assert "LIN008" not in found and "PRD001" in found


def test_version_of_a_series_owned_by_the_line_is_refused(
    repo: Repo, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Build da main anterior ao nascimento da linha, ainda com 1.2.x."""
    _promotion_pull(repo, monkeypatch, _promotion(repo, repo.upstream, "1.2.1"))
    _, report = _ci(repo)
    messages = [f.message for f in report.findings if f.rule_id == "LIN008"]
    assert len(messages) == 1 and "é da série da linha" in messages[0]


def test_invalid_branch_name_is_refused_when_on(
    repo: Repo, monkeypatch: pytest.MonkeyPatch
) -> None:
    head = _line_pr_head(repo, {LOGIN: "login v2\n"})
    _pull(repo, monkeypatch, head, repo.born, base={"sha": repo.born, "ref": "release/qualquer"})
    code, report = _ci(repo)
    assert (code, _ids(report, "LIN")) == (3, ["LIN001"])


# --------------------------------------------------------------------- desligada


def test_off_the_line_cannot_turn_itself_on(repo: Repo, monkeypatch: pytest.MonkeyPatch) -> None:
    repo.on("main", "chore: desliga", {"hermes.yml": OFF})
    object.__setattr__(repo.gh, "main_yml", OFF)
    _push(repo, monkeypatch)
    facts = event_context.event_facts(argparse.Namespace(repo=repo.root))
    args = argparse.Namespace(repo=repo.root)
    assert line_event(args, facts, (None, "org")) is None
    code, report = _ci(repo)
    assert (code, _ids(report, "LIN")) == (0, [])
    path = repo.root.parent / "hermes-report.json"
    assert main(["promote", "--repo", str(repo.root), "--report", str(path)]) == 0
    assert repo.gh.created == []  # type: ignore[attr-defined]
    assert HermesReport.model_validate_json(path.read_text()).delivery == ()


def test_off_pr_to_release_is_evaluated_as_before(
    repo: Repo, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo.on("main", "chore: desliga", {"hermes.yml": OFF})
    object.__setattr__(repo.gh, "main_yml", OFF)
    monkeypatch.setenv("NEEDS_JSON", NEEDS)
    head = _line_pr_head(repo, {LOGIN: "login v2\n", "apps/backend/web/Web.cs": "x\n"})
    _pull(repo, monkeypatch, head, repo.born, title="feat(api): qualquer", body="")
    code, report = _ci(repo)
    assert (code, _ids(report, "LIN"), _ids(report, "HOT")) == (0, [], [])
    assert {v.target for v in report.versions} == {"api", "web"}
    assert main(["status"]) == 0
    # Base que não é a branch padrão nem linha ligada: avalia, mas não publica (ADR 0006).
    assert repo.gh.statuses == []  # type: ignore[attr-defined]


def test_off_line_record_is_refused_on_main(repo: Repo, monkeypatch: pytest.MonkeyPatch) -> None:
    repo.on("main", "chore: desliga", {"hermes.yml": OFF})
    _urgent_pull(repo, monkeypatch, _urgent(repo))
    _, report = _ci(repo)
    messages = [f.message for f in report.findings if f.rule_id == "HOT008"]
    assert any("desligada na base" in m for m in messages)


def test_org_default_is_overridden_by_the_repo(repo: Repo) -> None:
    org = (
        "version: 1\nengine: {repo: acme/hermes-engine, ref: hermes/v0.3.0}\n"
        "registry: ghcr.io/acme\naprovadores_padrao: [ana]\n"
        "governanca: {linhas_de_manutencao: true}\n"
    )
    assert line_checks_enabled(OFF, (org, "org"))
    assert not line_checks_enabled(OFF, (None, "org"))
    no = HERMES_YML.replace("manutencao: true", "manutencao: false")
    assert not line_checks_enabled(no, (org, "org"))
    assert line_checks_enabled(HERMES_YML, (None, "org"))
    assert not line_checks_enabled("quebrado: [", (org, "org"))


def test_line_digest_comes_from_records_of_the_base_or_of_the_head(repo: Repo) -> None:
    """O registro do próprio PR só conta com as linhas ligadas; nome inválido é ignorado."""
    base = repo.main
    _urgent(repo)
    head = repo.git.resolve("HEAD")
    tree = Worktree(repo.root)
    assert line_digests(repo.git, head, None) == {D2: BRANCH}
    assert line_digests(repo.git, base, None) == {}
    assert line_digests(repo.git, base, tree) == {D2: BRANCH}
    git(repo.root, "checkout", "-q", "main")
    _urgent(repo, "main")
    assert line_digests(repo.git, repo.git.resolve("HEAD"), None) == {}


def test_promote_refuses_a_report_from_another_run(
    repo: Repo, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _push(repo, monkeypatch)
    _ci(repo)
    path = repo.root.parent / "hermes-report.json"
    for command in ("promote", "assinar"):
        args = [command, "--repo", str(repo.root), "--report", str(path)]
        monkeypatch.setenv("HERMES_RELATORIO_SHA256", "0" * 64)
        assert main(args) == 3
        monkeypatch.setenv("HERMES_RELATORIO_SHA256", report_sha256(path))
        monkeypatch.setenv("GITHUB_RUN_ID", "8")
        assert main(args) == 3
        monkeypatch.setenv("GITHUB_RUN_ID", "7")
    assert "outra origem (execução)" in capsys.readouterr().err
    assert repo.gh.created == []  # type: ignore[attr-defined]


def test_ci_publishes_the_outputs_and_pr_never_signs(
    repo: Repo,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    out = tmp_path / "out.txt"
    monkeypatch.setenv("GITHUB_OUTPUT", str(out))
    _push(repo, monkeypatch)
    _ci(repo)
    path = repo.root.parent / "hermes-report.json"
    assert out.read_text() == f"relatorio-sha256={report_sha256(path)}\nentregar=true\n"
    out.unlink()
    _pull(repo, monkeypatch, _line_pr_head(repo, {LOGIN: "login v2\n"}), repo.born)
    _ci(repo)
    assert "entregar=false" in out.read_text()
    monkeypatch.setenv("HERMES_RELATORIO_SHA256", report_sha256(path))
    assert main(["assinar", "--repo", str(repo.root), "--report", str(path)]) == 3
    assert "só push" in capsys.readouterr().err
