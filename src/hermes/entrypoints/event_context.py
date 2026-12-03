"""Contexto do evento de CI compartilhado pelos comandos de plataforma e de entrega."""

import argparse
import json
import os
from dataclasses import replace
from datetime import date
from pathlib import Path
from typing import Any

from hermes import __version__
from hermes.adapters.git import GitRepo
from hermes.adapters.github import client_from_env
from hermes.adapters.yaml_loader import ContractError, load_contract, parse_contract
from hermes.contracts.org_config import HermesOrgConfig, Identity
from hermes.contracts.repo_config import HermesRepoConfig
from hermes.domain.branding import Brand
from hermes.domain.ci_event import EventFacts, facts_from_event
from hermes.domain.dev_mode import DevModeSources, effective_dev_mode
from hermes.domain.findings import Finding
from hermes.domain.org_setup import ungoverned_finding
from hermes.services.approvals import with_org_approvers

__all__ = [
    "brand",
    "changed_files",
    "dev_mode",
    "event_facts",
    "governance_findings",
    "org_text",
    "repo_config",
    "run_url",
    "trusted_repo_text",
]


def event_facts(args: argparse.Namespace) -> EventFacts:
    """Fatos do evento do Actions (ou locais, fora do CI)."""
    name = os.environ.get("GITHUB_EVENT_NAME")
    if not name:
        return EventFacts("local", GitRepo(args.repo).resolve(args.head), args.base)
    payload: dict[str, Any] = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text())
    facts = facts_from_event(name, payload, os.environ["GITHUB_SHA"])
    if facts.event == "merge_group" and facts.pr_number is not None:
        return _with_queued_pr(facts)
    return facts


def _with_queued_pr(facts: EventFacts) -> EventFacts:
    """Na fila de merge, título e branch do PR vêm da API (o evento não os traz).

    Sem eles, as regras de PR (CMT001, ENV001, HOT001...) seriam avaliadas sem a identidade do
    PR. Se a API falhar, o erro sobe como infraestrutura: a fila não aprova às cegas.
    """
    slug = os.environ["GITHUB_REPOSITORY"]
    pr = client_from_env().get(f"/repos/{slug}/pulls/{facts.pr_number}") or {}
    return replace(
        facts,
        pr_title=pr.get("title"),
        pr_branch=pr.get("head", {}).get("ref"),
        pr_author=(pr.get("user") or {}).get("login"),
        pr_body=pr.get("body"),
    )


def run_url() -> str | None:
    """URL do run atual do Actions."""
    run_id = os.environ.get("GITHUB_RUN_ID")
    if not run_id:
        return None
    server = os.environ.get("GITHUB_SERVER_URL", "https://github.com")
    return f"{server}/{os.environ['GITHUB_REPOSITORY']}/actions/runs/{run_id}"


def changed_files(args: argparse.Namespace, facts: EventFacts) -> list[str]:
    """Arquivos alterados entre a base e o head do evento."""
    if facts.base_sha is None:
        return []
    return list(GitRepo(args.repo).changed_files(facts.base_sha, facts.head_sha))


def org_text(args: argparse.Namespace, slug: str) -> tuple[str | None, str]:
    """hermes-org.yml local (--org) ou do repo ``.github`` da org (fonte da verdade no CI)."""
    if getattr(args, "org", None):
        return Path(args.org).read_text(encoding="utf-8"), args.org
    if not os.environ.get("GITHUB_TOKEN") or "/" not in slug:
        return None, "hermes-org.yml"
    owner = slug.split("/", 1)[0]
    found = client_from_env().read_file(f"{owner}/.github", "hermes-org.yml")
    return (found[0] if found else None), f"{owner}/.github:hermes-org.yml"


def repo_config(
    args: argparse.Namespace, org: str | None, source: str, base_text: str | None = None
) -> HermesRepoConfig:
    """hermes.yml com os aprovadores padrão da org aplicados.

    Com ``base_text`` (o ``hermes.yml`` da branch base num PR), vale a base: o PR não troca a
    própria lista de aprovadores (ADR 0003). Sem ``hermes.yml`` na base (PR de adoção), vale o
    do checkout.
    """
    config = (
        parse_contract(base_text, "hermes.yml (base)", HermesRepoConfig)
        if base_text
        else load_contract(args.repo / "hermes.yml", HermesRepoConfig)
    )
    defaults = parse_contract(org, source, HermesOrgConfig).aprovadores_padrao if org else ()
    return with_org_approvers(config, defaults)


def trusted_repo_text(args: argparse.Namespace, facts: EventFacts) -> str | None:
    """hermes.yml confiável: o da base no PR (e na fila de merge); senão, o do checkout."""
    if facts.base_sha:
        return GitRepo(args.repo).read_file(facts.base_sha, "hermes.yml")
    path = Path(args.repo) / "hermes.yml"
    return path.read_text(encoding="utf-8") if path.is_file() else None


def _repo_dev_until(repo_text: str | None) -> date | None:
    """Expiração do ``modo_dev`` do hermes.yml; hermes.yml inválido não liga nada."""
    if not repo_text:
        return None
    try:
        dev = parse_contract(repo_text, "hermes.yml", HermesRepoConfig).modo_dev
    except ContractError:
        return None
    return dev.expira if dev is not None and dev.autoaprovacao else None


def dev_mode(
    org_text: str | None, source: str, repo_text: str | None = None
) -> tuple[bool, tuple[Finding, ...]]:
    """Modo desenvolvimento ligado e válido (da org ou do repo, ADR 0022)? Com os DEV00x.

    ``repo_text`` é o hermes.yml confiável: o da base num PR, o da main depois do merge.
    """
    org = parse_contract(org_text, source, HermesOrgConfig) if org_text else None
    dev = org.governanca.modo_dev if org else None
    sources = DevModeSources(
        org=dev.expira if dev is not None and dev.autoaprovacao else None,
        repo=_repo_dev_until(repo_text),
        repo_allowed=bool(org and org.governanca.modo_dev_no_repo),
    )
    return effective_dev_mode(sources, date.today())


def governance_findings(org_text: str | None, source: str, slug: str) -> tuple[Finding, ...]:
    """GOV002 quando o repo do CI não é governado pela org. Sem hermes-org.yml, nada."""
    if org_text is None or not os.environ.get("GITHUB_REPOSITORY") or "/" not in slug:
        return ()
    org = parse_contract(org_text, source, HermesOrgConfig)
    found = ungoverned_finding(slug.split("/", 1)[1], org.governanca.repositorios)
    return (found,) if found else ()


ICON_PATH = "assets/hermes-icon.png"


def brand(org: str | None, source: str, slug: str) -> Brand:
    """Identidade dos textos no GitHub: nome e ícone da org (``identidade``) ou padrões."""
    identity, icon = Identity(), None
    if org:
        config = parse_contract(org, source, HermesOrgConfig)
        identity = config.identidade
        icon = f"https://raw.githubusercontent.com/{config.engine.repo}/hermes/v{__version__}/"
        icon += ICON_PATH
    return Brand(
        org=identity.nome or slug.split("/", 1)[0],
        icon=identity.icone or icon,
        docs=identity.documentacao,
        version=f"v{__version__}",
        run_url=run_url(),
    )
