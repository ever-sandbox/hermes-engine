"""Criação de um GitHub App pelo navegador e chamadas com a chave dele.

O retorno do GitHub chega numa página local (só ``127.0.0.1``, um ``state`` por App). As chaves
ficam em arquivos ``0600`` e nunca são impressas.
"""

import base64
import hmac
import html
import json
import os
import re
import secrets
import subprocess
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from hermes.adapters.github import GitHubClient, GitHubError

__all__ = ["AppKey", "AppStore", "AppTimeoutError", "app_client", "convert", "wait_for_code"]

_CODE = re.compile(r"[A-Za-z0-9_-]{8,100}")
_PAGE = (
    "<!doctype html><meta charset='utf-8'><h1>{name}</h1><p>{purpose}</p>"
    "<p>O nome ainda pode ser trocado na tela do GitHub. "
    "N&atilde;o altere as permiss&otilde;es.</p>"
    '<form action="{action}" method="post"><input type="hidden" name="manifest" '
    'value="{manifest}"><button>Continuar no GitHub</button></form>'
)


class AppTimeoutError(RuntimeError):
    """Ninguém confirmou a criação no navegador a tempo."""


@dataclass(frozen=True)
class AppKey:
    """Identidade gravada de um App criado."""

    app_id: int
    pem: Path


@dataclass(frozen=True)
class AppStore:
    """Pasta local (``0700``) com o ID e a chave de cada App de uma org."""

    root: Path

    def _ready(self) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        self.root.chmod(0o700)

    def load(self, key: str) -> AppKey | None:
        """App já criado, ou ``None``."""
        info, pem = self.root / f"{key}.json", self.root / f"{key}.pem"
        if not info.is_file() or not pem.is_file():
            return None
        return AppKey(int(json.loads(info.read_text(encoding="utf-8"))["id"]), pem)

    def save(self, key: str, data: Mapping[str, Any]) -> AppKey:
        """Grava a chave antes do ID; nunca sobrescreve uma chave existente."""
        self._ready()
        pem = self.root / f"{key}.pem"
        _private(pem, str(data["pem"]))
        info = {k: data[k] for k in ("id", "slug", "client_id")}
        _private(self.root / f"{key}.json", json.dumps(info))
        return AppKey(int(data["id"]), pem)


def _private(path: Path, text: str) -> None:
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as file:
        file.write(text)


def wait_for_code(
    org: str,
    make_manifest: Callable[[str], Mapping[str, Any]],
    open_url: Callable[[str], object],
    timeout: float = 900,
) -> str:
    """Abre a página local com o manifesto e devolve o código que o GitHub manda de volta."""
    state, found = secrets.token_urlsafe(32), list[str]()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_: Any) -> None:
            """O retorno traz o código: nada vai para o log."""

        def _send(self, body: str, status: int = 200) -> None:
            self.send_response(status)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Referrer-Policy", "no-referrer")
            self.end_headers()
            self.wfile.write(body.encode())

        def do_GET(self) -> None:
            url = urlparse(self.path)
            query = parse_qs(url.query)
            code = query.get("code", [""])[0]
            # Em bytes: compare_digest recusa texto não ASCII com exceção.
            given = query.get("state", [""])[0].encode()
            if url.path == "/":
                self._send(_form(org, state, make_manifest(f"{base}volta")))
            elif (
                url.path == "/volta"
                and hmac.compare_digest(given, state.encode())
                and _CODE.fullmatch(code)
            ):
                found.append(code)
                self._send("<h1>Pronto: volte ao terminal.</h1>")
            else:
                self._send("recusado", 400)

    with HTTPServer(("127.0.0.1", 0), Handler) as server:
        base = f"http://127.0.0.1:{server.server_address[1]}/"
        server.timeout = 1
        open_url(base)
        limit = time.monotonic() + timeout
        while not found:
            if time.monotonic() > limit:
                msg = "ninguém confirmou a criação do App no navegador"
                raise AppTimeoutError(msg)
            server.handle_request()
    return found[0]


def _form(org: str, state: str, data: Mapping[str, Any]) -> str:
    return _PAGE.format(
        name=html.escape(str(data["name"])),
        purpose=html.escape(str(data["description"])),
        action=f"https://github.com/organizations/{org}/settings/apps/new?state={state}",
        manifest=html.escape(json.dumps(data), quote=True),
    )


def convert(code: str) -> dict[str, Any]:
    """Troca o código (vale 1 hora, uma vez) pelo ID e pela chave do App."""
    try:
        found: dict[str, Any] = GitHubClient("").call("POST", f"/app-manifests/{code}/conversions")
    except GitHubError as error:
        # A mensagem original traz o código na URL: não vai para a tela.
        msg = f"o GitHub não devolveu a chave do App (HTTP {error.status}); crie-o de novo"
        raise GitHubError(msg, error.status) from None
    return found


def app_client(key: AppKey) -> GitHubClient:
    """Cliente autenticado como o próprio App (JWT de 9 minutos)."""
    now = int(time.time())
    claims = {"iat": now - 60, "exp": now + 540, "iss": str(key.app_id)}
    message = _b64(b'{"alg":"RS256","typ":"JWT"}') + b"." + _b64(json.dumps(claims).encode())
    command = ["openssl", "dgst", "-sha256", "-sign", str(key.pem)]
    try:
        done = subprocess.run(command, input=message, capture_output=True, check=True)  # noqa: S603
    except (OSError, subprocess.CalledProcessError) as error:
        msg = f"não foi possível assinar com a chave {key.pem} (o openssl está instalado?)"
        raise ValueError(msg) from error
    return GitHubClient((message + b"." + _b64(done.stdout)).decode())


def _b64(data: bytes) -> bytes:
    return base64.urlsafe_b64encode(data).rstrip(b"=")
