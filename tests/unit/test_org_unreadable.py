"""No Actions, org ilegível é falha fechada; assinatura exigida sem identidade também."""

import argparse
import asyncio
from pathlib import Path
from typing import Any

import pytest

from hermes.adapters.github import GitHubError
from hermes.contracts.report import Artifact
from hermes.domain.levels import Enforcement
from hermes.entrypoints import cli, event_context, platform_commands
from hermes.entrypoints.event_context import org_text
from hermes.services.signature import CosignAccess, SignatureJob, run_signature

ARGS = argparse.Namespace(org=None)
SLUG = "acme/loja"


class Client:
    def __init__(self, answer: Any) -> None:
        self.answer = answer

    def read_file(self, repo: str, path: str) -> Any:
        assert (repo, path) == ("acme/.github", "hermes-org.yml")
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


@pytest.fixture(autouse=True)
def _env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    monkeypatch.setenv("GITHUB_TOKEN", "t")
    monkeypatch.delenv("HERMES_TOKEN", raising=False)
    _answer(monkeypatch, None)


def _answer(monkeypatch: pytest.MonkeyPatch, answer: Any) -> None:
    monkeypatch.setattr(event_context, "client_from_env", lambda *_: Client(answer))


def test_missing_org_in_actions_fails_closed_with_the_way_out() -> None:
    with pytest.raises(GitHubError) as error:
        org_text(ARGS, SLUG)
    assert "acme/.github:hermes-org.yml" in str(error.value)
    assert "HERMES_SEM_ORG=true" in str(error.value)


@pytest.mark.parametrize("status", [403, 500])
def test_error_reading_the_org_is_never_absence(
    monkeypatch: pytest.MonkeyPatch, status: int
) -> None:
    _answer(monkeypatch, GitHubError(f"HTTP {status}", status))
    monkeypatch.setenv("HERMES_SEM_ORG", "true")
    with pytest.raises(GitHubError):
        org_text(ARGS, SLUG)


def test_no_token_in_actions_fails_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("GITHUB_TOKEN")
    with pytest.raises(GitHubError, match="sem token"):
        org_text(ARGS, SLUG)


def test_automation_token_also_reads_the_org(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("GITHUB_TOKEN")
    monkeypatch.setenv("HERMES_TOKEN", "t")
    _answer(monkeypatch, ("org", "sha"))
    assert org_text(ARGS, SLUG)[0] == "org"


def test_explicit_opt_out_and_local_use_go_on_without_org(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HERMES_SEM_ORG", "true")
    assert org_text(ARGS, SLUG)[0] is None
    monkeypatch.delenv("HERMES_SEM_ORG")
    monkeypatch.delenv("GITHUB_ACTIONS")
    assert org_text(ARGS, SLUG)[0] is None


def test_opt_out_does_not_count_where_the_reading_app_exists(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Token da App que não saiu (chave errada, por exemplo) não vira "sem org"."""
    monkeypatch.setenv("HERMES_SEM_ORG", "true")
    monkeypatch.setenv("HERMES_LEITURA_CONFIGURADA", "true")
    with pytest.raises(GitHubError, match="App Hermes Leitura"):
        org_text(ARGS, SLUG)


def test_readable_org_wins_over_the_opt_out(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HERMES_SEM_ORG", "true")
    _answer(monkeypatch, ("org", "sha"))
    assert org_text(ARGS, SLUG)[0] == "org"


def test_hermes_ci_exits_4_and_the_comment_still_goes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("GITHUB_REPOSITORY", SLUG)
    monkeypatch.delenv("GITHUB_EVENT_NAME", raising=False)
    monkeypatch.delenv("GITHUB_SHA", raising=False)
    report = str(tmp_path / "r.json")
    assert cli.main(["ci", "--repo", str(tmp_path), "--report", report]) == 4
    assert "HERMES_SEM_ORG" in capsys.readouterr().err
    assert platform_commands._org_or_none(ARGS, SLUG)[0] is None


class NoCosign:
    async def cosign(self, *_: object) -> None:
        raise AssertionError("sem identidade não há o que assinar")


DIGEST = "sha256:" + "a" * 64


@pytest.mark.parametrize(("enforcement", "kept"), [(Enforcement.BLOCK, 0), (Enforcement.WARN, 1)])
def test_required_signature_without_identity_fails(enforcement: Enforcement, kept: int) -> None:
    built = Artifact(target="api", image="ghcr.io/acme/api", digest=DIGEST)
    job = SignatureJob(
        None, CosignAccess(), enforcement, (built,), (("web", f"ghcr.io/acme/web@{DIGEST}"),)
    )
    artifacts, judged = asyncio.run(run_signature(NoCosign(), job))  # type: ignore[arg-type]
    assert len(artifacts) == kept
    findings = [f for _, f in judged if f is not None]
    assert [f.rule_id for f in findings] == ["SIG001", "SIG002"]
    assert all(f.severity is enforcement.severity and not f.waivable for f in findings)
    assert "HERMES_ENGINE_REPO" in findings[0].message


def test_nothing_to_sign_stays_not_applicable() -> None:
    job = SignatureJob(None, CosignAccess(), Enforcement.BLOCK)
    _, judged = asyncio.run(run_signature(NoCosign(), job))  # type: ignore[arg-type]
    assert [f for _, f in judged] == [None]
