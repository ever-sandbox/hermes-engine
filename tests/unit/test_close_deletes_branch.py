"""PR do Hermes fechado por substituição leva a branch junto (GOV-BR-004)."""

from typing import Any

import pytest

from hermes.adapters.github import GitHubError
from hermes.adapters.github_prs import PullRequests
from tests.unit.fake_hub import REPO, FakeHub


class FakeGh:
    def __init__(self, pulls: list[dict[str, Any]], refuse_delete: bool = False) -> None:
        self.pulls = pulls
        self.refuse_delete = refuse_delete
        self.calls: list[tuple[str, str]] = []

    def get_all(self, path: str) -> Any:
        return self.pulls

    def call(self, method: str, path: str, body: Any = None) -> Any:
        self.calls.append((method, path))
        if method == "DELETE" and self.refuse_delete:
            raise GitHubError("422 Reference does not exist")
        return {}


def _pr(number: int, ref: str) -> dict[str, Any]:
    return {"number": number, "head": {"ref": ref, "repo": {"full_name": "acme/x"}}}


def _prs(gh: FakeGh) -> PullRequests:
    return PullRequests(gh, "acme/x")  # type: ignore[arg-type]


def test_closed_hermes_pr_deletes_its_branch() -> None:
    gh = FakeGh([_pr(1, "hermes/promover-dev-aaaaaaa"), _pr(2, "hermes/promover-dev-bbbbbbb")])
    assert _prs(gh).close_open_with_prefix("hermes/promover-dev-", 2, "substituído") == [1]
    assert ("DELETE", "/repos/acme/x/git/refs/heads/hermes/promover-dev-aaaaaaa") in gh.calls
    assert not any(p.endswith("promover-dev-bbbbbbb") for m, p in gh.calls if m == "DELETE")


def test_non_hermes_branch_is_never_deleted() -> None:
    gh = FakeGh([_pr(3, "fix/abcdef0")])
    assert _prs(gh).close_open_with_prefix("fix/", 9, "substituído") == [3]
    assert not any(m == "DELETE" for m, _ in gh.calls)


def test_delete_failure_does_not_break_delivery() -> None:
    gh = FakeGh([_pr(4, "hermes/candidata-prod-ccccccc")], refuse_delete=True)
    assert _prs(gh).close_open_with_prefix("hermes/candidata-prod-", 9, "x") == [4]


def _hub(*branches: str) -> FakeHub:
    hub = FakeHub()
    for name in branches:
        hub.branches[name] = {}
    return hub


def test_leftover_branches_of_closed_or_merged_prs_are_deleted() -> None:
    hub = _hub("hermes/promover-homolog-aaaaaaa", "hermes/promover-homolog-bbbbbbb")
    hub.add_pull("hermes/promover-homolog-aaaaaaa", state="closed")
    hub.add_pull("hermes/promover-homolog-bbbbbbb", state="closed", merged_at="2026-12-01")
    gone = PullRequests(hub, REPO).delete_closed_branches("hermes/promover-homolog-")
    assert gone == ["hermes/promover-homolog-aaaaaaa", "hermes/promover-homolog-bbbbbbb"]
    assert hub.branches == {}


def test_open_pr_and_branch_without_pr_are_kept() -> None:
    hub = _hub("hermes/candidata-prod-aaaaaaa", "hermes/candidata-prod-bbbbbbb")
    hub.add_pull("hermes/candidata-prod-aaaaaaa", state="closed")
    hub.add_pull("hermes/candidata-prod-aaaaaaa")  # reaberto pela execução seguinte
    assert PullRequests(hub, REPO).delete_closed_branches("hermes/candidata-prod-") == []
    assert set(hub.branches) == {"hermes/candidata-prod-aaaaaaa", "hermes/candidata-prod-bbbbbbb"}


def test_other_family_fork_and_non_hermes_prefix_are_kept() -> None:
    hub = _hub("hermes/promover-dev-eu-aaaaaaa", "hermes/promover-dev-bbbbbbb", "fix/ccccccc")
    hub.add_pull("hermes/promover-dev-eu-aaaaaaa", state="closed")
    hub.add_pull("hermes/promover-dev-bbbbbbb", repo="fulano/servico", state="closed")
    hub.add_pull("fix/ccccccc", state="closed")
    prs = PullRequests(hub, REPO)
    assert prs.delete_closed_branches("hermes/promover-dev-") == []
    assert prs.delete_closed_branches("fix/") == []
    assert len(hub.branches) == 3


@pytest.mark.parametrize("status", [404, 422])
def test_branch_already_gone_is_not_an_error(status: int) -> None:
    hub = _hub("hermes/promover-dev-aaaaaaa")
    hub.add_pull("hermes/promover-dev-aaaaaaa", state="closed")

    def gone(method: str, path: str) -> None:
        if method == "DELETE":
            raise GitHubError("já apagada", status)

    hub.__dict__["before_write"] = gone
    assert PullRequests(hub, REPO).delete_closed_branches("hermes/promover-dev-") == []
