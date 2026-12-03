"""PR para a linha de manutenção: LIN00x mais as regras de quem declara hotfix (ADR 0026)."""

from collections.abc import Sequence
from dataclasses import dataclass

from hermes.adapters.git import GitTree
from hermes.adapters.github_prs import PullRequests
from hermes.contracts.repo_config import HermesRepoConfig
from hermes.domain.findings import Finding
from hermes.domain.hotfix import overdue_records, parse_time
from hermes.domain.hotfix_rules import declaration_findings, overdue_finding
from hermes.domain.maintenance_rules import Problem, adapted_finding, line_finding
from hermes.services.approvals import is_allowed
from hermes.services.hotfix_rules import base_hotfix, records_in
from hermes.services.maintenance import (
    Change,
    Line,
    adapted,
    change_problems,
    engine_problem,
    governance_problem,
    history_problems,
    line_next,
    protection_problems,
)
from hermes.services.maintenance_delivery import delivery_problem

__all__ = ["LinePr", "line_pr_findings", "line_push_findings"]


@dataclass(frozen=True)
class LinePr:
    """O PR avaliado: identidade, commits e o autor (declarante)."""

    number: int
    title: str
    body: str
    author: str
    head: str
    now: str
    """Data e hora ISO da avaliação (prazo do pós-mortem)."""

    @property
    def message(self) -> str:
        """Mensagem do squash: título e corpo do PR."""
        return f"{self.title}\n\n{self.body}"


def _declaration(prs: PullRequests, line: Line, pr: LinePr) -> list[Finding]:
    """HOT002 a HOT005 com a política da main: quem corrige a linha é um declarante."""
    tree = GitTree(line.repo, line.main)
    base = base_hotfix(tree.read)
    if base.policy is None:
        return []
    policy = base.policy
    findings = declaration_findings(
        pr.title,
        pr.author,
        policy.declarantes,
        is_allowed(prs, policy.declarantes, pr.author),
        policy.exigir_incidente,
    )
    records = overdue_records(records_in(tree.read, tree.list_files()), parse_time(pr.now))
    late = overdue_finding(records, block=True)
    return [*findings, *([late] if late else [])]


def line_pr_findings(
    prs: PullRequests, line: Line, pr: LinePr, config: HermesRepoConfig, default: str
) -> list[Finding]:
    """Achados do PR. ``line`` está na base (ponta da linha); ``config`` é o da main."""
    change = Change(pr.message, line.head, pr.head, f"PR #{pr.number}")
    proposed = line.at(pr.head)
    checks = [engine_problem(config.engine.ref), governance_problem(proposed)]
    problems: list[Problem] = [
        *(c for c in checks if c is not None),
        *protection_problems(prs, line.name.branch, default),
        *history_problems(line, prs),
        *change_problems(line, change),
    ]
    findings = [line_finding(p) for p in problems] + _declaration(prs, line, pr)
    if not problems and adapted(line, change):
        findings.append(adapted_finding(change.where))
    return findings + _delivery_warning(line, config)


def _delivery_warning(line: Line, config: HermesRepoConfig) -> list[Finding]:
    """LIN008 como aviso: a correção entra na linha, mas não iria para a produção."""
    new = line_next(line, preview=True)
    problem = delivery_problem(line, config, new) if new is not None else None
    return [line_finding(problem, block=False)] if problem else []


def line_push_findings(prs: PullRequests, line: Line, default: str) -> list[Finding]:
    """Achados do push da linha: qualquer um bloqueia a publicação da imagem."""
    problems: Sequence[Problem] = [
        *protection_problems(prs, line.name.branch, default),
        *history_problems(line, prs),
    ]
    return [line_finding(p) for p in problems]
