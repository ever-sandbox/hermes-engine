"""``hermes promote --ambiente`` e ``hermes rollback`` fora do Actions."""

from pathlib import Path

import pytest

from hermes.domain.repo_slug import slug_from_remote
from hermes.entrypoints import delivery_commands, tokens
from hermes.entrypoints.cli import main
from tests.integration.delivery_world import World, new_world
from tests.integration.test_cli import git
from tests.unit.fake_hub import REPO

ASK = (["promote", "--ambiente", "homolog"], ["rollback", "--ambiente", "dev"])


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> World:
    world = new_world(tmp_path / "loja")
    monkeypatch.setenv("HERMES_TOKEN", "ghp_x")
    monkeypatch.setenv("GIT_SSH_COMMAND", "false")  # nunca sai para a rede
    monkeypatch.setattr(delivery_commands, "GitHubClient", lambda _t: world.hub)
    return world


def _remote(world: World, url: str) -> None:
    git(world.root, "remote", "add", "origin", url)


@pytest.mark.parametrize(
    "url",
    [
        f"https://github.com/{REPO}.git",
        f"https://github.com/{REPO}",
        f"https://x-access-token:segredo@github.com/{REPO}.git/",
        f"git@github.com:{REPO}.git",
        f"ssh://git@github.com/{REPO}.git",
        f"ssh://git@github.com:22/{REPO}",
    ],
)
def test_remote_of_github(url: str) -> None:
    assert slug_from_remote(url) == REPO


@pytest.mark.parametrize(
    "url",
    [
        "/srv/repos/loja",
        "https://git.example.com/acme/loja",
        "https://github.com.example.com/acme/loja",
        "https://example.com/github.com/acme/loja",
        "https://github.com/acme",
        "https://github.com/acme/loja/extra",
    ],
)
def test_any_other_remote_is_not_guessed(url: str) -> None:
    assert slug_from_remote(url) is None


def test_repository_comes_from_the_clone(world: World) -> None:
    world.run(world.push("fix: loja", loja="v2"))
    world.merge(world.promotion("dev").number)
    world.sync()
    _remote(world, f"git@github.com:{REPO}.git")
    assert main(["promote", "--repo", str(world.root), "--ambiente", "homolog"]) == 0
    assert world.promotion("homolog").targets == {"loja"}
    assert main(["rollback", "--repo", str(world.root), "--ambiente", "dev"]) == 0
    assert world.open("hermes/rollback-dev-")[0].targets == {"loja"}


@pytest.mark.parametrize("ask", ASK)
@pytest.mark.parametrize("url", [None, "https://user:segredo@git.example.com/acme/loja"])
def test_without_a_known_repository_the_message_is_clear(
    world: World, capsys: pytest.CaptureFixture[str], ask: list[str], url: str | None
) -> None:
    if url:
        _remote(world, url)
    assert main([*ask, "--repo", str(world.root)]) == 2
    err = capsys.readouterr().err
    assert "GITHUB_REPOSITORY=owner/nome" in err
    assert "segredo" not in err


@pytest.mark.parametrize("ask", ASK)
def test_outside_a_clone_the_message_is_clear(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], ask: list[str]
) -> None:
    assert main([*ask, "--repo", str(tmp_path)]) == 2
    assert "GITHUB_REPOSITORY=owner/nome" in capsys.readouterr().err


def test_without_a_token_the_message_is_clear(
    world: World, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("HERMES_TOKEN")
    _remote(world, f"git@github.com:{REPO}.git")
    assert main(["rollback", "--repo", str(world.root), "--ambiente", "dev"]) == 4
    assert "HERMES_TOKEN" in capsys.readouterr().err
    assert tokens.automation_token(REPO) == 4


def test_base_is_the_default_branch_of_the_clone(world: World) -> None:
    git(world.root, "branch", "-m", "principal")
    _remote(world, f"git@github.com:{REPO}.git")
    git(world.root, "update-ref", "refs/remotes/origin/principal", "HEAD")
    git(world.root, "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/principal")
    world.run(world.push("fix: loja", loja="v2"))
    world.merge(world.promotion("dev").number)
    world.sync()
    sent: list[str] = []
    create = delivery_commands.PullRequests.create

    def spy(self: object, branch: str, base: str, title: str, body: str) -> object:
        sent.append(base)
        return create(self, branch, base, title, body)  # type: ignore[arg-type]

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(delivery_commands.PullRequests, "create", spy)
        assert main(["promote", "--repo", str(world.root), "--ambiente", "homolog"]) == 0
    assert sent == ["principal"]
