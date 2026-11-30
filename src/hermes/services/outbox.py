"""Caixa de saída dos avisos de uma execução (ADR 0024/0025).

Os casos de uso só **registram** avisos aqui; o envio acontece no fim, pelo entrypoint. Assim
uma falha do Teams nunca interrompe uma promoção, e caso de uso nenhum fala com a rede do
webhook. Com ``events`` vazio (notificações desligadas), nada é registrado. Para qual canal
cada aviso vai é decidido na entrega (``routing``).
"""

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

from hermes.domain.notification_routing import Routing
from hermes.domain.notifications import Notice, NoticeEvent

__all__ = ["Outbox", "Sender"]

Sender = Callable[[Mapping[str, Any]], str | None]
"""Envia a mensagem pronta; ``None`` = entregue, texto = motivo da falha."""


@dataclass
class Outbox:
    """Eventos ligados (em algum nível), os canais com webhook, o roteamento e os avisos."""

    events: frozenset[NoticeEvent] = frozenset()
    channels: Mapping[str, Sender] = field(default_factory=dict)
    routing: Routing = field(default_factory=Routing)
    notices: list[Notice] = field(default_factory=list)

    def wants(self, event: NoticeEvent) -> bool:
        """O evento está ligado? (Evita chamadas à API para montar aviso que não sai.)"""
        return event in self.events

    def add(self, notice: Notice) -> None:
        """Registra o aviso se o evento estiver ligado."""
        if self.wants(notice.event):
            self.notices.append(notice)
