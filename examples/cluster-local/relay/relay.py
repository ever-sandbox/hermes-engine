"""Relay do cluster local: Argo CD Notifications (webhook) -> GitHub Deployment + estado.

Para quem tem um token, mas não uma GitHub App do CD: o serviço ``github`` do Argo CD
Notifications só aceita App. O Notifications chama este relay por webhook; o relay cria o
Deployment no repositório (``ref`` = commit sincronizado, ``environment`` = ``<env>/<target>``,
``required_contexts: []``, ``auto_merge: false``) e posta o estado (ADR 0031).

Só biblioteca padrão. O token vem do arquivo do Secret montado (``TOKEN_FILE``) e nunca vai
para o log. Só os repositórios de ``ALLOW`` (``dono/repo`` separados por espaço) são aceitos;
lista vazia recusa tudo. Existe só para o kind/demonstração: numa org, use a App do CD.
"""

import json
import os
import re
import sys
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any

API = os.environ.get("GITHUB_API", "https://api.github.com").rstrip("/")
TOKEN_FILE = os.environ.get("TOKEN_FILE", "/segredo/token")
ALLOW = frozenset(os.environ.get("ALLOW", "").split())
PORT = int(os.environ.get("PORT", "8080"))
STATES = frozenset({"success", "failure", "error", "in_progress", "pending"})
_REPO = re.compile(r"github\.com[:/]([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+?)(?:\.git)?/?$")
_ENV = re.compile(r"^[a-z0-9][a-z0-9-]*/[A-Za-z0-9][A-Za-z0-9._-]*$")
_SHA = re.compile(r"^[0-9a-f]{40}$")
_MAX_BODY = 64 * 1024


class RejectedError(ValueError):
    """Pedido fora do formato ou de repositório não permitido."""


def _token() -> str:
    return Path(TOKEN_FILE).read_text(encoding="utf-8").strip()


def _github(method: str, path: str, body: dict[str, Any]) -> dict[str, Any]:
    request = urllib.request.Request(  # noqa: S310 (URL fixa da API, https por padrão)
        API + path,
        data=json.dumps(body).encode(),
        method=method,
        headers={
            "Authorization": f"Bearer {_token()}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "hermes-cd-relay",
        },
    )
    with urllib.request.urlopen(request, timeout=20) as response:  # noqa: S310
        return json.load(response)


def parse(event: dict[str, Any]) -> tuple[str, str, str, str, str, str]:
    """(repo, commit, environment, estado, descrição, log) do evento, ou ``RejectedError``."""
    match = _REPO.search(str(event.get("repoURL", "")))
    if match is None:
        raise RejectedError("repoURL não é do GitHub")
    repo = f"{match[1]}/{match[2]}"
    if repo not in ALLOW:
        raise RejectedError(f"repositório fora da lista: {repo}")
    revision = str(event.get("revision", ""))
    if not _SHA.match(revision):
        raise RejectedError("revision precisa ser o commit completo (40 hex)")
    environment = str(event.get("environment", ""))
    if not _ENV.match(environment):
        raise RejectedError(f"environment fora do formato <env>/<target>: {environment!r}")
    state = str(event.get("state", ""))
    if state not in STATES:
        raise RejectedError(f"estado inválido: {state!r}")
    description = str(event.get("description") or "")[:140]
    return repo, revision, environment, state, description, str(event.get("logURL") or "")


def relay(event: dict[str, Any]) -> str:
    """Cria o Deployment e posta o estado; devolve a linha do log."""
    repo, revision, environment, state, description, log_url = parse(event)
    deployment = _github(
        "POST",
        f"/repos/{repo}/deployments",
        {
            "ref": revision,
            "environment": environment,
            "auto_merge": False,
            "required_contexts": [],
            "transient_environment": False,
            "description": description,
        },
    )
    status = _github(
        "POST",
        f"/repos/{repo}/deployments/{deployment['id']}/statuses",
        {"state": state, "log_url": log_url, "description": description},
    )
    return (
        f"{repo} {environment} {revision[:7]} {state} "
        f"deployment={deployment['id']} status={status['id']}"
    )


class Handler(BaseHTTPRequestHandler):
    """``GET /``: saúde. ``POST /``: evento do Notifications."""

    def do_GET(self) -> None:
        self._answer(200, b"ok")

    def do_POST(self) -> None:
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if size <= 0 or size > _MAX_BODY:
                raise RejectedError("corpo vazio ou grande demais")
            event = json.loads(self.rfile.read(size))
            if not isinstance(event, dict):
                raise RejectedError("o corpo precisa ser um objeto JSON")
            print(relay(event), flush=True)
            self._answer(201, b"criado")
        except urllib.error.HTTPError as exc:
            print(f"erro do GitHub {exc.code}: {exc.read()[:300]!r}", file=sys.stderr, flush=True)
            self._answer(502, b"erro do GitHub")
        except (RejectedError, ValueError, KeyError) as exc:
            print(f"recusado: {exc}", file=sys.stderr, flush=True)
            self._answer(400, b"recusado")
        except (OSError, urllib.error.URLError) as exc:
            print(f"erro: {type(exc).__name__}", file=sys.stderr, flush=True)
            self._answer(502, b"erro")

    def _answer(self, code: int, body: bytes) -> None:
        self.send_response(code)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: Any) -> None:
        """Sem log de acesso (só as linhas do relay)."""


if __name__ == "__main__":
    if not ALLOW:
        print("aviso: ALLOW vazio, todo pedido será recusado", file=sys.stderr, flush=True)
    HTTPServer(("", PORT), Handler).serve_forever()
