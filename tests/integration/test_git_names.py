from pathlib import Path

from hermes.adapters.git import GitRepo
from hermes.adapters.worktree import Worktree
from hermes.contracts.org_config import SecurityFloor, WaiverPolicy
from hermes.domain.ci_event import EventFacts
from hermes.services.ci_run import CiContext, _with_overlays
from hermes.services.execute import ExecOptions
from tests.integration.test_cli import git


def test_file_names_outside_ascii_come_whole(tmp_path: Path) -> None:
    git(tmp_path, "init", "-q")
    git(tmp_path, "config", "user.email", "dev@example.com")
    git(tmp_path, "config", "user.name", "dev")
    (tmp_path / "ação").mkdir()
    (tmp_path / "ação" / "x.txt").write_text("x")
    git(tmp_path, "add", "-A")
    git(tmp_path, "commit", "-qm", "x")
    assert GitRepo(tmp_path).list_files("HEAD") == ("ação/x.txt",)


def test_ci_hands_the_versioned_build_folders_to_the_secret_scan(tmp_path: Path) -> None:
    git(tmp_path, "init", "-q")
    git(tmp_path, "config", "user.email", "dev@example.com")
    git(tmp_path, "config", "user.name", "dev")
    for path in ("web/dist/a.js", "web/obj/b.js"):
        (tmp_path / path).parent.mkdir(parents=True)
        (tmp_path / path).write_text("x")
    git(tmp_path, "add", "-f", "web/dist")
    git(tmp_path, "commit", "-qm", "x")
    repo = GitRepo(tmp_path)
    sha = repo.resolve("HEAD")
    ctx = CiContext(
        "acme/loja",
        EventFacts("push", sha, None),
        "local",
        None,
        SecurityFloor(),
        WaiverPolicy(),
        ExecOptions("loja", sha),
    )
    opts = _with_overlays(repo, Worktree(tmp_path), ctx, None, ())
    assert opts is not None
    assert opts.scan_paths == ("web/dist",)


def test_diff_and_tree_bring_names_outside_ascii_whole(tmp_path: Path) -> None:
    git(tmp_path, "init", "-q")
    git(tmp_path, "config", "user.email", "dev@example.com")
    git(tmp_path, "config", "user.name", "dev")
    git(tmp_path, "commit", "-q", "--allow-empty", "-m", "x")
    base = GitRepo(tmp_path).resolve("HEAD")
    (tmp_path / "ajusté.yaml").write_text("x")
    git(tmp_path, "add", "-A")
    git(tmp_path, "commit", "-qm", "y")
    repo = GitRepo(tmp_path)
    assert repo.changed_files(base, "HEAD") == ("ajusté.yaml",)
    assert [p for p, _ in repo.tree_entries("HEAD", ())] == ["ajusté.yaml"]
    (entry,) = repo.entries("HEAD")
    assert (entry.mode, repo.blob(entry.blob)) == ("100644", b"x")
