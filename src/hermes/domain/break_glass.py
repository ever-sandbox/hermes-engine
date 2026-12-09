"""Quebra-vidro (ADR 0036, seção 6): o time de emergência passa por cima do ruleset quando o
próprio Hermes não responde, e cada uso vira uma issue de pós-mortem.

Puro: recebe o que foi lido do GitHub (commit, PR, estado do ``Hermes CI`` no head do PR) e
decide se o commit entrou pelo quebra-vidro, o título e o corpo da issue e o bypass do ruleset.
"""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

__all__ = [
    "LABEL",
    "POSTMORTEM_HOURS",
    "RESTORE_HOURS",
    "Entry",
    "bypass_actor",
    "bypass_reason",
    "issue_body",
    "issue_title",
    "marker",
]

LABEL = "hermes:quebra-vidro"
"""Etiqueta das issues de pós-mortem (o portal lista por ela)."""
RESTORE_HOURS = 4
"""Prazo para a branch padrão voltar ao normal (PR com ``Hermes CI`` verde)."""
POSTMORTEM_HOURS = 48
"""Prazo para o pós-mortem preenchido."""
_GREEN = "success"
_MAX_TITLE = 80


@dataclass(frozen=True)
class Entry:
    """Um commit que entrou na branch padrão e o que se sabe de como ele entrou."""

    sha: str
    subject: str
    pr: int | None
    """PR cujo merge gerou o commit; ``None`` = push direto."""
    head_state: str | None
    """Estado do ``Hermes CI`` no head do PR (``None`` = nenhum)."""
    actor: str
    """Quem fez o merge (ou o push): a issue fica com essa pessoa."""


def bypass_reason(entry: Entry) -> str | None:
    """Por que o commit é quebra-vidro; ``None`` se entrou pelo caminho normal."""
    if entry.pr is None:
        return "entrou sem PR (push direto na branch padrão)"
    if entry.head_state == _GREEN:
        return None
    state = entry.head_state or "ausente"
    return f"o PR #{entry.pr} entrou com o Hermes CI {state} no último commit"


def marker(sha: str) -> str:
    """Comentário invisível que torna a issue única por commit (idempotência)."""
    return f"<!-- hermes:quebra-vidro {sha} -->"


def issue_title(entry: Entry) -> str:
    """``quebra-vidro: <sha7> <título do commit>``."""
    subject = " ".join(entry.subject.split())
    if len(subject) > _MAX_TITLE:
        subject = subject[: _MAX_TITLE - 1] + "…"
    return f"quebra-vidro: {entry.sha[:7]} {subject}".rstrip()


def _when(at: datetime, hours: int) -> str:
    return (at + timedelta(hours=hours)).astimezone(UTC).strftime("%Y-%m-%d %H:%M UTC")


def issue_body(entry: Entry, at: datetime, run_url: str | None) -> str:
    """Corpo da issue: o que se sabe e o roteiro do pós-mortem (pt-BR)."""
    reason = bypass_reason(entry) or "entrou sem o Hermes CI verde"
    pr = f"#{entry.pr}" if entry.pr is not None else "nenhum (push direto)"
    run = f"\n- **Execução que detectou:** {run_url}" if run_url else ""
    return f"""{marker(entry.sha)}
O commit `{entry.sha[:7]}` entrou na branch padrão **sem passar pelo Hermes**: {reason}.
Isso só acontece pelo **quebra-vidro** (bypass do ruleset, ADR 0036). Ele existe para quando o
próprio Hermes não responde, e cada uso precisa de um pós-mortem.

- **Commit:** {entry.sha}
- **PR:** {pr}
- **Quem fez o merge/push:** @{entry.actor}{run}

## Prazos

- [ ] **Voltar ao normal até {_when(at, RESTORE_HOURS)}** ({RESTORE_HOURS} horas): o próximo
  PR entra com o `Hermes CI` verde, sem bypass.
- [ ] **Pós-mortem preenchido até {_when(at, POSTMORTEM_HOURS)}** ({POSTMORTEM_HOURS} horas):
  responda às perguntas abaixo nesta issue e feche-a.

## Pós-mortem

### O que aconteceu?

<!-- O que precisava entrar e por que não podia esperar. -->

### Por que o Hermes não serviu?

<!-- O que falhou no Hermes (link da execução, mensagem de erro). Era mesmo o Hermes? -->

### O que foi feito?

<!-- O que entrou sem o Hermes, quem aprovou e como foi conferido. -->

### O que muda para não precisar de novo?

<!-- Issue no engine, ajuste de configuração, alerta. -->
"""


def bypass_actor(team_id: int) -> dict[str, Any]:
    """Time de emergência no ``bypass_actors`` do ruleset da branch padrão."""
    return {"actor_id": team_id, "actor_type": "Team", "bypass_mode": "always"}
