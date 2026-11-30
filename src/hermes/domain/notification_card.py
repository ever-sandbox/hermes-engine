"""Adaptive Card (1.4) de um aviso do Hermes, no envelope que o webhook do Teams aceita.

O webhook do Teams (Workflows/Power Automate) recebe ``{"type": "message", "attachments":
[{"contentType": "application/vnd.microsoft.card.adaptive", "content": <card>}]}``. O card
segue a identidade do Hermes (``Brand``): ícone, "Hermes · título", organização e rodapé.
"""

from typing import Any

from hermes.domain.branding import Brand
from hermes.domain.notifications import Notice, NoticeEvent

__all__ = ["CARD_CONTENT_TYPE", "adaptive_card", "teams_message"]

CARD_CONTENT_TYPE = "application/vnd.microsoft.card.adaptive"
_SCHEMA = "http://adaptivecards.io/schemas/adaptive-card.json"
_MAX_ACTIONS = 5

_COLOR = {
    NoticeEvent.APPROVAL_PENDING: "warning",
    NoticeEvent.PROMOTED: "good",
    NoticeEvent.FAILURE: "attention",
    NoticeEvent.HOTFIX: "warning",
    NoticeEvent.ROLLBACK: "attention",
    NoticeEvent.RELEASE: "good",
}

Json = dict[str, Any]


def _text(text: str, **style: Any) -> Json:
    return {"type": "TextBlock", "text": text, "wrap": True, **style}


def _header(brand: Brand, notice: Notice) -> Json:
    title = _text(
        f"Hermes · {notice.title}", weight="Bolder", size="Medium", color=_COLOR[notice.event]
    )
    sub = _text(brand.org or "Hermes", isSubtle=True, spacing="None", size="Small")
    columns: list[Json] = []
    if brand.icon:
        image = {"type": "Image", "url": brand.icon, "size": "Small", "altText": "Hermes"}
        columns.append({"type": "Column", "width": "auto", "items": [image]})
    columns.append({"type": "Column", "width": "stretch", "items": [title, sub]})
    return {"type": "ColumnSet", "columns": columns}


def _footer(brand: Brand, notice: Notice) -> Json:
    parts = [f"Hermes {brand.version}".strip(), f"evento: {notice.event}"]
    return _text(" · ".join(parts), isSubtle=True, size="Small", spacing="Medium")


def _actions(brand: Brand, notice: Notice) -> list[Json]:
    links = list(notice.shown_links())
    if brand.run_url:
        links.append(("Ver execução", brand.run_url))
    if brand.docs:
        links.append(("Documentação", brand.docs))
    return [
        {"type": "Action.OpenUrl", "title": label, "url": url}
        for label, url in links[:_MAX_ACTIONS]
    ]


def adaptive_card(brand: Brand, notice: Notice, repo: str) -> Json:
    """Card com título, texto, fatos (repositório primeiro) e botões."""
    facts = [{"title": "Repositório", "value": repo}] if repo else []
    facts += [{"title": label, "value": value} for label, value in notice.shown_facts()]
    body: list[Json] = [_header(brand, notice)]
    if notice.text:
        body.append(_text(notice.text))
    if facts:
        body.append({"type": "FactSet", "facts": facts})
    body.append(_footer(brand, notice))
    card: Json = {
        "type": "AdaptiveCard",
        "$schema": _SCHEMA,
        "version": "1.4",
        "body": body,
        "msteams": {"width": "Full"},
    }
    actions = _actions(brand, notice)
    if actions:
        card["actions"] = actions
    return card


def teams_message(card: Json) -> Json:
    """Envelope ``message`` com o card como anexo."""
    return {
        "type": "message",
        "attachments": [{"contentType": CARD_CONTENT_TYPE, "contentUrl": None, "content": card}],
    }
