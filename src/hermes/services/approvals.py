"""Aprovação de produção: PR que mexe em overlay de ambiente ``producao`` precisa de APPROVED
de um aprovador permitido que não seja o autor. Reavaliado a cada revisão enviada."""

from collections.abc import Sequence

from hermes.adapters.github_prs import PullRequests
from hermes.contracts.repo_config import HermesRepoConfig
from hermes.domain.findings import Finding, FindingClass, Severity
from hermes.domain.promotion import approval_ok, parse_overlay_path

__all__ = ["production_findings"]


def _allowed(prs: PullRequests, approvers: Sequence[str], reviewers: set[str]) -> set[str] | None:
    if not approvers:
        return None
    allowed = {a for a in approvers if "*" not in a}
    for entry in (a for a in approvers if "*" in a):
        org, team = entry.split("*", 1)
        allowed |= {u for u in reviewers if prs.is_team_member(org, team, u)}
    return allowed


def production_findings(
    prs: PullRequests, config: HermesRepoConfig, pr_number: int, changed: Sequence[str]
) -> list[Finding]:
    """Achado PRD001 (bloqueante, não dispensável) enquanto faltar a aprovação."""
    prod = {e.nome: e for e in config.ciclo.ambientes if e.producao}
    touched = {p[1] for p in map(parse_overlay_path, changed) if p and p[1] in prod}
    if not touched:
        return []
    author, reviews = prs.author_and_reviews(pr_number)
    findings: list[Finding] = []
    for env_name in sorted(touched):
        env = prod[env_name]
        allowed = _allowed(prs, env.aprovadores, {u for u, _ in reviews})
        if not approval_ok(reviews, author, allowed):
            who = ", ".join(env.aprovadores) or "qualquer revisor"
            findings.append(
                Finding(
                    "PRD001",
                    Severity.BLOCK,
                    FindingClass.POLICY,
                    f"promoção para {env_name} aguardando aprovação ({who}); o autor não conta.",
                    "Peça revisão a um aprovador; o Hermes CI reavalia a cada revisão enviada.",
                    location=f"PR #{pr_number}",
                    waivable=False,
                )
            )
    return findings
