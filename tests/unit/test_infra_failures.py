"""Falha de infraestrutura: código 4, relatório gravado e nada de traceback."""

import asyncio
import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import dagger
import pytest
from dagger._exceptions import QueryErrorValue

from hermes.adapters import containers
from hermes.adapters.containers import ContainerInfraError, RunResult, _build_failed, _failed
from hermes.adapters.github import GitHubError
from hermes.contracts.repo_config import SmokeCheck
from hermes.contracts.report import HermesReport
from hermes.domain.config_check import overlays_to_validate
from hermes.domain.levels import Enforcement, Gate
from hermes.domain.status import CheckStatus
from hermes.entrypoints import cli, platform_commands
from hermes.services.config_validation import validate_overlays
from hermes.services.execute import ExecOptions, _judge, execute_plan
from hermes.services.release_tags import ImageTag, tag_images
from hermes.services.smoke import SmokeRequest, run_smoke

SHA = "c" * 40
ASK: Any = SimpleNamespace(document=None)


def _query_error(message: str) -> dagger.QueryError:
    return dagger.QueryError([QueryErrorValue(message)], ASK)


DOWN = [
    "failed to convert Dockerfile to LLB: localhost:1/x/y:1: failed to do request: Head "
    '"http://localhost:1/v2/x/y/manifests/1": dial tcp 127.0.0.1:1: connect: connection refused',
    "failed to fetch anonymous token: unexpected status: 503 Service Unavailable",
    "toomanyrequests: You have reached your pull rate limit",
]
DOCKERFILE = [
    "failed to copy source directory: lstat /naoexiste.txt: no such file or directory",
    "failed to convert Dockerfile to LLB: docker.io/library/alpine:versao-inexistente: not found",
    "dockerfile parse error on line 1: unknown instruction: FRMO (did you mean FROM?)",
]


@pytest.mark.parametrize("message", DOWN)
def test_build_error_of_network_or_registry_is_infrastructure(message: str) -> None:
    assert _build_failed(_query_error(message), 0).infra


@pytest.mark.parametrize("message", DOCKERFILE)
def test_build_error_of_the_dockerfile_is_of_the_developer(message: str) -> None:
    assert not _build_failed(_query_error(message), 0).infra


def test_any_other_dagger_error_is_infrastructure() -> None:
    assert _failed(dagger.DaggerError("sessão caiu"), 0).infra
    assert _failed(_query_error("seja o que for"), 0).infra


@pytest.fixture
def no_dagger(monkeypatch: pytest.MonkeyPatch) -> None:
    @asynccontextmanager
    async def refuse(*_: object) -> AsyncIterator[None]:
        msg = "cannot connect to engine"
        raise dagger.DaggerError(msg)
        yield

    monkeypatch.setattr(containers.dagger, "connection", refuse)


@pytest.mark.usefixtures("no_dagger")
def test_session_that_does_not_open_is_one_error_class() -> None:
    async def go() -> None:
        async with containers.session(Path()):
            pass

    with pytest.raises(ContainerInfraError, match="Dagger indisponível"):
        asyncio.run(go())


@pytest.mark.usefixtures("no_dagger")
def test_execution_without_dagger_still_gives_findings() -> None:
    outcome = execute_plan(Path(), [], {}, ExecOptions("loja", SHA))
    assert [f.rule_id for f in outcome.findings] == ["INF001"]


@pytest.mark.usefixtures("no_dagger")
def test_smoke_and_tags_without_dagger_do_not_crash() -> None:
    ref = ("ghcr.io/acme/api", "sha256:" + "1" * 64)
    (result,) = run_smoke(SmokeRequest(Path(), "dev", {"api": ref}, {"api": SmokeCheck(porta=80)}))
    assert (result.ok, result.infra) == (False, True)
    (line,) = tag_images(Path(), [ImageTag("api", *ref, "v1.0.0")], None)
    assert line.startswith("✗ v1.0.0 não gravada")


@pytest.mark.parametrize("gate", [Gate.SECRETS, Gate.TEST])
def test_gate_that_could_not_run_is_an_error_not_a_failure(gate: Gate) -> None:
    down = RunResult(False, -1, "dial tcp: i/o timeout", 0, infra=True)
    result, finding = _judge(gate, Enforcement.BLOCK, down, None)
    assert result.status is CheckStatus.ERROR
    assert finding is not None
    assert (finding.rule_id, finding.finding_class.value) == ("INF001", "infrastructure")


def test_overlay_validation_down_is_not_an_invalid_overlay() -> None:
    class Runner:
        async def validate_overlay(self, directory: str) -> RunResult:
            return RunResult(False, -1, "dial tcp: i/o timeout", 0, infra=True)

    dirs = overlays_to_validate([], [])
    assert dirs == ()
    found = asyncio.run(validate_overlays(Runner(), ["x/overlays/dev"]))  # type: ignore[arg-type]
    assert [f.rule_id for f in found] == ["INF001"]


@pytest.mark.parametrize(
    ("error", "code", "rule"),
    [
        (GitHubError("GitHub GET /x: HTTP 503"), 4, "INF001"),
        (ContainerInfraError("Dagger indisponível"), 4, "INF001"),
        (ValueError("campo inválido"), 2, "CFG001"),
    ],
)
def test_ci_that_aborts_still_writes_the_report(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, error: Exception, code: int, rule: str
) -> None:
    def abort(_args: object) -> int:
        raise error

    event = tmp_path / "event.json"
    event.write_text(
        json.dumps({"pull_request": {"number": 1, "head": {"sha": SHA}, "base": {"sha": "b" * 40}}})
    )
    monkeypatch.setattr(platform_commands, "_evaluate", abort)
    monkeypatch.setenv("GITHUB_EVENT_NAME", "pull_request")
    monkeypatch.setenv("GITHUB_EVENT_PATH", str(event))
    monkeypatch.setenv("GITHUB_SHA", "a" * 40)
    monkeypatch.setenv("GITHUB_REPOSITORY", "acme/loja")
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    path = tmp_path / "hermes-report.json"
    assert cli.main(["ci", "--report", str(path)]) == code
    report = HermesReport.model_validate_json(path.read_text())
    assert (report.run.sha, report.exit_code) == (SHA, code)
    assert [f.rule_id for f in report.findings] == [rule]
