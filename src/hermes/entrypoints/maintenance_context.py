"""Evento de linha de manutenção nos comandos (ADR 0026): liga a política da main à linha.

Só existe com as linhas ligadas no ``hermes.yml`` da **main** (ou no padrão da org). Desligadas,
``line_event`` devolve ``None`` e os comandos seguem exatamente como antes.
"""

import argparse
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import partial

from hermes.adapters.git import GitRepo
from hermes.adapters.github_prs import PullRequests
from hermes.adapters.worktree import Worktree
from hermes.adapters.yaml_loader import ContractError, parse_contract
from hermes.contracts.org_config import HermesOrgConfig
from hermes.contracts.repo_config import HermesRepoConfig
from hermes.domain.ci_event import EventFacts
from hermes.domain.findings import Finding, Severity
from hermes.domain.freeze import PrIdentity
from hermes.domain.maintenance import LINE_PREFIX, lines_on
from hermes.domain.maintenance_rules import line_finding
from hermes.entrypoints.event_context import changed_files, repo_config
from hermes.services.ci_run import LineRun
from hermes.services.hotfix_rules import base_hotfix, records_in
from hermes.services.maintenance import Line, line_version, open_line
from hermes.services.maintenance_delivery import LineGate
from hermes.services.maintenance_pr import LinePr, line_pr_findings, line_push_findings
from hermes.services.maintenance_regression import RegressionCheck, regression_findings
from hermes.services.release_policy import ReleaseCheck
from hermes.services.rollback_proof import proven_rollback

__all__ = [
    "LineEvent",
    "is_proven_rollback",
    "line_checks_enabled",
    "line_event",
    "line_gate",
    "main_regressions",
]

OrgText = tuple[str | None, str]


def line_checks_enabled(text: str | None, org: OrgText) -> bool:
    """Linhas ligadas por este ``hermes.yml`` (confiável)? Ausente ou inválido = desligadas."""
    try:
        config = parse_contract(text or "", "hermes.yml", HermesRepoConfig)
    except ContractError:
        return False
    default = False
    if org[0]:
        default = parse_contract(org[0], org[1], HermesOrgConfig).governanca.linhas_de_manutencao
    return lines_on(default, config.ciclo.linhas_de_manutencao)


@dataclass(frozen=True)
class LineEvent:
    """Push ou PR numa linha, com a main (política) já resolvida."""

    facts: EventFacts
    main: str
    main_text: str
    config: HermesRepoConfig
    line: Line | None
    """Linha na ponta avaliada: a base do PR ou o head do push (``None`` = LIN001)."""
    refused: tuple[Finding, ...] = ()

    @property
    def is_push(self) -> bool:
        """Push na linha (pode publicar, se a verificação passar)."""
        return self.facts.event == "push"

    def run(self) -> LineRun:
        """Contexto para o ``hermes ci``: quem governa e a versão da linha."""
        info = line_version(self.line, preview=not self.is_push) if self.line else None
        return LineRun(self.main, (info,) if info else ())

    def findings(self, prs: PullRequests) -> list[Finding]:
        """LIN00x (e HOT002 a HOT005) do evento."""
        facts = self.facts
        if self.line is None:
            return list(self.refused)
        if self.is_push:
            return line_push_findings(prs, self.line, facts.default_branch)
        number = facts.pr_number or 0
        author = facts.pr_author or prs.author_and_reviews(number)[0]
        now = datetime.now(UTC).isoformat()
        pr = LinePr(number, facts.pr_title or "", facts.pr_body or "", author, facts.head_sha, now)
        return line_pr_findings(prs, self.line, pr, self.config, facts.default_branch)

    def may_publish(self, findings: Sequence[Finding]) -> bool:
        """Só o push de uma linha verificada, com correção a liberar, publica imagem."""
        blocked = any(f.severity is Severity.BLOCK for f in findings)
        return self.is_push and not blocked and bool(self.run().versions)


def line_event(args: argparse.Namespace, facts: EventFacts, org: OrgText) -> LineEvent | None:
    """Evento de linha, ou ``None`` (não é linha, ou as linhas estão desligadas na main)."""
    if facts.line_branch is None or facts.event not in {"push", "pull_request", "merge_group"}:
        return None
    repo = GitRepo(args.repo)
    main = repo.resolve(f"refs/remotes/origin/{facts.default_branch}")
    text = repo.read_file(main, "hermes.yml")
    if text is None or not line_checks_enabled(text, org):
        return None
    repo.ensure_full_history()
    config = repo_config(args, *org, base_text=text)
    evaluated = facts.head_sha if facts.event == "push" else facts.base_sha or facts.head_sha
    hotfix = base_hotfix(partial(repo.read_file, main)).enabled
    line, problems = open_line(repo, facts.line_branch, main, evaluated, hotfix)
    refused = tuple(line_finding(p) for p in problems)
    return LineEvent(facts, main, text, config, line, refused)


def _tip(branch: str) -> str:
    return f"refs/remotes/origin/{branch}"


def line_gate(
    args: argparse.Namespace, facts: EventFacts, prs: PullRequests, org: OrgText
) -> LineGate | None:
    """Conferência do registro de linha no PR urgente para a main (``None`` = desligadas)."""
    repo, base = GitRepo(args.repo), facts.base_sha or facts.head_sha
    text = repo.read_file(base, "hermes.yml")
    if not line_checks_enabled(text, org):
        return None
    hotfix = base_hotfix(partial(repo.read_file, base)).enabled

    def line_at(branch: str, commit: str) -> tuple[Line | None, list[str]]:
        line, problems = open_line(repo, branch, base, commit, hotfix)
        return line, [p.message for p in problems]

    config = repo_config(args, *org, base_text=text)
    return LineGate(prs, line_at, _tip, config, facts.default_branch)


def is_proven_rollback(args: argparse.Namespace, facts: EventFacts) -> bool:
    """PR de rollback do Hermes que só volta digests já usados no ambiente."""
    pr = PrIdentity(facts.pr_number or 0, facts.pr_title, facts.pr_branch)
    if not pr.is_hermes_rollback or facts.base_sha is None:
        return False
    changed, tree = changed_files(args, facts), Worktree(args.repo)
    return proven_rollback(GitRepo(args.repo), facts.base_sha, changed, tree.read)


def main_regressions(
    args: argparse.Namespace,
    check: ReleaseCheck,
    exempt: frozenset[tuple[str, str]],
    enabled: bool,
) -> list[Finding]:
    """LIN008 no PR para a main. Sem registro de linha e com as linhas desligadas, nada muda.

    ``exempt``: alvos que o PR urgente (já conferido) leva pela própria linha."""
    records = [r for r in records_in(check.read_base, check.base_files) if r.line]
    lines = GitRepo(args.repo).remote_branches(LINE_PREFIX) if enabled else ()
    if not records and not lines:
        return []
    own = records_in(check.read_head, sorted(check.head_files - check.base_files))
    by_line = {t for r in own if r.line for t in r.targets}
    released = {t for t, _ in exempt}
    return regression_findings(
        RegressionCheck(GitRepo(args.repo), check, records, lines, by_line & released)
    )
