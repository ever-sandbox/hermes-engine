"""Etiquetas de imagem: só a de candidata ainda não aceita pode mudar de digest."""

import asyncio
from collections.abc import Sequence
from pathlib import Path

import pytest

from hermes.adapters.containers import RunResult
from hermes.domain.overlay_images import ImageRef
from hermes.domain.registry import TagState, is_registry_failure, tag_status
from hermes.domain.release import Candidate
from hermes.services import release_tags
from hermes.services.release_tags import ImageTag, _tag_one, tag_candidate

A, B = ("sha256:" + c * 64 for c in "ab")
MISSING = (
    "HEAD request failed, falling back on GET: unexpected status code 404 Not Found\n"
    "Error: GET https://ghcr.io/v2/acme/x/manifests/rc.1: MANIFEST_UNKNOWN: manifest unknown"
)
REFUSED = 'Error: Get "https://ghcr.io/v2/": dial tcp 10.0.0.1:443: connect: connection refused'
BUSY = "unexpected status code 503 Service Unavailable"
DENIED = "Error: GET https://ghcr.io/token: DENIED: requested access to the resource is denied"


@pytest.mark.parametrize(
    ("ok", "log", "state"),
    [
        (True, f"pulling...\n{A}\n", TagState.FOUND),
        (False, MISSING, TagState.ABSENT),
        (False, REFUSED, TagState.ERROR),
        (False, BUSY, TagState.ERROR),
        (False, "429 Too Many Requests", TagState.ERROR),
        (False, "", TagState.ERROR),
        (False, "qualquer outra coisa", TagState.ERROR),
        (False, DENIED, TagState.DENIED),
    ],
)
def test_registry_answer(ok: bool, log: str, state: TagState) -> None:
    assert tag_status(ok, log).state is state


def test_only_network_and_registry_messages_are_infrastructure() -> None:
    assert is_registry_failure(REFUSED)
    assert is_registry_failure(BUSY)
    assert not is_registry_failure("alpine:versao-inexistente: not found")
    assert not is_registry_failure("failed to copy source directory: no such file or directory")


class FakeRunner:
    def __init__(self, ok: bool, log: str) -> None:
        self.answer = RunResult(ok, 0 if ok else 1, log, 0)
        self.written: list[str] = []

    async def crane(self, args: Sequence[str], ref: str, auth: object) -> RunResult:
        if args[0] == "digest":
            return self.answer
        self.written.append(args[2])
        return RunResult(True, 0, "", 0)


def _tag(runner: FakeRunner, movable: bool = False) -> str:
    item = ImageTag("loja-api", "ghcr.io/acme/loja-api", B, "rc.1", movable)
    return asyncio.run(_tag_one(runner, item, None))  # type: ignore[arg-type]


def test_registry_failure_never_writes_the_tag() -> None:
    for log in (REFUSED, BUSY, DENIED, ""):
        runner = FakeRunner(False, log)
        assert "não gravada" in _tag(runner, movable=True)
        assert runner.written == []


def test_missing_tag_is_written() -> None:
    runner = FakeRunner(False, MISSING)
    assert _tag(runner) == "rc.1 gravada em loja-api"
    assert runner.written == ["rc.1"]


def test_tag_of_accepted_candidate_or_release_is_never_moved() -> None:
    runner = FakeRunner(True, A)
    assert "não regravada" in _tag(runner)
    assert runner.written == []


def test_tag_follows_the_candidate_that_replaces_the_open_one() -> None:
    runner = FakeRunner(True, A)
    assert _tag(runner, movable=True) == "rc.1 gravada em loja-api"
    assert runner.written == ["rc.1"]


@pytest.mark.parametrize("on_main", [True, False])
def test_movable_only_while_the_manifest_is_not_on_main(
    monkeypatch: pytest.MonkeyPatch, on_main: bool
) -> None:
    items: list[ImageTag] = []
    monkeypatch.setattr(release_tags, "tag_images", lambda _r, found, _a: items.extend(found) or [])
    candidate = Candidate(
        3, "hml", "prod", "c" * 40, {"loja-api": ImageRef("ghcr.io/acme/loja-api", B)}
    )
    tag_candidate(
        Path(), candidate, None, lambda path: on_main and path.endswith("candidata-3.yaml")
    )
    assert [i.movable for i in items] == [not on_main]
