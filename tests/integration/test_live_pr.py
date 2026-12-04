"""Reexecutar um run antigo não decide nada com o título, a base ou a governança da época."""

import json
from pathlib import Path
from typing import Any

import pytest

from hermes.adapters.git import GitRepo
from hermes.adapters.github import GitHubError
from hermes.adapters.yaml_loader import ContractError
from hermes.contracts.report import HermesReport
from hermes.domain.ci_event import EventFacts
from hermes.entrypoints import event_context, live_pr, platform_commands, tokens
from hermes.entrypoints.cli import _parser, main
from hermes.entrypoints.live_pr import live_facts
from tests.integration.test_cli import commit, git, write

HERMES_YML = """version: 2
produto: loja
ciclo:
  ambientes:
    - {nome: dev, automatico: true}
    - {nome: prod, promove_de: dev, producao: true, aprovadores: [ana]}
seguranca: {nivel: wood}
engine: {ref: hermes/v0.33.0}
"""
SLUG = "acme/loja"


class Api:
    """O PR como ele está agora na API."""

    def __init__(self) -> None:
        self.pr: dict[str, Any] | None = {}
        self.comments: list[str] = []

    def get(self, path: str) -> Any:
        return self.pr if path.endswith("/pulls/5") else None

    def get_all(self, path: str) -> list[Any]:
        return []

    def call(self, method: str, path: str, body: Any = None) -> Any:
        self.comments.append(path)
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
    commit(root, "base")
    git(root, "checkout", "-q", "-b", "chore/x")
    write(root, "docs/a.md", "x")
    commit(root, "mudança")
    git(root, "checkout", "-q", "main")
    for key, text in {
        "GITHUB_REPOSITORY": SLUG,
        "GITHUB_TOKEN": "t",
        "GITHUB_ACTIONS": "true",
        "HERMES_SEM_ORG": "true",
    }.items():
        monkeypatch.setenv(key, text)
    return root


def _on_main(root: Path, path: str, text: str) -> str:
    git(root, "checkout", "-q", "main")
    write(root, path, text)
    return commit(root, f"muda {path}")


def _tip(root: Path) -> None:
    git(root, "update-ref", "refs/remotes/origin/main", "main")


def _merge(root: Path) -> None:
    """Checkout do Actions: o merge do PR com a ponta da base, e ``origin/main`` atual."""
    git(root, "checkout", "-q", "--detach", "main")
    git(root, "merge", "-q", "--no-ff", "-m", "merge do PR", "chore/x")
    _tip(root)


def _facts(root: Path) -> EventFacts:
    repo = GitRepo(root)
    return EventFacts(
        "pull_request",
        repo.resolve("chore/x"),
        repo.resolve("main"),
        5,
        pr_title="chore: velho",
        pr_branch="chore/x",
        pr_author="bob",
        target_branch="main",
    )


def _now(api: Api, root: Path, **over: Any) -> None:
    repo = {"full_name": SLUG}
    api.pr = {
        "number": 5,
        "title": "feat: novo",
        "body": "corpo novo",
        "user": {"login": "lia"},
        "head": {"sha": GitRepo(root).resolve("chore/x"), "ref": "chore/x", "repo": repo},
        "base": {"ref": "main", "sha": "velho", "repo": repo},
        **over,
    }


def _live(root: Path, facts: EventFacts) -> EventFacts:
    return live_facts(_parser().parse_args(["ci", "--repo", str(root)]), facts)


def test_title_author_and_body_come_from_the_api(api: Api, repo: Path) -> None:
    facts = _facts(repo)
    _merge(repo)
    _now(api, repo)
    found = _live(repo, facts)
    assert (found.pr_title, found.pr_author, found.pr_body) == ("feat: novo", "lia", "corpo novo")


def test_base_is_the_one_of_the_evaluated_merge(api: Api, repo: Path) -> None:
    """O payload de uma revisão pode trazer uma base antiga; o checkout é o merge de agora."""
    facts = _facts(repo)
    tip = _on_main(repo, "docs/b.md", "y")
    _merge(repo)
    _now(api, repo)
    assert _live(repo, facts).base_sha == tip


def test_without_the_merge_checkout_the_payload_base_stays(api: Api, repo: Path) -> None:
    _on_main(repo, "docs/b.md", "y")
    facts = _facts(repo)  # base mais nova que o ponto em que a branch nasceu
    git(repo, "checkout", "-q", "chore/x")
    _now(api, repo)
    assert _live(repo, facts).base_sha == facts.base_sha


