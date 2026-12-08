"""``hermes ci`` num PR com as garantias trunk-based (ADR 0035): git e status reais da main."""

import json
import os
import subprocess
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pytest

from hermes.adapters.git import GitRepo
from hermes.contracts.report import HermesReport
from hermes.domain.findings import ExitCode, Severity
from hermes.entrypoints import event_context, live_pr, platform_commands, tokens
from hermes.entrypoints.cli import main
from tests.integration.test_cli import commit, git, write
from tests.integration.test_live_pr import HERMES_YML, SLUG

_DAY = 86_400


class Api:
    """O PR na API e os ``Hermes CI`` dos commits da main."""

    def __init__(self) -> None:
        self.pr: dict[str, Any] = {}
        self.states: dict[str, str] = {}

    def get(self, path: str) -> Any:
        if path.endswith("/pulls/5"):
            return self.pr
        if "/commits/" in path and path.endswith("/status?per_page=100"):
            sha = path.split("/commits/")[1].split("/", maxsplit=1)[0]
            state = self.states.get(sha)
            return {"statuses": [{"context": "Hermes CI", "state": state}] if state else []}
        return None

    def get_all(self, path: str) -> list[Any]:
        return []

    def call(self, method: str, path: str, body: Any = None) -> Any:
        return {}

    def read_file(self, repo: str, path: str) -> None:
        return None


@pytest.fixture
def api(monkeypatch: pytest.MonkeyPatch) -> Api:
    found = Api()
    for module in (event_context, live_pr, platform_commands, tokens):
        monkeypatch.setattr(module, "client_from_env", lambda *_: found)
    return found


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    git(root, "init", "-q", "-b", "main")
    for key, value in (("user.email", "d@example.com"), ("user.name", "d")):
        git(root, "config", key, value)
    write(root, "hermes.yml", HERMES_YML)
    commit(root, "chore: base")
    for key, text in {
        "GITHUB_REPOSITORY": SLUG,
        "GITHUB_TOKEN": "t",
        "GITHUB_ACTIONS": "true",
        "HERMES_SEM_ORG": "true",
    }.items():
        monkeypatch.setenv(key, text)
    return root


def _on_main(root: Path, rel: str, text: str, message: str) -> str:
    git(root, "checkout", "-q", "main")
    write(root, rel, text)
    return commit(root, message)


def _branch(root: Path, branch: str, files: dict[str, str], days_ago: int = 0) -> None:
    git(root, "checkout", "-q", "-b", branch, "main")
    for rel, text in files.items():
        write(root, rel, text)
    git(root, "add", "-A")
    when = f"@{int(GitRepo(root).commit_time('HEAD')) - days_ago * _DAY} +0000"
    env = {**os.environ, "GIT_AUTHOR_DATE": when}
    subprocess.run(["git", "-C", str(root), "commit", "-q", "-m", "wip"], check=True, env=env)


def _ci(
    api: Api, root: Path, monkeypatch: pytest.MonkeyPatch, title: str, branch: str
) -> HermesReport:
    repo = GitRepo(root)
    head, base = repo.resolve(branch), repo.resolve("main")
    git(root, "checkout", "-q", branch)
    full = {"full_name": SLUG}
    pr = {
        "number": 5,
        "title": title,
        "user": {"login": "lia"},
        "head": {"sha": head, "ref": branch, "repo": full},
        "base": {"sha": base, "ref": "main", "repo": full},
    }
    api.pr = pr
    event = root.parent / "event.json"
    event.write_text(json.dumps({"pull_request": pr, "repository": {"default_branch": "main"}}))
    monkeypatch.setenv("GITHUB_EVENT_NAME", "pull_request")
    monkeypatch.setenv("GITHUB_EVENT_PATH", str(event))
    monkeypatch.setenv("GITHUB_SHA", head)
    path = root.parent / "r.json"
    main(["ci", "--repo", str(root), "--report", str(path)])
    return HermesReport.model_validate_json(path.read_text())


def _trunk(report: HermesReport) -> dict[str, Severity]:
    return {f.rule_id: f.severity for f in report.findings if f.rule_id.startswith("TBD")}


def _big() -> dict[str, str]:
    return {"api/Grande.cs": "linha\n" * 450, "web/package-lock.json": "{}\n" * 5000}


