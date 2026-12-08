"""GOV010 no evento de PR: o que o PR afrouxa no ``hermes.yml`` (ADR 0030)."""

import argparse
from datetime import date
from functools import partial

from hermes.adapters.git import GitRepo
from hermes.adapters.github_prs import PullRequests
from hermes.adapters.worktree import Worktree
from hermes.adapters.yaml_loader import parse_contract
from hermes.contracts.org_config import HermesOrgConfig
from hermes.domain.ci_event import EventFacts
from hermes.domain.dev_mode import dev_mode_status
from hermes.domain.findings import Finding
from hermes.domain.targets import discover_targets
from hermes.entrypoints.event_context import eyes_mode
from hermes.services.four_eyes import Eyes
from hermes.services.loosening import LooseningCheck, loosening_findings

__all__ = ["cycle_loosening", "org_approvers"]

OrgText = tuple[str | None, str]


def _config(org: OrgText) -> HermesOrgConfig | None:
    text, source = org
    return parse_contract(text, source, HermesOrgConfig) if text else None


def org_approvers(org: OrgText) -> tuple[str, ...]:
    """``aprovadores_padrao`` da org (vazio sem org)."""
    found = _config(org)
    return found.aprovadores_padrao if found else ()


def _org_dev_mode(config: HermesOrgConfig | None) -> bool:
    """Só o modo dev da **org**: o do repositório não aprova a própria renovação."""
    dev = config.governanca.modo_dev if config else None
    expires = dev.expira if dev is not None and dev.autoaprovacao else None
    return dev_mode_status(expires, date.today())[0]


def cycle_loosening(
    args: argparse.Namespace, facts: EventFacts, prs: PullRequests, org: OrgText
) -> list[Finding]:
    """GOV010 do PR, se ele afrouxa o ciclo e falta o aprovador da org."""
    if facts.pr_number is None or facts.base_sha is None:
        return []
    tree, config = Worktree(args.repo), _config(org)
    read_base = partial(GitRepo(args.repo).read_file, facts.base_sha)
    try:
        targets = {t.id for t in discover_targets(tree.list_files())}
    except ValueError:  # ID duplicado: outro achado (plano) já reprova
        targets = set()
    check = LooseningCheck(
        facts.pr_number,
        read_base("hermes.yml"),
        tree.read("hermes.yml"),
        targets,
        org_approvers(org),
        bool(config and config.governanca.linhas_de_manutencao),
        _org_dev_mode(config),
        Eyes(eyes_mode(*org)),
        config.implantacao.prefs() if config else None,
        config.trunk.prefs() if config else None,
        config.banco.prefs() if config else None,
    )
    return loosening_findings(prs, check)
