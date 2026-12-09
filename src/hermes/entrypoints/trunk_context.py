"""Garantias trunk-based no evento de PR (ADR 0035): junta os fatos e chama o domínio.

Vale a configuração confiável: ``trunk`` da org e o do ``hermes.yml`` da base (o PR não muda o
próprio limite; afrouxar é GOV010). Tudo aqui é leitura: o git do checkout e o status
``Hermes CI`` dos últimos commits da main.
"""

import argparse
import time
from collections.abc import Callable
from dataclasses import replace

from hermes.adapters.git import GitError, GitRepo
from hermes.adapters.github import GitHubError
from hermes.adapters.yaml_loader import ContractError, parse_contract
from hermes.contracts.org_config import HermesOrgConfig
from hermes.contracts.repo_config import HermesRepoConfig
from hermes.domain.ci_event import EventFacts
from hermes.domain.findings import Finding
from hermes.domain.org_setup import REQUIRED_CHECK
from hermes.domain.trunk import (
    HERMES_SUBJECT,
    MainState,
    PrShape,
    TrunkPolicy,
    TrunkPrefs,
    age_days,
    counted_lines,
    main_state,
    resolve_trunk,
    trunk_findings,
)
from hermes.services.trail import promoted_prs

__all__ = ["MAIN_LOOKBACK", "trunk_policy", "trunk_pr_findings"]

MAIN_LOOKBACK = 10
"""Commits da main olhados atrás do último ``Hermes CI`` decidido (e do culpado)."""

OrgText = tuple[str | None, str]
CheckState = Callable[[str, str], str | None]
"""(commit, contexto) -> estado do commit status."""


def _org_prefs(org: OrgText) -> TrunkPrefs | None:
    text, source = org
    if not text:
        return None
    try:
        return parse_contract(text, source, HermesOrgConfig).trunk.prefs()
    except ContractError:
        return None  # o próprio ``hermes ci`` já reprova a org inválida


def _repo_prefs(text: str | None) -> TrunkPrefs | None:
    try:
        found = parse_contract(text or "", "hermes.yml", HermesRepoConfig)
    except ContractError:
        return None
    return found.trunk.prefs() if found.trunk else None


def trunk_policy(org: OrgText, repo_text: str | None) -> TrunkPolicy:
    """O que vale: padrão, org, ``hermes.yml``."""
    return resolve_trunk(_org_prefs(org), _repo_prefs(repo_text))


def _main(repo: GitRepo, base: str, state: CheckState) -> MainState | None:
    """Estado da main na base do PR; sem leitura do GitHub, ``None`` (não se sabe). Culpado do
    Hermes (promoção que não implantou): os PRs de código que ela levou."""
    try:
        recent = repo.recent(base, MAIN_LOOKBACK)
        history = [(sha, subject, state(sha, REQUIRED_CHECK)) for sha, subject in recent]
    except (GitError, GitHubError):
        return None
    found = main_state(history)
    if (
        found is None
        or not found.red
        or not found.since
        or not found.culprit.startswith(HERMES_SUBJECT)
    ):
        return found
    return replace(found, causes=promoted_prs(repo, found.since))


def trunk_pr_findings(
    args: argparse.Namespace,
    facts: EventFacts,
    org: OrgText,
    repo_text: str | None,
    state: CheckState,
) -> list[Finding]:
    """TBD001 a TBD003 de um PR para a branch padrão (ou para uma linha, que é isenta)."""
    if facts.event != "pull_request" or facts.base_sha is None or not facts.targets_default:
        return []  # PR empilhado (base é outra branch) ou para release/*: fora (ADR 0035)
    policy = trunk_policy(org, repo_text)
    repo = GitRepo(args.repo)
    base, head = facts.base_sha, facts.head_sha
    lines = counted_lines(repo.numstat(base, head), policy.ignore)
    pr = PrShape(
        title=(facts.pr_title or "").strip(),
        branch=facts.pr_branch or "",
        age_days=age_days(repo.author_times(base, head), int(time.time())),
        lines=lines,
        main=_main(repo, base, state),
        line_pr=facts.line_branch is not None,
    )
    return trunk_findings(policy, pr)
