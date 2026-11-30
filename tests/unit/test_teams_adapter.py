"""Adapter do webhook do Teams com HTTP falso: sucesso, retry, erro vira aviso, URL nunca vaza."""

import io
import json
import threading
import urllib.error
from collections.abc import Iterator
from email.message import Message
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, ClassVar

import pytest

from hermes.adapters.teams import TeamsWebhook, webhook_from_env
from hermes.entrypoints.cli import main

URL = "https://acme.example/webhook/segredo-123"
MESSAGE = {"type": "message", "attachments": []}


def _http_error(code: int, retry_after: str | None = None) -> urllib.error.HTTPError:
    headers = Message()
    if retry_after is not None:
        headers["Retry-After"] = retry_after
    return urllib.error.HTTPError(URL, code, "erro", headers, io.BytesIO(b""))


class FakeTransport:
    """Responde, em ordem, um código HTTP ou levanta a exceção dada."""

    def __init__(self, *answers: int | Exception) -> None:
        self.answers = list(answers)
        self.calls: list[tuple[str, bytes, float]] = []

    def __call__(self, url: str, body: bytes, timeout: float) -> int:
        self.calls.append((url, body, timeout))
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer


def _webhook(transport: FakeTransport, waits: list[float]) -> TeamsWebhook:
    return TeamsWebhook(URL, transport=transport, sleep=waits.append)


def test_success_posts_json_once_with_short_timeout() -> None:
    transport, waits = FakeTransport(202), []
    assert _webhook(transport, waits).send(MESSAGE) is None
    url, body, timeout = transport.calls[0]
    assert (url, json.loads(body), waits) == (URL, MESSAGE, [])
    assert timeout <= 10


def test_429_is_retried_once_honoring_retry_after() -> None:
    transport, waits = FakeTransport(_http_error(429, "1"), 200), []
    assert _webhook(transport, waits).send(MESSAGE) is None
    assert len(transport.calls) == 2
    assert waits == [1.0]


def test_retry_after_is_capped() -> None:
    transport, waits = FakeTransport(_http_error(503, "600"), 200), []
    assert _webhook(transport, waits).send(MESSAGE) is None
    assert waits == [5.0]


def test_5xx_twice_becomes_a_warning_without_the_url() -> None:
    transport = FakeTransport(_http_error(500), _http_error(502))
    message = _webhook(transport, []).send(MESSAGE)
    assert message == "webhook do Teams respondeu HTTP 502"
    assert len(transport.calls) == 2


def test_4xx_is_not_retried() -> None:
    transport = FakeTransport(_http_error(400))
    assert _webhook(transport, []).send(MESSAGE) == "webhook do Teams respondeu HTTP 400"
    assert len(transport.calls) == 1


def test_network_error_never_shows_the_url() -> None:
    transport = FakeTransport(urllib.error.URLError(f"falhou ao abrir {URL}"))
    message = _webhook(transport, []).send(MESSAGE)
    assert message is not None
    assert "segredo" not in message
    assert "<webhook>" in message
    assert "segredo" not in repr(TeamsWebhook(URL))


def test_webhook_from_env() -> None:
    assert webhook_from_env({})[0] is None
    assert webhook_from_env({"HERMES_TEAMS_WEBHOOK": "  "})[0] is None
    webhook, reason = webhook_from_env({"HERMES_TEAMS_WEBHOOK": URL})
    assert webhook is not None
    assert reason == ""


class _Handler(BaseHTTPRequestHandler):
    statuses: ClassVar[list[int]] = []
    bodies: ClassVar[list[Any]] = []

    def do_POST(self) -> None:
        length = int(self.headers["Content-Length"])
        type(self).bodies.append(json.loads(self.rfile.read(length)))
        self.send_response(type(self).statuses.pop(0))
        self.end_headers()

    def log_message(self, *args: Any) -> None:
        return None


@pytest.fixture
def server() -> Iterator[str]:
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}/hook"
    httpd.shutdown()


def test_real_http_429_then_202(server: str) -> None:
    _Handler.statuses, _Handler.bodies = [429, 202], []
    webhook = TeamsWebhook(server, sleep=lambda _s: None)
    assert webhook.send(MESSAGE) is None
    assert _Handler.bodies == [MESSAGE, MESSAGE]


def test_cli_test_without_secret_is_config_error(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("HERMES_TEAMS_WEBHOOK", raising=False)
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    assert main(["notificar", "teste"]) == 2
    assert "HERMES_TEAMS_WEBHOOK" in capsys.readouterr().err


def test_cli_test_sends_sample_card(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    sent: list[Any] = []

    class Response:
        status = 202

        def __enter__(self) -> "Response":
            return self

        def __exit__(self, *args: object) -> None:
            return None

    def urlopen(request: Any, timeout: float) -> Response:
        sent.append(json.loads(request.data))
        return Response()

    monkeypatch.setenv("HERMES_TEAMS_WEBHOOK", URL)
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    monkeypatch.setattr("urllib.request.urlopen", urlopen)
    assert main(["notificar", "teste", "--repositorio", "acme/loja"]) == 0
    out = capsys.readouterr()
    assert "enviado ao Teams" in out.out
    assert "segredo" not in out.out + out.err
    facts = sent[0]["attachments"][0]["content"]["body"][2]["facts"]
    assert facts[0] == {"title": "Repositório", "value": "acme/loja"}


def test_cli_test_failure_is_infra_error(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def urlopen(request: Any, timeout: float) -> Any:
        raise _http_error(404)

    monkeypatch.setenv("HERMES_TEAMS_WEBHOOK", URL)
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    monkeypatch.setattr("urllib.request.urlopen", urlopen)
    assert main(["notificar", "teste"]) == 4
    out = capsys.readouterr()
    assert "HTTP 404" in out.err
    assert "segredo" not in out.out + out.err