def test_long_branch_and_big_pr_warn_without_failing(
    api: Api, repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _branch(repo, "feat/grande", _big(), days_ago=5)
    report = _ci(api, repo, monkeypatch, "feat: grande", "feat/grande")
    assert _trunk(report) == {"TBD001": Severity.WARN, "TBD002": Severity.WARN}
    assert report.exit_code is ExitCode.PASS
    text = " ".join(f.message for f in report.findings)
    assert "PR com 450 linhas" in text  # o lockfile não conta
    assert "branch com 5 dias" in text


def test_block_mode_from_the_base_fails_the_pr(
    api: Api, repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _on_main(repo, "hermes.yml", HERMES_YML + "trunk: {modo: block}\n", "chore: trunk block")
    _branch(repo, "feat/grande", _big())
    report = _ci(api, repo, monkeypatch, "feat: grande", "feat/grande")
    assert _trunk(report) == {"TBD002": Severity.BLOCK}
    assert report.exit_code is ExitCode.BLOCKED_BY_POLICY


def test_the_pr_cannot_raise_its_own_limit(
    api: Api, repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    files = {**_big(), "hermes.yml": HERMES_YML + "trunk: {pr_linhas_max: 5000}\n"}
    _branch(repo, "feat/grande", files)
    report = _ci(api, repo, monkeypatch, "feat: grande", "feat/grande")
    assert "TBD002" in _trunk(report)
    gov = next(f for f in report.findings if f.rule_id == "GOV010")
    assert "aumenta o tamanho máximo do PR para 5000 linhas" in gov.message


def test_waiver_on_the_base_turns_big_pr_into_info(
    api: Api, repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    today = date.today()
    waivers = (
        "version: 1\nwaivers:\n  - regra: pr-grande\n    dono: ana\n"
        "    justificativa: migração planejada do catálogo inteiro\n"
        f"    criado: {today}\n    expira: {today + timedelta(days=30)}\n"
    )
    _on_main(repo, ".hermes/waivers.yml", waivers, "chore: waiver")
    _branch(repo, "feat/grande", _big())
    report = _ci(api, repo, monkeypatch, "feat: grande", "feat/grande")
    assert _trunk(report) == {"TBD002": Severity.INFO}


@pytest.mark.parametrize(("title", "warned"), [("feat: outra", True), ("fix: conserta", False)])
def test_red_main_lets_only_fixes_in(
    api: Api, repo: Path, monkeypatch: pytest.MonkeyPatch, title: str, warned: bool
) -> None:
    green = GitRepo(repo).resolve("main")
    culprit = _on_main(repo, "docs/a.md", "x\n", "feat: quebra (#7)")
    tip = _on_main(repo, "docs/b.md", "y\n", "docs: mais (#8)")
    api.states = {green: "success", culprit: "failure", tip: "pending"}
    _branch(repo, "feat/x", {"docs/c.md": "z\n"})
    report = _ci(api, repo, monkeypatch, title, "feat/x")
    found = [f for f in report.findings if f.rule_id == "TBD003"]
    assert bool(found) is warned
    if warned:
        assert f"desde {culprit[:7]}: feat: quebra (#7)" in found[0].message


def test_robot_branch_is_exempt(api: Api, repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _branch(repo, "hermes/promover-dev-abc", _big(), days_ago=9)
    report = _ci(
        api, repo, monkeypatch, "hermes: promover dev (abc1234)", "hermes/promover-dev-abc"
    )
    assert _trunk(report) == {}


def test_stacked_pr_is_evaluated_only_when_it_reaches_main(
    api: Api, repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from hermes.domain.ci_event import EventFacts  # noqa: PLC0415
    from hermes.entrypoints.cli import _parser  # noqa: PLC0415
    from hermes.entrypoints.trunk_context import trunk_pr_findings  # noqa: PLC0415

    _branch(repo, "feat/grande", _big(), days_ago=9)
    head, base = GitRepo(repo).resolve("feat/grande"), GitRepo(repo).resolve("main")
    args = _parser().parse_args(["ci", "--repo", str(repo)])
    stacked = EventFacts(
        "pull_request",
        head,
        base,
        5,
        pr_title="feat: x",
        pr_branch="feat/grande",
        target_branch="feat/base",
    )
    assert trunk_pr_findings(args, stacked, (None, ""), HERMES_YML, lambda *_: None) == []
