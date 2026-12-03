"""PR do Hermes fechado por substituição leva a branch junto (GOV-BR-004)."""

from typing import Any

from hermes.adapters.github import GitHubError
from hermes.adapters.github_prs import PullRequests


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
