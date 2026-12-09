"""Aprovação de produção: PR que mexe em overlay de ambiente ``producao`` precisa de APPROVED
de um aprovador permitido (exceto quem abriu o PR). Reavaliado a cada revisão enviada.

Não conta também quem participou da mudança (quatro olhos, ADR 0030).

Em modo desenvolvimento (org, temporário), a etiqueta ``hermes:aprovado`` colocada por um
aprovador, inclusive o próprio autor, também vale. Fora dele, a etiqueta é ignorada."""

from collections.abc import Collection, Sequence
from dataclasses import dataclass, replace

from hermes.adapters.github_prs import PullRequests
from hermes.contracts.repo_config import HermesRepoConfig
from hermes.domain.findings import Finding, FindingClass, Severity
from hermes.domain.four_eyes import ApprovalState, EyesMode, judge
from hermes.domain.promotion import parse_overlay_path, valid_approvers
from hermes.services.four_eyes import Eyes

__all__ = [
    "APPROVAL_LABEL",
    "ProductionChange",
    "approval_state",
    "approvers_of",
    "dev_hint",
    "is_allowed",
    "production_findings",
    "with_org_approvers",
]

APPROVAL_LABEL = "hermes:aprovado"


@dataclass(frozen=True)
class ProductionChange:
    """O que o PR muda em produção além dos overlays que toca."""

    rendered: Collection[str] = ()
    """Ambientes cujo render o PR muda, mesmo sem tocar no overlay (ADR 0029)."""
    eyes: Eyes | None = None
    """Quatro olhos da entrega (ADR 0030)."""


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
    prs: PullRequests,
    pr_number: int,
    approvers: Sequence[str],
    dev_mode: bool,
    eyes: Eyes | None = None,
) -> list[str]:
    """Quem aprovou o PR e conta (lista vazia = sem aprovação válida)."""
    return list(approval_state(prs, pr_number, approvers, dev_mode, eyes).valid)


def approval_state(
    prs: PullRequests,
    pr_number: int,
    approvers: Sequence[str],
    dev_mode: bool,
    eyes: Eyes | None = None,
) -> ApprovalState:
    """Aprovações que contam e as que não contam, com o motivo.

    Em modo dev vale a autoaprovação: os quatro olhos ficam suspensos até ele expirar."""
    author, reviews = prs.author_and_reviews(pr_number)
    if dev_mode:
        reviews = [
            *reviews,
            *((u, "APPROVED") for u in prs.current_labelers(pr_number, APPROVAL_LABEL)),
        ]
    allowed = _allowed(prs, approvers, {u for u, _ in reviews})
    found = valid_approvers(reviews, author, allowed, allow_author=dev_mode)
    rule = eyes or Eyes()
    if dev_mode or not found or rule.mode is EyesMode.DESLIGADO:
        return ApprovalState(tuple(found))
    people = prs.participants(pr_number)
    people = replace(people, requesters=people.requesters | rule.requesters())
    authored = rule.mode in {EyesMode.ESTRITO, EyesMode.CRUZADO}
    return judge(found, people, rule.code() if authored else {}, rule.mode)


def production_findings(
    prs: PullRequests,
    config: HermesRepoConfig,
    pr_number: int,
    changed: Sequence[str],
    dev_mode: bool = False,
    delivery: ProductionChange | None = None,
) -> list[Finding]:
    """Achado PRD001 (bloqueante, não dispensável) enquanto faltar a aprovação."""
    delivery = delivery or ProductionChange()
    prod = {e.nome: e for e in config.ciclo.ambientes if e.producao}
    touched = {p[1] for p in map(parse_overlay_path, changed) if p and p[1] in prod}
    touched |= {e for e in delivery.rendered if e in prod}
    findings: list[Finding] = []
    for env_name in sorted(touched):
        env = prod[env_name]
        state = approval_state(prs, pr_number, env.aprovadores, dev_mode, delivery.eyes)
        if state.valid:
            continue
        who = ", ".join(env.aprovadores) or "qualquer revisor"
        findings.append(
            Finding(
                "PRD001",
                Severity.BLOCK,
                FindingClass.POLICY,
                f"mudança em {env_name} aguardando aprovação ({who}, exceto quem abriu o PR)."
                + state.note,
                f"Peça revisão a um aprovador{dev_hint(dev_mode)}; o CI reavalia sozinho.",
                location=f"PR #{pr_number}",
                waivable=False,
            )
        )
    return findings
