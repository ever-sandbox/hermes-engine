"""Envio ao webhook do Microsoft Teams (Workflows/Power Automate), com urllib.

As URLs dos webhooks são segredo: o canal ``padrao`` vem de ``HERMES_TEAMS_WEBHOOK`` e os
canais nomeados de ``HERMES_TEAMS_CANAIS`` (JSON ``{"nome": "https://..."}``). Nenhuma URL
aparece em log, erro ou ``repr``. Notificação nunca quebra a entrega: falha vira texto de
aviso para quem chamou.
"""

import json
import os
import re
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

from hermes.domain.notification_routing import DEFAULT_CHANNEL

__all__ = [
    "CHANNELS_ENV",
    "DEFAULT_CHANNEL",
    "WEBHOOK_ENV",
    "TeamsWebhook",
    "Transport",
    "channels_from_env",
    "webhook_from_env",
]

WEBHOOK_ENV = "HERMES_TEAMS_WEBHOOK"
CHANNELS_ENV = "HERMES_TEAMS_CANAIS"
_CHANNEL_NAME = re.compile(r"^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$")
_TIMEOUT_SECONDS = 10.0
_RETRY_STATUS = frozenset({429, 500, 502, 503, 504})
_DEFAULT_WAIT = 2.0
_MAX_WAIT = 5.0

Transport = Callable[[str, bytes, float], int]
"""POST de ``body`` em ``url`` com timeout; devolve o código HTTP ou levanta ``HTTPError``."""


def _post(url: str, body: bytes, timeout: float) -> int:
    request = urllib.request.Request(  # noqa: S310 - URL https validada em webhook_from_env
        url,
        data=body,
        method="POST",
        headers={"Content-Type": "application/json", "User-Agent": "hermes-engine"},
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310
        return int(response.status)


def _wait(exc: urllib.error.HTTPError) -> float:
    """Espera antes da nova tentativa: ``Retry-After`` (segundos), limitado a poucos segundos."""
    raw = exc.headers.get("Retry-After") if exc.headers is not None else None
    try:
        seconds = float(raw) if raw else _DEFAULT_WAIT
    except ValueError:
        seconds = _DEFAULT_WAIT
    return max(0.0, min(seconds, _MAX_WAIT))


@dataclass(frozen=True)
class TeamsWebhook:
    """Webhook do Teams. ``send`` devolve ``None`` (entregue) ou o motivo da falha."""

    url: str = field(repr=False)
    transport: Transport = field(default=_post, repr=False)
    sleep: Callable[[float], None] = field(default=time.sleep, repr=False)
    timeout: float = _TIMEOUT_SECONDS

    def _attempt(self, body: bytes) -> tuple[int, str, float]:
        """Código HTTP (0 = rede), descrição sem a URL e espera sugerida."""
        try:
            status = self.transport(self.url, body, self.timeout)
        except urllib.error.HTTPError as exc:
            return exc.code, f"HTTP {exc.code}", _wait(exc)
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            reason = getattr(exc, "reason", exc)
            text = str(reason).replace(self.url, "<webhook>") or type(exc).__name__
            return 0, f"falha de rede ({text})", 0.0
        return status, f"HTTP {status}", _DEFAULT_WAIT

    def send(self, message: Mapping[str, Any]) -> str | None:
        """Envia o JSON; uma nova tentativa em 429/5xx. Nunca levanta exceção de rede."""
        body = json.dumps(message, ensure_ascii=False).encode()
        status, detail, wait = self._attempt(body)
        if status in _RETRY_STATUS:
            self.sleep(wait)
            status, detail, _ = self._attempt(body)
        if 200 <= status < 300:
            return None
        return f"webhook do Teams respondeu {detail}" if status else f"webhook do Teams: {detail}"


def webhook_from_env(env: Mapping[str, str] | None = None) -> tuple[TeamsWebhook | None, str]:
    """Webhook do ambiente e, se não houver, o motivo (sem nunca mostrar o valor)."""
    env = os.environ if env is None else env
    url = env.get(WEBHOOK_ENV, "").strip()
    if not url:
        return None, f"secret {WEBHOOK_ENV} não configurado"
    if not url.startswith("https://"):
        return None, f"{WEBHOOK_ENV} não é uma URL https"
    return TeamsWebhook(url), ""


def _named(raw: str) -> tuple[dict[str, TeamsWebhook], list[str]]:
    """Canais do JSON de ``HERMES_TEAMS_CANAIS``; entradas ruins viram aviso (sem o valor)."""
    try:
        data = json.loads(raw)
    except ValueError:
        data = None
    if not isinstance(data, dict):
        return {}, [f'⚠ {CHANNELS_ENV} não é um JSON {{"canal": "https://..."}}; canais ignorados']
    found: dict[str, TeamsWebhook] = {}
    notes: list[str] = []
    for name, url in data.items():
        if not _CHANNEL_NAME.match(str(name)):
            notes.append(f"⚠ {CHANNELS_ENV}: nome de canal inválido (use minúsculas e hífens)")
        elif not isinstance(url, str) or not url.strip().startswith("https://"):
            notes.append(f"⚠ {CHANNELS_ENV}: canal {name} não tem uma URL https; ignorado")
        else:
            found[name] = TeamsWebhook(url.strip())
    return found, notes


def channels_from_env(
    env: Mapping[str, str] | None = None,
) -> tuple[dict[str, TeamsWebhook], list[str]]:
    """Webhook de cada canal (``padrao`` + nomeados) e avisos de configuração, sem valores.

    ``HERMES_TEAMS_WEBHOOK`` é o ``padrao``; se faltar, vale um ``padrao`` do JSON.
    """
    env = os.environ if env is None else env
    raw = env.get(CHANNELS_ENV, "").strip()
    channels, notes = _named(raw) if raw else ({}, [])
    default, reason = webhook_from_env(env)
    if default is not None:
        channels[DEFAULT_CHANNEL] = default
    elif env.get(WEBHOOK_ENV, "").strip():
        notes.append(f"⚠ {reason}; canal {DEFAULT_CHANNEL} ignorado")
    return channels, notes
