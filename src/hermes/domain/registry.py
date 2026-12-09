"""O que o registry respondeu sobre uma etiqueta: existe, não existe, recusou ou falhou.

Falha do registry não é "etiqueta não existe": quem trata como ausência regrava uma etiqueta
que já apontava para outro digest, ou reconstrói uma imagem publicada.
"""

import re
from dataclasses import dataclass
from enum import StrEnum

__all__ = ["TagState", "TagStatus", "default_registry", "is_registry_failure", "tag_status"]


def default_registry(owner: str | None) -> str | None:
    """Registry padrão da org: ``ghcr.io/<dono do repositório>`` (o GHCR só aceita minúsculas).

    Vale quando nem a variable ``HERMES_REGISTRY`` nem o ``registry`` do ``hermes-org.yml`` dizem
    outro prefixo; assim uma org nova publica no próprio GHCR sem nenhum nome fixo no engine."""
    owner = (owner or "").strip().lower()
    return f"ghcr.io/{owner}" if owner else None


class TagState(StrEnum):
    """Resposta do registry à consulta de uma etiqueta."""

    FOUND = "found"
    ABSENT = "absent"
    DENIED = "denied"
    """Sem acesso. O GHCR também responde assim para um pacote que ainda não existe."""
    ERROR = "error"


@dataclass(frozen=True)
class TagStatus:
    """Estado da etiqueta e, se ela existe, o digest."""

    state: TagState
    digest: str = ""


_ABSENT = re.compile(r"MANIFEST_UNKNOWN|NAME_UNKNOWN|\b404 Not Found\b", re.I)
_DENIED = re.compile(r"\b(DENIED|UNAUTHORIZED|401 Unauthorized|403 Forbidden)\b")
# Mensagens reais do BuildKit, do Dagger e do crane quando a rede ou o registry falham.
_FAILURE = re.compile(
    r"failed to do request|dial tcp|i/o timeout|TLS handshake|connection (refused|reset)|"
    r"no such host|context deadline exceeded|unexpected EOF|toomanyrequests|"
    r"\b(429 Too Many Requests|50[0234] [A-Z][a-z]+)",
    re.I,
)


def tag_status(ok: bool, log: str) -> TagStatus:
    """Resultado de ``crane digest <imagem>:<tag>``."""
    last = (log.strip().splitlines() or [""])[-1].strip()
    if ok and last.startswith("sha256:"):
        return TagStatus(TagState.FOUND, last)
    if _FAILURE.search(log) and not _ABSENT.search(log):
        return TagStatus(TagState.ERROR)
    if _ABSENT.search(log):
        return TagStatus(TagState.ABSENT)
    return TagStatus(TagState.DENIED if _DENIED.search(log) else TagState.ERROR)


def is_registry_failure(log: str) -> bool:
    """A mensagem é de rede ou registry fora do ar (e não de imagem ou arquivo inexistente)?"""
    return bool(_FAILURE.search(log))
