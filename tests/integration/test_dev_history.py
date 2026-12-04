"""O histórico do modo dev vem do git da linha principal, e o CI o respeita (ADR 0030)."""

import os
import subprocess
from datetime import date, timedelta
from pathlib import Path

import pytest

from hermes.adapters.git import GitRepo
from hermes.domain.dev_mode import DevDeclaration
from hermes.entrypoints.event_context import dev_mode
from hermes.services.dev_history import git_history
from tests.integration.test_cli import git, write
from tests.integration.test_production_render import HERMES_YML, ORG_YML

ORG = ORG_YML + "governanca: {modo_dev_no_repo: true}\n"


def _with(until: date | None) -> str:
    block = f"modo_dev: {{expira: {until}, motivo: projeto novo em adoção}}\n" if until else ""
    return HERMES_YML + block


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    git(tmp_path, "init", "-q", "-b", "main")
    git(tmp_path, "config", "user.email", "dev@example.com")
    git(tmp_path, "config", "user.name", "dev")
    return tmp_path


def _commit(root: Path, text: str, when: date) -> None:
    write(root, "hermes.yml", text)
    git(root, "add", "-A")
    stamp = f"{when}T12:00:00+00:00"
    env = {**os.environ, "GIT_AUTHOR_DATE": "2000-01-01T00:00:00Z", "GIT_COMMITTER_DATE": stamp}
    subprocess.run(["git", "-C", str(root), "commit", "-qm", "x"], check=True, env=env)


def test_history_and_limit(repo: Path) -> None:
    today = date.today()
    start = today - timedelta(days=170)
    _commit(repo, _with(start + timedelta(days=89)), start)
    _commit(repo, _with(today + timedelta(days=5)), start + timedelta(days=85))
    history = git_history(GitRepo(repo), "HEAD")
    assert [d.since for d in history] == [start, start + timedelta(days=85)]
    text = (repo / "hermes.yml").read_text()

    def active(org: str) -> tuple[bool, list[str]]:
        on, found = dev_mode(org, "org", text, lambda: git_history(GitRepo(repo), "HEAD"))
        return on, [f.rule_id for f in found]

    assert active(ORG) == (True, ["DEV001"])  # 171 dias
    assert active(ORG.replace("true}", "true, modo_dev_total_dias: 170}")) == (False, ["DEV005"])
    assert active(ORG_YML) == (False, ["DEV004"])


def test_history_of_an_absent_file_is_empty(repo: Path) -> None:
    git(repo, "commit", "-q", "--allow-empty", "-m", "x")
    assert git_history(GitRepo(repo), "HEAD") == []
    _commit(repo, "não: [é yaml", date(2026, 1, 1))
    assert git_history(GitRepo(repo), "HEAD") == [DevDeclaration(date(2026, 1, 1), None)]
