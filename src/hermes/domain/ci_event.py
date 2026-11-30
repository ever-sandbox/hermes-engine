"""Fatos do evento de CI e veredito do check agregado.

O contexto (PR, merge queue, push, agendado) vem só do evento do GitHub, nunca de flag ou
config. Assim um PR não consegue se passar por execução confiável.
"""

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

__all__ = ["EventFacts", "facts_from_event", "needs_verdict", "queue_pr_number"]

_ZERO_SHA = "0" * 40
_QUEUE_REF = re.compile(r"/pr-(\d+)-[0-9a-f]{40}$")
"""Branch da fila de merge: ``refs/heads/gh-readonly-queue/<base>/pr-<N>-<sha>``."""


def queue_pr_number(head_ref: str | None) -> int | None:
    """Número do PR que a fila de merge está testando (a fila entra um PR por vez)."""
    match = _QUEUE_REF.search(head_ref or "")
    return int(match.group(1)) if match else None


@dataclass(frozen=True)
class EventFacts:
    """O que o Hermes precisa saber do evento: tipo, commit avaliado e base de comparação."""

    event: str
    head_sha: str
    base_sha: str | None
    pr_number: int | None = None
    trusted: bool = False
    """Só push no branch padrão é confiável (pode publicar imagem e abrir promoção)."""
    pr_title: str | None = None
    pr_branch: str | None = None
    pr_author: str | None = None


def facts_from_event(event_name: str, payload: Mapping[str, Any], github_sha: str) -> EventFacts:
    """Extrai head/base do payload. Sem base (agendado, dispatch, 1º push) = execução completa."""
    if event_name in {"pull_request", "pull_request_review"}:
        pr = payload["pull_request"]
        return EventFacts(
            "pull_request",
            pr["head"]["sha"],
            pr["base"]["sha"],
            int(pr["number"]),
            pr_title=pr.get("title"),
            pr_branch=pr["head"].get("ref"),
            pr_author=(pr.get("user") or {}).get("login"),
        )
    if event_name == "merge_group":
        group = payload["merge_group"]
        number = queue_pr_number(group.get("head_ref"))
        return EventFacts(event_name, group["head_sha"], group["base_sha"], number)
    if event_name == "push":
        before = payload.get("before")
        base = before if before and before != _ZERO_SHA else None
        default = payload.get("repository", {}).get("default_branch")
        trusted = bool(default) and payload.get("ref") == f"refs/heads/{default}"
        return EventFacts(event_name, github_sha, base, trusted=trusted)
    mapped = "dispatch" if event_name == "workflow_dispatch" else event_name
    return EventFacts(mapped, github_sha, None)


def needs_verdict(needs: Mapping[str, Any]) -> list[str]:
    """Jobs que não terminaram com ``success``. Vazio = aprovado; pulado conta como falha."""
    if not needs:
        return ["nenhum job exigido: configuração inválida"]
    return sorted(
        f"{name}: {job.get('result')}"
        for name, job in needs.items()
        if job.get("result") != "success"
    )
