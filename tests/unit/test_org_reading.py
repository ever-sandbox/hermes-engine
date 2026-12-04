"""``hermes leitura``: o passo com o token lê e revoga; o ``hermes ci`` só recebe o resultado."""

import argparse
import json
import stat
from pathlib import Path
from typing import Any

import pytest

from hermes.adapters.github import GitHubClient, GitHubError
from hermes.domain.org_reading import OrgReading, teams_in
from hermes.entrypoints import event_context, reading_commands, tokens
from hermes.entrypoints.cli import main
from hermes.entrypoints.event_context import org_text
from hermes.entrypoints.tokens import org_reading, pull_requests

ORG = "aprovadores_padrao: [acme*plataforma, 'outra*time', ana]\n"
REPO_YML = "aprovadores: ['acme*lideres', acme*sumido]\n"
SLUG = "acme/loja"
READER, ACTIONS = "leitura", "actions"


class Api(GitHubClient):
    """``.github`` privado: só o token da App Leitura o lê, e só ele lê times."""

    calls: Any = None
    broken = ""

    def read_file(self, repo: str, path: str) -> tuple[str, str] | None:
        private = {("acme/.github", "hermes-org.yml"): ORG} if self.token == READER else {}
        public = {(SLUG, "hermes.yml"): REPO_YML} if self.token == ACTIONS else {}
        text = {**private, **public}.get((repo, path))
        return (text, "s") if text else None

    def get_all(self, path: str) -> list[Any] | None:
        self.calls.append(("GET", path))
        if self.broken and self.broken in path:
            raise GitHubError("caiu", 500)
        assert self.token == READER
        teams = {"plataforma": ["Ana"], "lideres": ["bia", "rui"]}
        name = path.split("/")[4]
        return [{"login": n} for n in teams[name]] if name in teams else None

    def call(self, method: str, path: str, body: Any = None) -> Any:
        self.calls.append((method, path))
        return None


@pytest.fixture
def api(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> type[Api]:
    def client(env: Any = None) -> Api:
        return Api((env or {"GITHUB_TOKEN": "actions"})["GITHUB_TOKEN"])

    for module in (event_context, reading_commands, tokens):
        monkeypatch.setattr(module, "client_from_env", client)
    monkeypatch.setattr(Api, "calls", [])
    monkeypatch.setattr(Api, "broken", "")
    for key, value in {
        "GITHUB_ACTIONS": "true",
        "GITHUB_REPOSITORY": SLUG,
        "GITHUB_TOKEN": "actions",
        "GITHUB_RUN_ID": "7",
        "GITHUB_RUN_ATTEMPT": "1",
        "RUNNER_TEMP": str(tmp_path),
        "HERMES_TOKEN_LEITURA": "leitura",
    }.items():
        monkeypatch.setenv(key, value)
    return Api


@pytest.fixture
def read(api: type[Api], monkeypatch: pytest.MonkeyPatch) -> Path:
    """O passo ``hermes leitura`` rodou; o seguinte não tem o token."""
    assert main(["leitura"]) == 0
    monkeypatch.delenv("HERMES_TOKEN_LEITURA")
    return tokens.reading_path() or Path()


def test_only_teams_of_the_org_are_listed() -> None:
    found = teams_in(ORG, REPO_YML, None, "x: '**/*.cs'\ny: a*\n")
    assert found == ("acme*lideres", "acme*plataforma", "acme*sumido", "outra*time")


def test_reading_is_saved_privately_without_the_token_and_the_token_is_revoked(
    api: type[Api], read: Path
) -> None:
    assert stat.S_IMODE(read.stat().st_mode) == 0o600
    assert "leitura" not in read.read_text()
    assert api.calls[-1] == ("DELETE", "/installation/token")
    assert not any("outra" in path for _, path in api.calls)


def test_ci_without_the_token_reads_a_private_org_and_its_teams(
    read: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    args = argparse.Namespace(org=None)
    assert org_text(args, SLUG) == (ORG, "hermes-org.yml")
    prs = pull_requests(SLUG)
    assert prs.reads_teams
    assert prs.is_team_member("acme", "plataforma", "ana")
    assert prs.is_team_member("acme", "lideres", "bia")
    assert not prs.is_team_member("acme", "lideres", "ana")
    assert not prs.is_team_member("acme", "sumido", "ana")
    read.unlink()
    monkeypatch.setenv("HERMES_LEITURA_CONFIGURADA", "true")
    with pytest.raises(GitHubError, match="App Hermes Leitura"):
        org_text(args, SLUG)
    assert not pull_requests(SLUG).reads_teams


@pytest.mark.parametrize("key", ["GITHUB_RUN_ID", "GITHUB_RUN_ATTEMPT"])
def test_reading_of_another_run_is_ignored(
    read: Path, monkeypatch: pytest.MonkeyPatch, key: str
) -> None:
    assert org_reading() is not None
    monkeypatch.setenv(key, "9")
    assert org_reading() is None


@pytest.mark.parametrize("text", ["", "[]", "{}", json.dumps({"execucao": "7/1", "org": 1})])
def test_unreadable_file_is_ignored(read: Path, text: str) -> None:
    read.write_text(text)
    assert org_reading() is None


def test_team_that_cannot_be_read_is_not_empty_and_the_token_is_still_revoked(
    api: type[Api], capsys: pytest.CaptureFixture[str]
) -> None:
    api.broken = "lideres"
    assert main(["leitura"]) == 0
    found = org_reading()
    assert found is not None
    assert set(found.teams) == {"acme*plataforma"}
    assert "acme*lideres" in capsys.readouterr().err
    assert api.calls[-1] == ("DELETE", "/installation/token")


def test_failure_still_revokes_and_leaves_nothing(
    api: type[Api], monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(*_: object) -> None:
        raise GitHubError("caiu")

    monkeypatch.setattr(Api, "read_file", fail)
    assert main(["leitura"]) == 4
    assert api.calls == [("DELETE", "/installation/token")]
    assert org_reading() is None


def test_without_the_app_there_is_nothing_to_do(
    api: type[Api], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("HERMES_TOKEN_LEITURA")
    assert main(["leitura"]) == 0
    assert api.calls == []


def test_round_trip() -> None:
    reading = OrgReading("7/1", None, {"acme*x": frozenset({"b", "a"})})
    assert OrgReading.from_doc(json.loads(json.dumps(reading.to_doc()))) == reading
