"""Cliente mínimo da API REST do GitHub (urllib, sem dependências).

O token vem de ``GH_TOKEN`` ou ``GITHUB_TOKEN`` e nunca é registrado em log nem em erro.
"""

import base64
import http.client
import json
import os
import time
import urllib.error
import urllib.request
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

__all__ = ["GitHubClient", "GitHubError", "client_from_env"]

API = "https://api.github.com"
_TIMEOUT_SECONDS = 30
_PAGE_SIZE = 100
_MAX_PAGES = 100
_RETRY_WAITS = (1.0, 3.0)
_RETRY_STATUS = frozenset({502, 503, 504})
# Conexão derrubada no meio da resposta não vira URLError: vem de http.client ou do socket.
_NETWORK_ERRORS = (OSError, http.client.HTTPException)
# Limite de taxa: o GitHub recusa sem executar, então repetir é seguro até numa escrita.
_RATE_ATTEMPTS = 3
_RATE_MAX_WAIT = 120.0
_RATE_DEFAULT_WAIT = 60.0  # limite secundário sem Retry-After: a documentação pede ao menos 1 min


class GitHubError(Exception):
    """Falha de infraestrutura ao falar com o GitHub (``status``: código HTTP, se houver)."""

    def __init__(self, message: str, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status


@dataclass(frozen=True)
class GitHubClient:
    """Chamadas JSON autenticadas. ``get`` devolve ``None`` em 404."""

    token: str = field(repr=False)
    api: str = API

    def _request(self, method: str, path: str, body: Mapping[str, Any] | None) -> Any:
        if not path.startswith("/"):
            msg = f"caminho da API deve começar com '/': {path}"
            raise ValueError(msg)
        data = json.dumps(body).encode() if body is not None else None
        request = urllib.request.Request(  # noqa: S310 - URL fixa https da API
            self.api + path,
            data=data,
            method=method,
            headers={
                # Sem token só na troca do código de um App, que é pública.
                **({"Authorization": f"Bearer {self.token}"} if self.token else {}),
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
                "User-Agent": "hermes-engine",
            },
        )
        with urllib.request.urlopen(request, timeout=_TIMEOUT_SECONDS) as response:  # noqa: S310
            raw = response.read()
        return json.loads(raw) if raw else None

    def _send(self, method: str, path: str, body: Mapping[str, Any] | None) -> Any:
        """Chamada que espera e repete quando o GitHub recusa por limite de taxa.

        Espera o que o GitHub pede (``Retry-After`` ou ``x-ratelimit-reset``) até
        ``_RATE_MAX_WAIT``; se ele pede mais, desiste na hora com o erro da API.
        """
        for _ in range(_RATE_ATTEMPTS - 1):
            try:
                return self._request(method, path, body)
            except urllib.error.HTTPError as exc:
                wait = _rate_limit_wait(exc)
                if wait is None or wait > _RATE_MAX_WAIT:
                    raise
                exc.close()
            time.sleep(wait)
        return self._request(method, path, body)

    def _read(self, path: str) -> Any:
        """GET com novas tentativas em falha passageira (rede, 502-504).

        Só leitura: repetir uma escrita cuja resposta se perdeu poderia duplicá-la.
        """
        for wait in _RETRY_WAITS:
            try:
                return self._send("GET", path, None)
            except urllib.error.HTTPError as exc:
                if exc.code not in _RETRY_STATUS:
                    raise
                exc.close()
            except _NETWORK_ERRORS:
                pass
            time.sleep(wait)
        return self._send("GET", path, None)

    def call(self, method: str, path: str, body: Mapping[str, Any] | None = None) -> Any:
        """Executa a chamada; erro HTTP vira ``GitHubError`` com a mensagem da API."""
        try:
            return self._read(path) if method == "GET" else self._send(method, path, body)
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode(errors="ignore")[:300]
            msg = f"GitHub {method} {path}: HTTP {exc.code} {detail}"
            raise GitHubError(msg, exc.code) from exc
        except _NETWORK_ERRORS as exc:
            msg = f"GitHub {method} {path}: {exc}"
            raise GitHubError(msg) from exc

    def get(self, path: str) -> Any:
        """GET que trata 404 como ausência (``None``)."""
        try:
            return self._read(path)
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                return None
            msg = f"GitHub GET {path}: HTTP {exc.code}"
            raise GitHubError(msg, exc.code) from exc
        except _NETWORK_ERRORS as exc:
            msg = f"GitHub GET {path}: {exc}"
            raise GitHubError(msg) from exc

    def get_all(self, path: str) -> list[Any] | None:
        """GET paginado (``per_page=100``) de uma lista; ``None`` em 404."""
        items: list[Any] = []
        sep = "&" if "?" in path else "?"
        for page in range(1, _MAX_PAGES + 1):
            found = self.get(f"{path}{sep}per_page={_PAGE_SIZE}&page={page}")
            if found is None:
                return None if page == 1 else items
            items.extend(found)
            if len(found) < _PAGE_SIZE:
                break
        return items

    def probe(self, path: str) -> int:
        """Código HTTP de um GET, sem tratar o corpo (ex.: 204 ligado, 404 desligado)."""
        try:
            self._read(path)
        except urllib.error.HTTPError as exc:
            return exc.code
        except _NETWORK_ERRORS as exc:
            msg = f"GitHub GET {path}: {exc}"
            raise GitHubError(msg) from exc
        return 200

    def read_file(self, repo: str, path: str) -> tuple[str, str] | None:
        """Conteúdo e sha de um arquivo do branch padrão, ou ``None``."""
        found = self.get(f"/repos/{repo}/contents/{path}")
        if not isinstance(found, dict) or "content" not in found:
            return None
        return base64.b64decode(found["content"]).decode(), str(found["sha"])

    def write_file(self, repo: str, path: str, content: str, message: str) -> None:
        """Cria ou atualiza um arquivo no branch padrão."""
        current = self.read_file(repo, path)
        body: dict[str, Any] = {
            "message": message,
            "content": base64.b64encode(content.encode()).decode(),
        }
        if current is not None:
            body["sha"] = current[1]
        self.call("PUT", f"/repos/{repo}/contents/{path}", body)


def _rate_limit_wait(exc: urllib.error.HTTPError) -> float | None:
    """Segundos a esperar se a recusa é por limite de taxa; ``None`` se é outra coisa."""
    headers = exc.headers
    if headers is None or exc.code not in (403, 429):
        return None
    retry_after = headers.get("Retry-After")
    if retry_after is not None:
        try:
            return max(float(retry_after), 0.0)
        except ValueError:
            return _RATE_DEFAULT_WAIT
    if headers.get("x-ratelimit-remaining") == "0":
        try:
            return max(float(headers.get("x-ratelimit-reset", "")) - time.time(), 0.0) + 1.0
        except ValueError:
            return _RATE_DEFAULT_WAIT
    return _RATE_DEFAULT_WAIT if exc.code == 429 else None


def client_from_env(env: Mapping[str, str] | None = None) -> GitHubClient:
    """Cliente com o token do ambiente; sem token é erro explícito."""
    env = os.environ if env is None else env
    token = env.get("GH_TOKEN") or env.get("GITHUB_TOKEN")
    if not token:
        msg = "defina GH_TOKEN (local: export GH_TOKEN=$(gh auth token))."
        raise GitHubError(msg)
    return GitHubClient(token)
