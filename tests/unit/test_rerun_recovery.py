"""Promoção e rollback que morrem no meio terminam quando o job é reexecutado."""

from pathlib import Path

import pytest

from hermes.adapters.github import GitHubError
from hermes.adapters.github_prs import PullRequests
from hermes.adapters.worktree import Worktree
from hermes.domain.overlay_images import ImageRef
from hermes.domain.promotion import EnvSpec, overlay_path
from hermes.services.candidate import ReleaseContext
from hermes.services.pr_branch import PrSpec, ensure_pr
from hermes.services.promotion_pr import Move, open_promotion
from hermes.services.rollback import RollbackRequest, open_rollback
from tests.unit.fake_hub import REPO, FakeHub

SHA = "a" * 40
D1, D2 = ("sha256:" + c * 64 for c in "12")
DEV = EnvSpec("dev", None, True, False, ())
BRANCH = "hermes/promover-dev-aaaaaaa"
FILES = [overlay_path(t, "dev") for t in ("loja-api", "web-portal")]
MOVE = Move(
    DEV, {t: ImageRef(f"ghcr.io/acme/{t}", D2) for t in ("loja-api", "web-portal")}, "build novo"
)


def _promote(hub: FakeHub, root: Path) -> list[str]:
    ctx = ReleaseContext(SHA, "main")
    return open_promotion(PullRequests(hub, REPO), Worktree(root), ctx, MOVE)


def _writes_of_a_clean_run(root: Path) -> int:
    hub = FakeHub()
    _promote(hub, root)
    return len(hub.writes)


def test_promotion_recovers_from_a_crash_at_any_write(tmp_path: Path) -> None:
    total = _writes_of_a_clean_run(tmp_path)
    assert total >= 4  # branch, dois arquivos, PR, auto-merge
    for step in range(1, total + 1):
        hub = FakeHub()
        hub.__dict__["fail_at"] = step
        try:
            _promote(hub, tmp_path)
        except GitHubError:
            hub.__dict__["fail_at"] = 0
            _promote(hub, tmp_path)
        assert hub.open_branches() == [BRANCH], f"queda na escrita {step}"
        assert sorted(hub.branches[BRANCH]) == sorted(FILES)
        assert ("POST", "/graphql") in hub.writes


def test_rerun_of_a_complete_promotion_adds_no_commit(tmp_path: Path) -> None:
    hub = FakeHub()
    _promote(hub, tmp_path)
    commits = hub.commits[BRANCH]
    lines = _promote(hub, tmp_path)
    assert hub.commits[BRANCH] == commits  # commit novo derrubaria a aprovação
    assert lines[0] == "PR #1 já estava aberto: atualizado (https://example/pr/1)"


def test_rerun_after_the_merge_is_a_no_op(tmp_path: Path) -> None:
    hub = FakeHub()
    _promote(hub, tmp_path)
    hub.pulls[0].update(state="closed", merged_at="2026-12-01T00:00:00Z")
    del hub.branches[BRANCH]  # apagada no merge
    newer = hub.add_pull("hermes/promover-dev-bbbbbbb")
    done = len(hub.writes)
    lines = _promote(hub, tmp_path)
    assert lines == ["PR #1 já foi mergeado (https://example/pr/1): nada a fazer"]
    assert len(hub.writes) == done
    assert newer["state"] == "open"


def test_branch_with_an_extra_file_is_redone() -> None:
    hub = FakeHub()
    prs = PullRequests(hub, REPO)
    spec = PrSpec(BRANCH, SHA, "main", {"a": "1"}, "t", "b", "m")
    ensure_pr(prs, spec)
    hub.branches[BRANCH]["fulano"] = "x"
    ensure_pr(prs, spec)
    assert hub.branches[BRANCH] == {"a": "1"}


def test_fork_pr_with_the_same_branch_name_is_not_reused(tmp_path: Path) -> None:
    hub = FakeHub()
    hub.add_pull(BRANCH, repo="fulano/servico", merged_at="2026-12-01T00:00:00Z")
    _promote(hub, tmp_path)
    assert len(hub.pulls) == 2


@pytest.fixture
def rolled(monkeypatch: pytest.MonkeyPatch) -> None:
    def files(
        _repo: object, _head: str, env: str, targets: list[str], *_: object
    ) -> dict[str, str | None]:
        return {overlay_path(t, env): D1 for t in targets}

    monkeypatch.setattr("hermes.services.rollback.rollback_files", files)


def _rollback(hub: FakeHub, *targets: str) -> list[str]:
    req = RollbackRequest(DEV, targets, "quebrou", SHA, "main")
    return open_rollback(PullRequests(hub, REPO), None, req)  # type: ignore[arg-type]


@pytest.mark.usefixtures("rolled")
def test_rollback_recovers_from_a_crash_at_any_write() -> None:
    for step in range(1, 6):
        hub = FakeHub()
        hub.__dict__["fail_at"] = step
        try:
            _rollback(hub, "loja-api", "web-portal")
        except GitHubError:
            hub.__dict__["fail_at"] = 0
            _rollback(hub, "loja-api", "web-portal")
        assert hub.open_branches() == ["hermes/rollback-dev-aaaaaaa"]
        assert sorted(hub.branches["hermes/rollback-dev-aaaaaaa"]) == sorted(FILES)


@pytest.mark.usefixtures("rolled")
def test_second_rollback_on_the_same_commit_keeps_the_first_target() -> None:
    hub = FakeHub()
    _rollback(hub, "loja-api")
    _rollback(hub, "web-portal")
    assert sorted(hub.branches["hermes/rollback-dev-aaaaaaa"]) == sorted(FILES)


@pytest.mark.usefixtures("rolled")
def test_rollback_already_merged_is_a_no_op() -> None:
    hub = FakeHub()
    _rollback(hub, "loja-api")
    hub.pulls[0].update(state="closed", merged_at="2026-12-01T00:00:00Z")
    assert "nada a fazer" in _rollback(hub, "loja-api")[0]
    assert len(hub.pulls) == 1


@pytest.mark.parametrize("moment", ["/git/refs", "/pulls"])
def test_branch_or_pr_created_by_another_run_in_the_middle_is_reused(moment: str) -> None:
    hub = FakeHub()
    prs = PullRequests(hub, REPO)
    spec = PrSpec(BRANCH, SHA, "main", {"a": "1"}, "t", "b", "m")

    def other_run(_method: str, path: str) -> None:
        if path.endswith(moment):
            hub.__dict__["before_write"] = None
            ensure_pr(prs, spec)

    hub.__dict__["before_write"] = other_run
    done = ensure_pr(prs, spec)
    assert hub.open_branches() == [BRANCH]
    assert done.number == 1
    assert hub.branches[BRANCH] == {"a": "1"}
