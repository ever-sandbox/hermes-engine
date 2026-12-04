"""Quais PRs abertos o Hermes pode substituir ou refazer: família exata, mesmo repo, todos."""

import pytest

from hermes.adapters.github_prs import PullRequests
from hermes.domain.hermes_branches import in_family
from tests.unit.fake_hub import REPO, FakeHub


@pytest.mark.parametrize(
    ("branch", "prefix"),
    [
        ("hermes/promover-dev-eu-aaaaaaa", "hermes/promover-dev-"),
        ("hermes/candidata-prod-br-aaaaaaa", "hermes/candidata-prod-"),
        ("hermes/rollback-prod-br-aaaaaaa", "hermes/rollback-prod-"),
        ("hermes/promover-dev-1-aaaaaaa", "hermes/promover-dev-"),
        ("hermes/hotfix-x", "hermes/hotfix-"),
    ],
)
def test_other_environments_are_not_in_the_family(branch: str, prefix: str) -> None:
    assert not in_family(branch, prefix)
    hub = FakeHub()
    hub.add_pull(branch)
    prs = PullRequests(hub, REPO)
    assert prs.open_prs_with_prefix(prefix) == []
    assert prs.close_open_with_prefix(prefix, 0, "substituído") == []
    assert hub.open_branches() == [branch]


def test_the_family_is_the_prefix_plus_the_commit() -> None:
    assert in_family("hermes/promover-dev-abcdef0", "hermes/promover-dev-")
    assert in_family("hermes/promover-dev-eu-abcdef0", "hermes/promover-dev-eu-")
    assert in_family("hermes/hotfix-12-abcdef0", "hermes/hotfix-")
    assert in_family("hermes/hotfix-12-abcdef0", "hermes/hotfix-12-abcdef0")


@pytest.mark.parametrize("repo", ["fulano/servico", None])
def test_fork_prs_are_never_replaced_or_redone(repo: str | None) -> None:
    hub = FakeHub()
    hub.add_pull("hermes/promover-dev-aaaaaaa", repo=repo)
    prs = PullRequests(hub, REPO)
    assert prs.open_prs_with_prefix("hermes/promover-dev-") == []
    assert prs.close_open_with_prefix("hermes/promover-dev-", 0, "x") == []


def test_open_prs_beyond_the_first_page_count() -> None:
    hub = FakeHub()
    for n in range(130):
        hub.add_pull(f"dependabot/{n}")
    hub.add_pull("hermes/promover-dev-aaaaaaa")
    prs = PullRequests(hub, REPO)
    assert prs.open_prs_with_prefix("hermes/promover-dev-") == [
        (131, "hermes/promover-dev-aaaaaaa")
    ]


class PagedHub(FakeHub):
    """Listas longas de revisões, eventos, arquivos e comentários."""

    def get(self, path: str) -> object:
        route, _, query = path.partition("?")
        page = int(query.rsplit("page=", 1)[1]) if "&page=" in query else 1
        item = {
            "reviews": {"user": {"login": "ana"}, "state": "COMMENTED"},
            "events": {"event": "labeled", "label": {"name": "x"}, "actor": {"login": "ana"}},
            "files": {"filename": "a", "status": "removed"},
            "comments": {"id": 1, "body": ""},
        }.get(route.rsplit("/", 1)[1])
        if item is None:
            return {"merged": True, "user": {"login": "bot"}, "head": {"sha": "h"}}
        last = {
            "reviews": {"user": {"login": "ana"}, "state": "APPROVED", "commit_id": "h"},
            "events": {"event": "labeled", "label": {"name": "ok"}, "actor": {"login": "ana"}},
            "files": {"filename": "z", "status": "removed"},
            "comments": {"id": 9, "body": "<!-- marca -->"},
        }[route.rsplit("/", 1)[1]]
        return [item] * 100 if page == 1 else [last]


def test_lists_are_read_to_the_end() -> None:
    hub = PagedHub()
    prs = PullRequests(hub, REPO)
    assert prs.author_and_reviews(1)[1][-1] == ("ana", "APPROVED")
    assert prs.current_labelers(1, "ok") == ["ana"]
    assert prs.merged_files(1)[-1] == "z"  # type: ignore[index]
    assert "z" in prs.files_at(1, "b")
    prs.upsert_comment(1, "<!-- marca -->", "novo")
    assert hub.writes == [("PATCH", f"/repos/{REPO}/issues/comments/9")]
