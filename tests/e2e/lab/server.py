"""Porta de saída única dos processos do Hermes: um proxy HTTPS que só conhece o laboratório.

O CLI recebe ``HTTPS_PROXY`` e ``SSL_CERT_FILE`` (variáveis do Python/OpenSSL, não do Hermes): o
código que roda é o de produção, com a URL de produção. ``api.github.com`` e o webhook do Teams
são respondidos aqui; qualquer outro endereço é recusado e anotado em ``refused``, o que prova que
nada saiu para a rede.
"""

import json
import socket
import socketserver
import ssl
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from tests.e2e.lab.api import Api
from tests.e2e.lab.pki import Authority

GITHUB, TEAMS = "api.github.com", "teams.acme.example"
_DAGGER_CHECK = "CONNECT registry.dagger.io:443"  # o CLI do Dagger procura versão nova
Observer = Callable[[str, str], bool]
"""(método, rota) de uma escrita; ``True`` derruba a conexão sem responder."""


@dataclass
class Gateway:
    """O proxy e o que ele viu."""

    authority: Authority
    api: Api | None = None
    refused: list[str] = field(default_factory=list)
    cards: list[dict[str, Any]] = field(default_factory=list)
    before_write: Observer | None = None
    after_write: Observer | None = None
    writes: list[str] = field(default_factory=list)
    _server: socketserver.ThreadingTCPServer | None = None
    _contexts: dict[str, ssl.SSLContext] = field(default_factory=dict)

    def start(self) -> None:
        for host in (GITHUB, TEAMS):
            cert, key = self.authority.server(host)
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            context.load_cert_chain(cert, key)
            self._contexts[host] = context
        gateway = self

        class Handler(socketserver.StreamRequestHandler):
            def handle(self) -> None:
                gateway.connection(self.connection, self.rfile, self.wfile)

        class Server(socketserver.ThreadingTCPServer):
            daemon_threads = True
            allow_reuse_address = True

        self._server = Server(("127.0.0.1", 0), Handler)
        threading.Thread(target=self._server.serve_forever, daemon=True).start()

    def stop(self) -> None:
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()

    def leaks(self) -> list[str]:
        """Destinos que o Hermes tentou alcançar fora do laboratório (todos recusados)."""
        return [r for r in self.refused if r != _DAGGER_CHECK]

    def env(self) -> dict[str, str]:
        """Variáveis que põem um processo atrás deste proxy."""
        assert self._server is not None
        proxy = f"http://127.0.0.1:{self._server.server_address[1]}"
        local = "127.0.0.1,localhost"
        names = ("HTTPS_PROXY", "https_proxy")
        found = {**dict.fromkeys(names, proxy), "NO_PROXY": local, "no_proxy": local}
        return found | {"SSL_CERT_FILE": str(self.authority.ca)}

    def connection(self, raw: socket.socket, rfile: Any, wfile: Any) -> None:
        line = rfile.readline().decode(errors="replace").split()
        while rfile.readline().strip():
            pass
        host = line[1].rsplit(":", 1)[0] if len(line) > 1 else "?"
        context = self._contexts.get(host)
        if not line or line[0] != "CONNECT" or context is None:
            self.refused.append(" ".join(line[:2]))
            wfile.write(b"HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\n\r\n")
            return
        wfile.write(b"HTTP/1.1 200 OK\r\n\r\n")
        wfile.flush()
        try:
            with context.wrap_socket(raw, server_side=True) as tls:
                self._serve(host, tls)
        except OSError:
            return  # cliente morto no meio: é o que alguns cenários fazem

    def _serve(self, host: str, tls: ssl.SSLSocket) -> None:
        stream = tls.makefile("rb")
        method, target, _ = stream.readline().decode().split(" ", 2)
        headers: dict[str, str] = {}
        while text := stream.readline().decode().strip():
            name, _, value = text.partition(":")
            headers[name.lower()] = value.strip()
        data = stream.read(int(headers.get("content-length", 0)))
        body = json.loads(data) if data else {}
        if host == TEAMS:
            self.cards.append(body)
            return self._reply(tls, 200, {})
        return self._github(tls, method, target, headers.get("authorization", ""), body)

    def _github(self, tls: ssl.SSLSocket, method: str, target: str, auth: str, body: Any) -> None:
        assert self.api is not None
        writing = method != "GET" and not _is_query(target, body)
        if writing:
            self.writes.append(f"{method} {target}")
            if self.before_write is not None and self.before_write(method, target):
                return
        code, found = self.api.handle(method, target, auth.removeprefix("Bearer "), body)
        if writing and self.after_write is not None and self.after_write(method, target):
            return
        self._reply(tls, code, found)

    @staticmethod
    def _reply(tls: ssl.SSLSocket, code: int, found: Any) -> None:
        raw = b"" if found is None else json.dumps(found).encode()
        code = 204 if found is None and code == 200 else code
        head = f"HTTP/1.1 {code} X\r\nContent-Type: application/json\r\n"
        head += f"Content-Length: {len(raw)}\r\nConnection: close\r\n\r\n"
        tls.sendall(head.encode() + raw)


def _is_query(target: str, body: Any) -> bool:
    return target == "/graphql" and "mutation" not in str(body.get("query", ""))
