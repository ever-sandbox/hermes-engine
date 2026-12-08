"""Regras de banco no evento de PR (ADR 0037): junta os fatos e chama o domínio.

Vale a configuração confiável: ``banco`` da org e o do ``hermes.yml`` da base (o PR não muda o
próprio rigor; afrouxar é GOV010). Tudo aqui é leitura do git do checkout.
"""

import argparse

from hermes.adapters.git import GitRepo
from hermes.adapters.yaml_loader import ContractError, parse_contract
from hermes.contracts.org_config import HermesOrgConfig
from hermes.contracts.repo_config import HermesRepoConfig
from hermes.domain.ci_event import EventFacts
from hermes.domain.database import DatabasePolicy, DatabasePrefs, resolve_database
from hermes.domain.database_rules import database_findings
from hermes.domain.findings import Finding
from hermes.domain.trunk import TrunkMode
from hermes.services.database_review import database_review

__all__ = ["database_policy", "database_pr_findings"]

OrgText = tuple[str | None, str]


def _org_prefs(org: OrgText) -> DatabasePrefs | None:
    text, source = org
    if not text:
        return None
    try:
        return parse_contract(text, source, HermesOrgConfig).banco.prefs()
    except ContractError:
        return None  # o próprio ``hermes ci`` já reprova a org inválida


def _repo_prefs(text: str | None) -> DatabasePrefs | None:
    try:
        found = parse_contract(text or "", "hermes.yml", HermesRepoConfig)
    except ContractError:
        return None
    return found.banco.prefs() if found.banco else None


def database_policy(org: OrgText, repo_text: str | None) -> DatabasePolicy:
    """O que vale: padrão, org, ``hermes.yml``."""
    return resolve_database(_org_prefs(org), _repo_prefs(repo_text))


def database_pr_findings(
    args: argparse.Namespace, facts: EventFacts, org: OrgText, repo_text: str | None
) -> list[Finding]:
    """DB001 a DB005 de um PR para a branch padrão."""
    if facts.event != "pull_request" or facts.base_sha is None or not facts.targets_default:
        return []  # PR empilhado ou para release/*: a regra vale quando chega na main
    rules = database_policy(org, repo_text).rules
    if rules is TrunkMode.OFF:
        return []
    review = database_review(GitRepo(args.repo), facts.base_sha, facts.head_sha)
    return database_findings(rules, review)
