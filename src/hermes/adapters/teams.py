"""Envio ao webhook do Microsoft Teams (Workflows/Power Automate), com urllib.

A URL do webhook é segredo (secret ``HERMES_TEAMS_WEBHOOK``): nunca aparece em log, erro ou
``repr``. Notificação nunca quebra a entrega: falha vira texto de aviso para quem chamou.
"""

import json
import os
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

__all__ = ["WEBHOOK_ENV", "TeamsWebhook", "Transport", "webhook_from_env"]

WEBHOOK_ENV = "HERMES_TEAMS_WEBHOOK"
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
