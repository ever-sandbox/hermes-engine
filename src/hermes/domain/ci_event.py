"""Fatos do evento de CI e veredito do check agregado.

O contexto (PR, merge queue, push, agendado) vem só do evento do GitHub, nunca de flag ou
config. Assim um PR não consegue se passar por execução confiável.
"""

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from hermes.domain.maintenance import is_line_ref

__all__ = [
    "DELIVERED",
    "EventFacts",
    "delivers",
    "facts_from_event",
    "head_branch",
    "needs_verdict",
    "queue_pr_number",
]

DELIVERED = "entrega concluída"
"""Descrição do status de um push que entregou até o fim. O da fila de merge, no mesmo commit, diz
outra coisa: ele não prova que o smoke do ambiente rodou."""
DELIVERY_JOBS = ("assinar", "entrega")
"""Jobs do ``ci.yml`` que só rodam em push que entrega."""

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
    pr_body: str | None = None
    default_branch: str = "main"
    line_branch: str | None = None
    """Branch ``release/...`` do push ou base do PR (ADR 0026). Não é confiança: ``trusted``
    continua falso, e só a verificação da linha autoriza publicar."""
    target_branch: str | None = None
    """Branch contra a qual o evento é avaliado: base do PR ou da fila, branch do push."""

    @property
    def targets_default(self) -> bool:
        """Avaliado contra a branch padrão: só assim (ou numa linha ligada) o ``Hermes CI`` vale."""
        return self.target_branch == self.default_branch


def _branch(ref: object) -> str | None:
    """Nome da branch de uma ref; tag (ou nada) não é branch."""
    text = str(ref or "")
    if not text or (text.startswith("refs/") and not text.startswith("refs/heads/")):
        return None
    return text.removeprefix("refs/heads/")


def _line(ref: object, default: str) -> str | None:
    branch = str(ref or "").removeprefix("refs/heads/")
    return branch if is_line_ref(branch) and branch != default else None


def head_branch(pr: Mapping[str, Any]) -> str | None:
    """Branch do PR. Em fork, ``hermes/...`` vem como ``<dono>:hermes/...``: o nome é escolha de
    quem abriu, e branch do Hermes só existe no próprio repositório. Branches comuns (inclusive
    ``hotfix/``, que tem regras próprias) seguem com o nome puro."""
    head = pr.get("head") or {}
    ref = head.get("ref")
    if not str(ref or "").startswith("hermes/") or "repo" not in head:
        return ref
    own = ((pr.get("base") or {}).get("repo") or {}).get("full_name")
    repo = head.get("repo") or {}
    if repo.get("full_name") == own:
        return ref
    owner = (repo.get("owner") or {}).get("login") or "fork"
    return f"{owner}:{ref}"


def facts_from_event(event_name: str, payload: Mapping[str, Any], github_sha: str) -> EventFacts:
    """Extrai head/base do payload. Sem base (agendado, dispatch, 1º push) = execução completa."""
    default = str(payload.get("repository", {}).get("default_branch") or "main")
    if event_name in {"pull_request", "pull_request_review"}:
        pr = payload["pull_request"]
        return EventFacts(
            "pull_request",
            pr["head"]["sha"],
            pr["base"]["sha"],
            int(pr["number"]),
            pr_title=pr.get("title"),
            pr_branch=head_branch(pr),
            pr_author=(pr.get("user") or {}).get("login"),
            pr_body=pr.get("body"),
            default_branch=default,
            line_branch=_line(pr["base"].get("ref"), default),
            target_branch=_branch(pr["base"].get("ref")),
        )
    if event_name == "merge_group":
        group = payload["merge_group"]
        number = queue_pr_number(group.get("head_ref"))
        return EventFacts(
            event_name,
            group["head_sha"],
            group["base_sha"],
            number,
            default_branch=default,
            line_branch=_line(group.get("base_ref"), default),
            target_branch=_branch(group.get("base_ref")),
        )
    if event_name == "push":
        before = payload.get("before")
        base = before if before and before != _ZERO_SHA else None
        known = payload.get("repository", {}).get("default_branch")
        ref = str(payload.get("ref") or "")
        trusted = bool(known) and ref == f"refs/heads/{known}"
        line = _line(ref, default) if ref.startswith("refs/heads/") else None
        return EventFacts(
            event_name,
            github_sha,
            base,
            trusted=trusted,
            default_branch=default,
            line_branch=line,
            target_branch=_branch(ref),
        )
    mapped = "dispatch" if event_name == "workflow_dispatch" else event_name
    branch = _branch(payload.get("ref")) if payload.get("ref") else None
    return EventFacts(mapped, github_sha, None, default_branch=default, target_branch=branch)


def delivers(facts: EventFacts, lines: bool) -> bool:
    """Este evento entrega (assina e promove)? Push na branch padrão ou, com as linhas ligadas,
    numa linha de manutenção."""
    return facts.event == "push" and (facts.trusted or (lines and facts.line_branch is not None))


def needs_verdict(needs: Mapping[str, Any], delivering: bool) -> list[str]:
    """Jobs que reprovam. Vazio = aprovado.

    Pulado conta como falha, com uma exceção: num evento que não entrega, os jobs de entrega têm
    de estar **pulados** (qualquer outro resultado reprova). Job de entrega ausente reprova.
    """
    if not needs:
        return ["nenhum job exigido: configuração inválida"]
    expected = {name: "success" for name in needs}
    expected |= {name: "success" if delivering else "skipped" for name in DELIVERY_JOBS}
    found = {name: (needs.get(name) or {}).get("result") for name in expected}
    return sorted(f"{n}: {found[n] or 'ausente'}" for n in expected if found[n] != expected[n])
