"""Auditoria do quebra-vidro (ADR 0036, seção 6), no push da branch padrão.

Para cada commit do push: achou o PR que o gerou e o ``Hermes CI`` estava verde no head dele?
Entrou pelo caminho normal. Sem PR, ou com o check vermelho, pendente ou ausente, o commit
entrou pelo bypass do ruleset: abre uma issue de pós-mortem (uma por commit, idempotente),
para quem fez o merge ou o push, e registra o aviso no Teams. Nunca muda o veredito da entrega.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from hermes.adapters.github import GitHubClient
from hermes.adapters.github_issues import Issues
from hermes.adapters.github_prs import PullRequests
from hermes.domain.break_glass import (
    LABEL,
    Entry,
    bypass_reason,
    issue_body,
    issue_title,
    marker,
)
from hermes.domain.notifications import break_glass_used
from hermes.domain.org_setup import REQUIRED_CHECK
from hermes.services.outbox import Outbox

__all__ = ["MAX_COMMITS", "AuditInput", "Audited", "PushedCommit", "audit"]

MAX_COMMITS = 20
"""Teto de commits por push (os mais recentes): squash e fila trazem um por vez."""
_LABEL_COLOR = "b60205"
_LABEL_TEXT = "Commit que entrou sem o Hermes (quebra-vidro): pós-mortem obrigatório"


@dataclass(frozen=True)
class PushedCommit:
    """Commit do push (SHA e a primeira linha da mensagem)."""

    sha: str
    subject: str


@dataclass(frozen=True)
class AuditInput:
    """O push a auditar: commits, quem empurrou, quando e a execução atual."""

    commits: Sequence[PushedCommit]
    pusher: str
    at: datetime
    run_url: str | None = None


@dataclass(frozen=True)
class Audited:
    """Commit que entrou pelo quebra-vidro e a issue dele (``created``: aberta agora)."""

    entry: Entry
    reason: str
    url: str
    created: bool


def _merged_pr(gh: GitHubClient, slug: str, sha: str) -> dict[str, Any] | None:
    """PR cujo merge gerou o commit, com ``head.sha`` e ``merged_by``."""
    pulls = gh.get_all(f"/repos/{slug}/commits/{sha}/pulls") or []
    found = next((p for p in pulls if p.get("merge_commit_sha") == sha), None)
    if found is None:
        return None
    detail = gh.get(f"/repos/{slug}/pulls/{found['number']}")
    return detail if isinstance(detail, dict) else found


def entry_for(gh: GitHubClient, slug: str, commit: PushedCommit, pusher: str) -> Entry:
    """Como o commit entrou: PR, ``Hermes CI`` no head do PR e quem fez o merge."""
    pr = _merged_pr(gh, slug, commit.sha)
    if pr is None:
        return Entry(commit.sha, commit.subject, None, None, pusher)
    head = str((pr.get("head") or {}).get("sha") or "")
    state = PullRequests(gh, slug).check_state(head, REQUIRED_CHECK) if head else None
    merger = str((pr.get("merged_by") or {}).get("login") or "") or pusher
    return Entry(commit.sha, commit.subject, int(pr["number"]), state, merger)


def _assignees(actor: str) -> list[str]:
    """Bot não recebe issue: ela abre sem responsável."""
    return [] if not actor or actor.endswith("[bot]") else [actor]


def audit(gh: GitHubClient, slug: str, data: AuditInput, outbox: Outbox) -> list[Audited]:
    """Abre a issue de pós-mortem de cada commit que entrou pelo quebra-vidro."""
    issues = Issues(gh, slug)
    found: list[Audited] = []
    labeled = False
    for commit in list(data.commits)[-MAX_COMMITS:]:
        entry = entry_for(gh, slug, commit, data.pusher)
        reason = bypass_reason(entry)
        if reason is None:
            continue
        existing = issues.find(LABEL, marker(entry.sha))
        if existing is not None:
            found.append(Audited(entry, reason, existing, created=False))
            continue
        if not labeled:
            issues.ensure_label(LABEL, _LABEL_COLOR, _LABEL_TEXT)
            labeled = True
        body = issue_body(entry, data.at, data.run_url)
        url = issues.create(issue_title(entry), body, [LABEL], _assignees(entry.actor))
        outbox.add(break_glass_used(issue_title(entry), entry.actor, reason, url))
        found.append(Audited(entry, reason, url, created=True))
    return found
