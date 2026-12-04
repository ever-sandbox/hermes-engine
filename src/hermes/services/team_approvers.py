"""APR001: aprovador por time e nenhum token que leia membros de time (ADR 0027)."""

from collections.abc import Sequence

from hermes.contracts.repo_config import HermesRepoConfig
from hermes.domain.findings import Finding, FindingClass, Severity

__all__ = ["team_warning"]

_APPROVAL_RULES = ("PRD", "ACE", "HOT", "LIN", "GOV010")


def _teams(config: HermesRepoConfig, org: Sequence[str]) -> list[str]:
    cycle = config.ciclo
    people = [*org, *(a for env in cycle.ambientes for a in (*env.aprovadores, *env.aceite))]
    if cycle.hotfix is not None:
        people += [*cycle.hotfix.declarantes, *cycle.hotfix.aprovadores]
    return sorted({p for p in people if "*" in p})


def team_warning(
    config: HermesRepoConfig,
    findings: Sequence[Finding],
    can_read: bool,
    org: Sequence[str] = (),
) -> list[Finding]:
    """Aviso ao lado de uma aprovação pendente: o ``GITHUB_TOKEN`` não lê membros de time, então
    quem aprova só por ser do time não é reconhecido."""
    waiting = any(f.rule_id.startswith(_APPROVAL_RULES) for f in findings)
    teams = _teams(config, org if any(f.rule_id == "GOV010" for f in findings) else ())
    if can_read or not waiting or not teams:
        return []
    names = ", ".join(teams)
    msg = (
        f"aprovadores por time ({names}) não podem ser reconhecidos: o CI não tem um token que "
        "leia os membros do time."
    )
    fix = "Configure a App Hermes Leitura (ADR 0027) ou liste os usuários no lugar do time."
    return [Finding("APR001", Severity.WARN, FindingClass.POLICY, msg, fix)]
