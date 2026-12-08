"""Smoke: três tentativas, sem cache, e falha do app nunca é infraestrutura (nem o contrário)."""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import dagger
import pytest
from dagger._exceptions import QueryErrorValue

from hermes.adapters import containers
from hermes.adapters.containers import ContainerRunner, RunResult
from hermes.adapters.github_prs import PullRequests
from hermes.contracts.repo_config import SmokeCheck
from hermes.domain.ci_event import DELIVERED
from hermes.domain.overlay_images import ImageRef
from hermes.services import smoke
from hermes.services.smoke import SmokeRequest, run_smoke
from tests.unit.fake_hub import REPO, FakeHub

REF = ImageRef("ghcr.io/acme/api", "sha256:" + "1" * 64)
OK = RunResult(True, 0, "up", 1)
BAD = RunResult(False, 22, "curl: (22) 500", 1)
DOWN = RunResult(False, -1, "dial tcp", 1, infra=True)


def _run(
    monkeypatch: pytest.MonkeyPatch, answers: list[RunResult], contem: str | None = None
) -> tuple[Any, int]:
    left = list(answers)

    class Runner:
        async def smoke(self, *_: object) -> RunResult:
            return left.pop(0)

    @asynccontextmanager
    async def session(_root: object) -> AsyncIterator[Runner]:
        yield Runner()

    monkeypatch.setattr(smoke, "session", session)
    checks = {"api": SmokeCheck(porta=80, contem=contem)}
    (found,) = run_smoke(SmokeRequest(Path(), "dev", {"api": REF}, checks, wait=0))
    return found, len(answers) - len(left)


@pytest.mark.parametrize("first", [BAD, DOWN])
def test_passing_failure_is_retried(monkeypatch: pytest.MonkeyPatch, first: RunResult) -> None:
    found, calls = _run(monkeypatch, [first, OK, OK])
    assert (found.ok, calls) == (True, 2)


def test_persistent_failure_says_how_many_times(monkeypatch: pytest.MonkeyPatch) -> None:
    found, calls = _run(monkeypatch, [BAD, BAD, BAD, OK])
    assert (found.ok, found.infra, calls) == (False, False, 3)
    assert found.detail == "health falhou (exit 22): curl: (22) 500 em 3 tentativas"
    found, calls = _run(monkeypatch, [DOWN, DOWN, DOWN, OK])
    assert (found.ok, found.infra, calls) == (False, True, 3)


def test_wrong_answer_is_retried_too(monkeypatch: pytest.MonkeyPatch) -> None:
    found, _ = _run(monkeypatch, [OK, RunResult(True, 0, "v2", 1)], contem="v2")
    assert found.ok


def _query(message: str) -> dagger.QueryError:
    return dagger.QueryError([QueryErrorValue(message)], SimpleNamespace(document=None))  # type: ignore[arg-type]


def _exec(code: int, message: str = "exit", stderr: str = "") -> dagger.ExecError:
    extra = {"cmd": [], "exitCode": code, "stdout": "", "stderr": stderr, "_type": "EXEC_ERROR"}
    error = QueryErrorValue(message, extensions=extra)
    return dagger.ExecError([error], SimpleNamespace(document=None))  # type: ignore[arg-type]


class _Container:
    """Contêiner do Dagger de mentira: registra o ambiente e falha onde o teste mandar."""

    def __init__(self, log: dict[str, Any], kind: str = "") -> None:
        self.log, self.kind = log, kind

    def from_(self, image: str) -> "_Container":
        return _Container(self.log, "curl" if "curl" in image else "app")

    def with_env_variable(self, name: str, value: str) -> "_Container":
        self.log.setdefault(name, []).append(value)
        return self

    def __getattr__(self, name: str) -> Any:
        return lambda *_, **__: self

    async def sync(self) -> None:
        if self.kind in self.log.get("pull", {}):
            raise self.log["pull"][self.kind]

    async def stdout(self) -> str:
        if "hang" in self.log:
            await asyncio.sleep(60)
        if "exec" in self.log:
            raise self.log["exec"]
        return "up"