@pytest.mark.parametrize(
    ("over", "text"),
    [
        ({"head": {"sha": "f" * 40, "ref": "chore/x"}}, "o PR está em fffffff"),
        ({"base": {"ref": "outra"}}, "agora vai para outra"),
    ],
)
def test_event_of_another_commit_or_base_is_refused(
    api: Api, repo: Path, over: dict[str, Any], text: str
) -> None:
    facts = _facts(repo)
    _merge(repo)
    _now(api, repo, **over)
    with pytest.raises(ContractError, match=text):
        _live(repo, facts)


@pytest.mark.parametrize("path", ["hermes.yml", ".hermes/waivers.yml"])
def test_rerun_with_older_governance_is_refused(
    api: Api, repo: Path, monkeypatch: pytest.MonkeyPatch, path: str
) -> None:
    """Ex.: o aprovador foi tirado do hermes.yml depois do evento."""
    facts = _facts(repo)
    _merge(repo)
    _now(api, repo)
    old = GitRepo(repo).resolve("HEAD")
    _on_main(repo, path, HERMES_YML.replace("ana", "lia"))
    _tip(repo)
    git(repo, "checkout", "-q", old)
    assert _live(repo, facts).pr_title == "feat: novo"  # primeira tentativa: checkout de agora
    monkeypatch.setenv("GITHUB_RUN_ATTEMPT", "2")
    with pytest.raises(ContractError, match="governança de main"):
        _live(repo, facts)


def test_rerun_with_the_same_governance_goes_on(
    api: Api, repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GITHUB_RUN_ATTEMPT", "3")
    facts = _facts(repo)
    _merge(repo)
    _now(api, repo)
    old = GitRepo(repo).resolve("HEAD")
    _on_main(repo, "apps/x.txt", "x")
    _tip(repo)
    git(repo, "checkout", "-q", old)
    assert _live(repo, facts).pr_title == "feat: novo"


def test_unreadable_pr_fails_closed(api: Api, repo: Path) -> None:
    facts = _facts(repo)
    _merge(repo)
    api.pr = None
    with pytest.raises(GitHubError, match="não encontrado"):
        _live(repo, facts)


def test_other_events_are_not_read_again(api: Api, repo: Path) -> None:
    api.pr = None
    for facts in (EventFacts("push", "a" * 40, None, trusted=True), EventFacts("local", "x", None)):
        assert _live(repo, facts) is facts


def _ci(repo: Path, monkeypatch: pytest.MonkeyPatch, title: str) -> HermesReport:
    sha = GitRepo(repo).resolve("chore/x")
    event = repo.parent / "event.json"
    pr = {
        "number": 5,
        "title": title,
        "head": {"sha": sha, "ref": "chore/x"},
        "base": {"sha": GitRepo(repo).resolve("main"), "ref": "main"},
    }
    event.write_text(json.dumps({"pull_request": pr, "repository": {"default_branch": "main"}}))
    monkeypatch.setenv("GITHUB_EVENT_NAME", "pull_request")
    monkeypatch.setenv("GITHUB_EVENT_PATH", str(event))
    monkeypatch.setenv("GITHUB_SHA", sha)
    path = repo.parent / "r.json"
    main(["ci", "--repo", str(repo), "--report", str(path)])
    return HermesReport.model_validate_json(path.read_text())


def test_ci_judges_the_title_of_now(api: Api, repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _merge(repo)
    _now(api, repo, title="título sem padrão")
    rules = [f.rule_id for f in _ci(repo, monkeypatch, "feat: título bom").findings]
    assert "CMT001" in rules


def test_ci_of_an_old_commit_says_so_and_does_not_replace_the_comment(
    api: Api, repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _merge(repo)
    _now(api, repo, head={"sha": "f" * 40, "ref": "chore/x"})
    report = _ci(repo, monkeypatch, "feat: x")
    assert [f.rule_id for f in report.findings] == ["CFG001"]
    path = str(repo.parent / "r.json")
    assert main(["comment", "--repo", str(repo), "--report", path]) == 0
    assert api.comments == []
    assert "outro commit" in capsys.readouterr().out
    _now(api, repo)
    assert main(["comment", "--repo", str(repo), "--report", path]) == 0
    assert api.comments
