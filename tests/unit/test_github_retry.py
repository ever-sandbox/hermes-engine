"""Falha passageira de rede: leitura é repetida; escrita nunca (poderia duplicar)."""

import http.client
import io
import urllib.error
import urllib.request
from email.message import Message
from typing import Any

import pytest

from hermes.adapters.github import GitHubClient, GitHubError


def _http(code: int) -> urllib.error.HTTPError:
    return urllib.error.HTTPError("https://x", code, "erro", Message(), io.BytesIO(b""))


DROPPED = http.client.RemoteDisconnected("Remote end closed connection without response")


@pytest.fixture
def waits(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    found: list[float] = []
    monkeypatch.setattr("hermes.adapters.github.time.sleep", found.append)
    return found


def _answers(monkeypatch: pytest.MonkeyPatch, *answers: Any) -> list[str]:
    queue, methods = list(answers), []

    def urlopen(request: urllib.request.Request, timeout: float) -> Any:
        methods.append(request.get_method())
        answer = queue.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return io.BytesIO(answer)

    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    return methods


@pytest.mark.parametrize(
    "error", [DROPPED, http.client.IncompleteRead(b""), TimeoutError(), _http(502), _http(503)]
)
def test_read_survives_a_transient_failure(
    error: Exception, monkeypatch: pytest.MonkeyPatch, waits: list[float]
) -> None:
    methods = _answers(monkeypatch, error, b'{"ok": true}')
    assert GitHubClient("x").get("/a") == {"ok": True}
    assert (methods, waits) == (["GET", "GET"], [1.0])


def test_read_gives_up_with_a_clear_error(
    monkeypatch: pytest.MonkeyPatch, waits: list[float]
) -> None:
    methods = _answers(monkeypatch, DROPPED, DROPPED, DROPPED)
    with pytest.raises(GitHubError, match="Remote end closed"):
        GitHubClient("x").get("/a")
    assert (len(methods), waits) == (3, [1.0, 3.0])


@pytest.mark.parametrize("error", [DROPPED, _http(502)])
def test_write_is_never_repeated(
    error: Exception, monkeypatch: pytest.MonkeyPatch, waits: list[float]
) -> None:
    methods = _answers(monkeypatch, error)
    with pytest.raises(GitHubError):
        GitHubClient("x").call("POST", "/a", {})
    assert (methods, waits) == (["POST"], [])


def test_definitive_answers_are_not_repeated(
    monkeypatch: pytest.MonkeyPatch, waits: list[float]
) -> None:
    _answers(monkeypatch, _http(404), _http(403), _http(404))
    client = GitHubClient("x")
    assert client.get("/a") is None
    with pytest.raises(GitHubError, match="403"):
        client.get("/a")
    assert client.probe("/a") == 404
    assert waits == []
