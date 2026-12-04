"""Toda abertura ou atualização de PR do Hermes é um commit e um push só."""

from collections.abc import Mapping

import pytest

from hermes.adapters.github import GitHubError
from hermes.adapters.github_prs import PullRequests
from hermes.services.pr_branch import PrSpec, ensure_pr
from tests.unit.fake_hub import REPO, FakeHub

SHA = "a" * 40
BRANCH = "hermes/promover-dev-aaaaaaa"
MANY: dict[str, str | None] = {f"infra/{n}/kustomization.yaml": f"v{n}" for n in range(60)}


def _spec(files: Mapping[str, str | None]) -> PrSpec:
    return PrSpec(BRANCH, SHA, "main", files, "t", "b", "chore(hermes): promover dev")


def _pushes(hub: FakeHub) -> list[tuple[str, str]]:
    """Escritas que movem a branch: é o que a atividade do repositório registra."""
    return [w for w in hub.writes if "/git/refs" in w[1]]


def test_many_files_are_one_commit_and_one_push() -> None:
    hub = FakeHub()
    ensure_pr(PullRequests(hub, REPO, requested_by=("ana",)), _spec(MANY))
    assert hub.branches[BRANCH] == MANY
    assert hub.commit_messages(1) == ["chore(hermes): promover dev\n\nPedido-por: ana"]
    assert len(_pushes(hub)) == 1
    assert len(hub.writes) == 4  # árvore, commit, branch e PR


def test_branch_never_exists_without_the_files() -> None:
    for step in (1, 2, 3):
        hub = FakeHub()
        hub.__dict__["fail_at"] = step
        with pytest.raises(GitHubError):
            ensure_pr(PullRequests(hub, REPO), _spec(MANY))
        assert hub.branches == {}


def test_update_is_one_commit_on_top_with_only_what_differs() -> None:
    hub = FakeHub({"velho": "x"})
    prs = PullRequests(hub, REPO, requested_by=("ana",))
    ensure_pr(prs, _spec(MANY))
    hub.pulls[0]["state"] = "closed"
    hub.writes.clear()
    ensure_pr(PullRequests(hub, REPO), _spec({**MANY, "infra/0/kustomization.yaml": "novo"}))
    assert hub.branches[BRANCH]["infra/0/kustomization.yaml"] == "novo"
    assert hub.commits[BRANCH] == 2
    assert "Pedido-por: ana" in hub.messages[BRANCH][0]  # o commit anterior continua na branch
    assert len(_pushes(hub)) == 1


def test_half_written_branch_of_an_older_engine_is_completed_in_one_commit() -> None:
    hub = FakeHub({"sai": "x"})
    prs = PullRequests(hub, REPO)
    prs.open_branch_with_files(BRANCH, SHA, {"a": "1"}, "m")
    hub.writes.clear()
    ensure_pr(prs, _spec({"a": "1", "b": "2", "c": "3", "sai": None, "nunca": None}))
    assert hub.branches[BRANCH] == {"a": "1", "b": "2", "c": "3"}
    assert hub.commits[BRANCH] == 2
    assert len(_pushes(hub)) == 1


def test_nothing_to_change_moves_nothing() -> None:
    hub = FakeHub({"sai": "x"})
    prs = PullRequests(hub, REPO)
    files: dict[str, str | None] = {"a": "1", "sai": None}
    ensure_pr(prs, _spec(files))
    hub.writes.clear()
    ensure_pr(prs, _spec(files))
    assert [w for w in hub.writes if "/git/" in w[1]] == []


def test_someone_elses_push_in_the_middle_is_not_overwritten() -> None:
    """Completar a branch não força: se ela andou, a execução falha e o re-run recalcula."""
    hub = FakeHub()
    prs = PullRequests(hub, REPO)
    ensure_pr(prs, _spec({"a": "1"}))

    def push(method: str, path: str) -> None:
        if method == "PATCH" and "/git/refs/" in path:
            hub.messages[BRANCH].append("push de alguém")

    hub.__dict__["before_write"] = push
    with pytest.raises(GitHubError):
        ensure_pr(prs, _spec({"a": "2"}))
    assert hub.branches[BRANCH] == {"a": "1"}


def test_removing_only_absent_files_still_makes_a_commit() -> None:
    hub = FakeHub()
    PullRequests(hub, REPO).open_branch_with_files(BRANCH, SHA, {"nunca": None}, "m")
    assert hub.commits[BRANCH] == 1
    assert not any(path.endswith("/git/trees") for _, path in hub.writes)
