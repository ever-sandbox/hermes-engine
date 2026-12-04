"""Falha passageira de rede: leitura é repetida; escrita nunca (poderia duplicar).

Limite de taxa: o GitHub recusa sem executar, então leitura e escrita esperam e repetem."""

import http.client
import io
import urllib.error
import urllib.request
from email.message import Message
from typing import Any

import pytest

from hermes.adapters.github import GitHubClient, GitHubError


def _http(code: int, **headers: str) -> urllib.error.HTTPError:
    found = Message()
    for name, value in headers.items():
        found[name.replace("_", "-")] = value
    return urllib.error.HTTPError("https://x", code, "erro", found, io.BytesIO(b""))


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


def _limited(code: int = 403, **headers: str) -> urllib.error.HTTPError:
    return _http(code, **headers)


@pytest.mark.parametrize("method", ["GET", "POST", "PUT", "PATCH", "DELETE"])
def test_rate_limit_waits_what_github_asks_even_on_a_write(
    method: str, monkeypatch: pytest.MonkeyPatch, waits: list[float]
) -> None:
    methods = _answers(monkeypatch, _limited(Retry_After="7"), b'{"ok": true}')
    assert GitHubClient("x").call(method, "/a", {}) == {"ok": True}
    assert (methods, waits) == ([method, method], [7.0])


def test_primary_limit_waits_until_the_reset(
    monkeypatch: pytest.MonkeyPatch, waits: list[float]
) -> None:
    monkeypatch.setattr("hermes.adapters.github.time.time", lambda: 1000.0)
    exhausted = _limited(x_ratelimit_remaining="0", x_ratelimit_reset="1030")
    _answers(monkeypatch, exhausted, b"[]")
    assert GitHubClient("x").get("/a") == []
    assert waits == [31.0]


@pytest.mark.parametrize(
    ("error", "wait"),
    [(_limited(429), 60.0), (_limited(429, Retry_After="amanhã"), 60.0)],
)
def test_429_without_a_usable_hint_waits_a_minute(
    error: urllib.error.HTTPError, wait: float, monkeypatch: pytest.MonkeyPatch, waits: list[float]
) -> None:
    _answers(monkeypatch, error, b"{}")
    assert GitHubClient("x").call("POST", "/a", {}) == {}
    assert waits == [wait]


def test_a_long_limit_fails_at_once(monkeypatch: pytest.MonkeyPatch, waits: list[float]) -> None:
    monkeypatch.setattr("hermes.adapters.github.time.time", lambda: 1000.0)
    _answers(monkeypatch, _limited(x_ratelimit_remaining="0", x_ratelimit_reset="4600"))
    with pytest.raises(GitHubError, match="HTTP 403"):
        GitHubClient("x").call("POST", "/a", {})
    assert waits == []


def test_the_limit_is_retried_a_bounded_number_of_times(
    monkeypatch: pytest.MonkeyPatch, waits: list[float]
) -> None:
    limited = [_limited(Retry_After="1") for _ in range(3)]
    methods = _answers(monkeypatch, *limited)
    with pytest.raises(GitHubError, match="HTTP 403"):
        GitHubClient("x").call("PUT", "/a", {})
    assert (len(methods), waits) == (3, [1.0, 1.0])


def test_a_plain_403_is_not_a_limit(monkeypatch: pytest.MonkeyPatch, waits: list[float]) -> None:
    _answers(monkeypatch, _http(403, x_ratelimit_remaining="12"))
    with pytest.raises(GitHubError, match="HTTP 403"):
        GitHubClient("x").call("POST", "/a", {})
    assert waits == []
