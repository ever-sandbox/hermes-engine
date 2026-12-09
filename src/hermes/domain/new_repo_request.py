"""Pedido de repositório por issue (ADR 0038, §3): ler o pedido e o comando do comentário.

Regras puras, sem GitHub: o pedido é o primeiro bloco ```json do corpo da issue; quem pediu é o
autor da issue (nunca o campo ``pedido_por`` do corpo, que qualquer um escreve); o comando é a
primeira linha do comentário (``/aprovar`` ou ``/recusar <motivo>``).
"""

import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

__all__ = [
    "APPROVED",
    "CREATING",
    "INVALID",
    "LABEL",
    "LABELS",
    "READY",
    "REFUSED",
    "STATE_LABELS",
    "TITLE_PREFIX",
    "Command",
    "RequestError",
    "admin_teams",
    "is_admin_login",
    "is_request",
    "labels_of",
    "parse_command",
    "request_data",
]

LABEL = "hermes-novo-repo"
TITLE_PREFIX = "hermes: criar "
APPROVED, CREATING, READY, REFUSED, INVALID = (
    "aprovado",
    "criando",
    "pronto",
    "recusado",
    "invalido",
)
STATE_LABELS = (APPROVED, CREATING, READY, REFUSED, INVALID)
LABELS: Mapping[str, tuple[str, str]] = {
    LABEL: ("1d76db", "Pedido de repositório novo pelo Hermes (ADR 0038)"),
    APPROVED: ("0e8a16", "Pedido aceito por um admin da plataforma"),
    CREATING: ("fbca04", "O Hermes está criando o repositório"),
    READY: ("0e8a16", "Repositório criado; falta o merge do PR de governança"),
    REFUSED: ("b60205", "Pedido recusado por um admin da plataforma"),
    INVALID: ("d93f0b", "Pedido que não segue o contrato; corrija o corpo da issue"),
}
"""Etiquetas do fluxo: nome -> (cor, descrição). O ``hermes setup org`` as cria no ``.github``."""

_JSON_BLOCK = re.compile(r"```json[ \t]*\r?\n(.*?)\r?\n```", re.DOTALL)
_COMMAND = re.compile(r"^/(aprovar|recusar)\b[ \t]*(.*)$")


class RequestError(ValueError):
    """Corpo da issue sem um pedido legível."""


@dataclass(frozen=True)
class Command:
    """Comando de um comentário: ``aprovar`` ou ``recusar`` (com o motivo)."""

    name: str
    reason: str = ""


def labels_of(issue: Mapping[str, Any]) -> set[str]:
    """Nomes das etiquetas da issue."""
    return {str(label.get("name", "")) for label in issue.get("labels") or []}


def is_request(issue: Mapping[str, Any]) -> bool:
    """A issue é um pedido? Etiqueta ``hermes-novo-repo`` ou título ``hermes: criar <nome>``.

    O título basta porque quem não tem triagem no ``.github`` não consegue pôr etiqueta ao abrir
    a issue; o workflow a põe."""
    if issue.get("pull_request") is not None:
        return False
    title = str(issue.get("title") or "")
    return LABEL in labels_of(issue) or title.startswith(TITLE_PREFIX)


def request_data(body: str | None, author: str) -> dict[str, Any]:
    """O pedido do primeiro bloco ```json do corpo, com ``pedido_por`` = autor da issue."""
    found = _JSON_BLOCK.search(body or "")
    if found is None:
        msg = "o corpo da issue não tem um bloco ```json com o pedido"
        raise RequestError(msg)
    try:
        data = json.loads(found.group(1))
    except json.JSONDecodeError as exc:
        msg = f"o bloco ```json não é JSON válido: {exc.msg} (linha {exc.lineno})"
        raise RequestError(msg) from exc
    if not isinstance(data, dict):
        msg = "o bloco ```json precisa ser um objeto"
        raise RequestError(msg)
    return {**data, "pedido_por": author}


def parse_command(body: str | None) -> Command | None:
    """Comando da primeira linha do comentário; ``None`` se não for um comando do pedido."""
    first = (body or "").strip().splitlines()[:1]
    found = _COMMAND.match(first[0].strip()) if first else None
    if found is None:
        return None
    return Command(found.group(1), found.group(2).strip())


def is_admin_login(entries: Sequence[str], login: str) -> bool:
    """O login está na lista por nome (sem diferenciar maiúsculas)?"""
    return login.casefold() in {e.casefold() for e in entries if "*" not in e}


def admin_teams(entries: Sequence[str]) -> list[tuple[str, str]]:
    """Times ``<org>*<time>`` da lista, como (org, time)."""
    return [(e.split("*", 1)[0], e.split("*", 1)[1]) for e in entries if "*" in e]