def _smoke(monkeypatch: pytest.MonkeyPatch, url: str | None = None, **log: Any) -> RunResult:
    fake = SimpleNamespace(container=lambda: _Container(log), set_secret=lambda *_: None)
    monkeypatch.setattr(containers, "dag", fake)
    runner = ContainerRunner(Path())
    result = asyncio.run(runner.smoke("ghcr.io/acme/api@sha256:1", 80, "/", url, ("u", "t")))
    _smoke.nonces = log.get("HERMES_NONCE")  # type: ignore[attr-defined]
    return result


@pytest.mark.parametrize("image", ["app", "curl"])
def test_image_that_cannot_be_pulled_is_infrastructure(
    monkeypatch: pytest.MonkeyPatch, image: str
) -> None:
    for error in (_query("sha256:1: not found"), _query("dial tcp: no such host"), _exec(1)):
        result = _smoke(monkeypatch, pull={image: error})
        assert (result.ok, result.infra) == (False, True)


@pytest.mark.parametrize(
    "error",
    [
        _exec(3, "start x (aliased as app): exit code: 3"),
        _exec(-1, "start x (aliased as app): service exited before healthcheck"),
        _exec(1, "start", 'exec: "naoexiste": executable file not found in $PATH'),
        _exec(22, "exit code: 22", "curl: (22) 404"),
        _exec(6, "exit code: 6"),
        _query("no service command has been set"),
    ],
)
def test_service_that_does_not_come_up_is_the_application(
    monkeypatch: pytest.MonkeyPatch, error: Exception
) -> None:
    result = _smoke(monkeypatch, exec=error)
    assert (result.ok, result.infra) == (False, False)
    assert result.log


def test_service_that_never_opens_the_port_is_the_application(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(containers, "SMOKE_SECONDS", 0.01)
    result = _smoke(monkeypatch, hang=True)
    assert (result.ok, result.infra) == (False, False)
    assert "porta 80" in result.log


@pytest.mark.parametrize(
    ("error", "infra"),
    [
        (_exec(6, stderr="curl: (6) Could not resolve host"), True),
        (_exec(7, stderr="curl: (7) refused"), False),
        (_exec(28, stderr="curl: (28) timeout"), False),
        (_query("failed to do request: dial tcp: i/o timeout"), True),
        (dagger.DaggerError("sessão caiu"), True),
    ],
)
def test_url_of_the_environment(
    monkeypatch: pytest.MonkeyPatch, error: Exception, infra: bool
) -> None:
    result = _smoke(monkeypatch, "https://loja.example", exec=error)
    assert (result.ok, result.infra) == (False, infra)


@pytest.mark.parametrize("url", [None, "https://loja.example"])
def test_health_never_comes_from_the_cache(
    monkeypatch: pytest.MonkeyPatch, url: str | None
) -> None:
    seen = set()
    for _ in range(2):
        assert _smoke(monkeypatch, url).ok
        seen |= set(_smoke.nonces)  # type: ignore[attr-defined]
    assert len(seen) == 2


@pytest.mark.parametrize(
    ("state", "text", "done"),
    [
        ("success", DELIVERED, True),
        ("success", "todos os jobs passaram", False),  # fila de merge, no mesmo commit
        ("failure", DELIVERED, False),
        (None, None, False),
    ],
)
def test_only_the_delivery_of_the_push_counts_as_finished(
    state: str | None, text: str | None, done: bool
) -> None:
    class Hub(FakeHub):
        def get(self, path: str) -> Any:
            found = {"context": "Hermes CI", "state": state, "description": text}
            return {"statuses": [found] if state else []}

    assert (PullRequests(Hub(), REPO).check_description("a", "Hermes CI") == DELIVERED) is done
