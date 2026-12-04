"""Aprovação de produção: PR que mexe em overlay de ambiente ``producao`` precisa de APPROVED
de um aprovador permitido que não seja o autor. Reavaliado a cada revisão enviada.

Em modo desenvolvimento (org, temporário), a etiqueta ``hermes:aprovado`` colocada por um
aprovador, inclusive o próprio autor, também vale. Fora dele, a etiqueta é ignorada."""

from collections.abc import Collection, Sequence

from hermes.adapters.github_prs import PullRequests
from hermes.contracts.repo_config import HermesRepoConfig
from hermes.domain.findings import Finding, FindingClass, Severity
from hermes.domain.promotion import parse_overlay_path, valid_approvers

__all__ = [
    "APPROVAL_LABEL",
    "approvers_of",
    "dev_hint",
    "is_allowed",
    "production_findings",
    "with_org_approvers",
]

APPROVAL_LABEL = "hermes:aprovado"


def _allowed(prs: PullRequests, approvers: Sequence[str], reviewers: set[str]) -> set[str] | None:
    if not approvers:
        return None
    allowed = {a for a in approvers if "*" not in a}
    for entry in (a for a in approvers if "*" in a):
        org, team = entry.split("*", 1)
        allowed |= {u for u in reviewers if prs.is_team_member(org, team, u)}
    return allowed


def is_allowed(prs: PullRequests, entries: Sequence[str], user: str) -> bool:
    """O usuário está na lista (por login ou como membro de um time ``<org>*<time>``)?"""
    allowed = _allowed(prs, entries, {user})
    return allowed is not None and user in allowed


def with_org_approvers(config: HermesRepoConfig, defaults: Sequence[str]) -> HermesRepoConfig:
    """Ambiente de produção com ``aprovadores: []`` herda ``aprovadores_padrao`` da org
    (contrato do hermes.yml). Sem padrão da org, continua vazio: qualquer revisor que não seja
    o autor."""
    if not defaults:
        return config
    envs = tuple(
        env.model_copy(update={"aprovadores": tuple(defaults)})
        if env.producao and not env.aprovadores
        else env
        for env in config.ciclo.ambientes
    )
    ciclo = config.ciclo.model_copy(update={"ambientes": envs})
    return config.model_copy(update={"ciclo": ciclo})


def dev_hint(dev_mode: bool) -> str:
    """Complemento da dica de correção quando o modo desenvolvimento está ligado."""
    return f" (modo dev: ou adicione a etiqueta {APPROVAL_LABEL})" if dev_mode else ""


def approvers_of(
    prs: PullRequests, pr_number: int, approvers: Sequence[str], dev_mode: bool
) -> list[str]:
    """Quem aprovou o PR e conta (lista vazia = sem aprovação válida)."""
    author, reviews = prs.author_and_reviews(pr_number)
    if dev_mode:
        reviews = [
            *reviews,
            *((u, "APPROVED") for u in prs.current_labelers(pr_number, APPROVAL_LABEL)),
        ]
    allowed = _allowed(prs, approvers, {u for u, _ in reviews})
    return valid_approvers(reviews, author, allowed, allow_author=dev_mode)


def production_findings(
    prs: PullRequests,
    config: HermesRepoConfig,
    pr_number: int,
    changed: Sequence[str],
    dev_mode: bool = False,
    rendered: Collection[str] = (),
) -> list[Finding]:
    """Achado PRD001 (bloqueante, não dispensável) enquanto faltar a aprovação.

    ``rendered``: ambientes cujo render o PR muda, mesmo sem tocar no overlay (ADR 0029)."""
    prod = {e.nome: e for e in config.ciclo.ambientes if e.producao}
    touched = {p[1] for p in map(parse_overlay_path, changed) if p and p[1] in prod}
    touched |= {e for e in rendered if e in prod}
    findings: list[Finding] = []
    for env_name in sorted(touched):
        env = prod[env_name]
        if approvers_of(prs, pr_number, env.aprovadores, dev_mode):
            continue
        who = ", ".join(env.aprovadores) or "qualquer revisor"
        findings.append(
            Finding(
                "PRD001",
                Severity.BLOCK,
                FindingClass.POLICY,
                f"mudança em {env_name} aguardando aprovação ({who}); o autor não conta.",
                f"Peça revisão a um aprovador{dev_hint(dev_mode)}; o CI reavalia sozinho.",
                location=f"PR #{pr_number}",
                waivable=False,
            )
        )
    return findings
