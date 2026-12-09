"""Contexto do evento de CI compartilhado pelos comandos de plataforma e de entrega."""

import argparse
import json
import os
from collections.abc import Callable, Sequence
from dataclasses import replace
from datetime import date
from functools import partial
from pathlib import Path
from typing import Any

from hermes import __version__
from hermes.adapters.git import GitError, GitRepo
from hermes.adapters.github import GitHubError, client_from_env
from hermes.adapters.yaml_loader import ContractError, load_contract, parse_contract
from hermes.contracts.org_config import HermesOrgConfig, Identity
from hermes.contracts.repo_config import HermesRepoConfig
from hermes.domain.branding import Brand
from hermes.domain.ci_event import EventFacts, facts_from_event, head_branch
from hermes.domain.dev_mode import (
    TOTAL_DAYS,
    DevDeclaration,
    DevModeSources,
    effective_dev_mode,
    used_days,
)
from hermes.domain.findings import Finding
from hermes.domain.four_eyes import EyesMode
from hermes.domain.org_setup import ungoverned_finding
from hermes.entrypoints.tokens import (
    NO_ORG_ENV,
    ORG_FILE,
    PRIVATE_ORG_HELP,
    opted_out,
    org_reading,
    read_token_env,
)
from hermes.services.approvals import with_org_approvers
from hermes.services.deploy_confirmation import with_org_deploy
from hermes.services.dev_history import git_history

__all__ = [
    "NO_ORG_ENV",
    "brand",
    "changed_files",
    "dev_history",
    "dev_mode",
    "event_facts",
    "eyes_mode",
    "governance_findings",
    "org_text",
    "repo_config",
    "run_url",
    "trusted_repo_text",
]

DevHistory = Callable[[], Sequence[DevDeclaration]]


def event_facts(args: argparse.Namespace) -> EventFacts:
    """Fatos do evento do Actions (ou locais, fora do CI)."""
    name = os.environ.get("GITHUB_EVENT_NAME")
    if not name:
        return EventFacts("local", GitRepo(args.repo).resolve(args.head), args.base)
    payload: dict[str, Any] = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text())
    facts = facts_from_event(name, payload, os.environ["GITHUB_SHA"])
    if facts.event == "merge_group" and facts.pr_number is not None:
        return _with_queued_pr(facts)
    if facts.event == "push" and facts.base_sha and not _known(args, facts.base_sha):
        # O "before" sumiu do histórico (ex.: o commit provisório que o ``hermes novo`` de
        # versões anteriores trocava com force): vale como primeiro push, com todos os targets.
        return replace(facts, base_sha=None)
    return facts


def _known(args: argparse.Namespace, sha: str) -> bool:
    """O commit existe no clone? (``before`` de push pode não existir mais)"""
    try:
        GitRepo(args.repo).resolve(sha)
    except GitError:
        return False
    return True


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
        pr_branch=head_branch(pr),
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
    """hermes-org.yml local (--org) ou do repo ``.github`` da org (fonte da verdade no CI).

    No Actions, org ilegível é falha fechada: sem ela não há piso, aprovadores nem identidade de
    assinatura. Fora do Actions (dev local), segue sem org.
    """
    if getattr(args, "org", None):
        return Path(args.org).read_text(encoding="utf-8"), args.org
    already = org_reading()
    if already is not None and already.org_text is not None:
        return already.org_text, "hermes-org.yml"
    actions = os.environ.get("GITHUB_ACTIONS") == "true"
    token = os.environ.get("GITHUB_TOKEN") or (os.environ.get("HERMES_TOKEN") if actions else None)
    if not token or "/" not in slug:
        return _without_org("hermes-org.yml", "sem token para ler a org", actions)
    owner = slug.split("/", 1)[0]
    source = f"{owner}/.github:hermes-org.yml"
    reading = read_token_env()
    found = client_from_env(reading).read_file(f"{owner}/.github", ORG_FILE) if reading else None
    default = client_from_env({"GITHUB_TOKEN": token})
    found = found or default.read_file(f"{owner}/.github", ORG_FILE)
    if found is None:
        return _without_org(source, "arquivo não encontrado ou sem acesso (404)", actions)
    return found[0], source


def _without_org(source: str, why: str, actions: bool) -> tuple[None, str]:
    """Segue sem org só fora do Actions ou com a desistência explícita (``HERMES_SEM_ORG``)."""
    if actions and not opted_out():
        msg = (
            f"{source}: {why}. O Hermes não avalia sem a configuração da org. Confira se o "
            f"repositório .github existe na org e tem o hermes-org.yml. {PRIVATE_ORG_HELP}. Uso "
            f"sem org de propósito: crie a variable {NO_ORG_ENV}=true (ADR 0005)."
        )
        raise GitHubError(msg)
    return None, source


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
    found = parse_contract(org, source, HermesOrgConfig) if org else None
    defaults = found.aprovadores_padrao if found else ()
    deploy = found.implantacao if found else None
    return with_org_deploy(with_org_approvers(config, defaults), deploy)


def trusted_repo_text(args: argparse.Namespace, facts: EventFacts) -> str | None:
    """hermes.yml confiável: o da base no PR (e na fila de merge); senão, o do checkout.

    No push, ``base_sha`` é o commit anterior (para o diff), mas o commit empurrado já foi
    revisado: vale o ``hermes.yml`` dele. Ler o anterior atrasava um commit tudo o que o
    ``hermes.yml`` liga no push (por exemplo ``banco.imagem_base``: o merge que liga o banco não
    construía a imagem de migração)."""
    if facts.base_sha and facts.event != "push":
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


def dev_history(args: argparse.Namespace, rev: str | None) -> DevHistory:
    """Histórico do modo dev na linha principal (``rev``: base do PR ou commit da main)."""
    return partial(git_history, GitRepo(args.repo), rev or "HEAD")


def dev_mode(
    org_text: str | None, source: str, repo_text: str | None, history: DevHistory
) -> tuple[bool, tuple[Finding, ...]]:
    """Modo desenvolvimento ligado e válido (da org ou do repo, ADR 0022)? Com os DEV00x.

    ``repo_text`` é o hermes.yml confiável: o da base num PR, o da main depois do merge.
    """
    org = parse_contract(org_text, source, HermesOrgConfig) if org_text else None
    dev = org.governanca.modo_dev if org else None
    until, today = _repo_dev_until(repo_text), date.today()
    allowed = bool(org and org.governanca.modo_dev_no_repo)
    sources = DevModeSources(
        org=dev.expira if dev is not None and dev.autoaprovacao else None,
        repo=until,
        repo_allowed=allowed,
        repo_used=used_days(history(), today) if allowed and until is not None else 0,
        repo_limit=org.governanca.modo_dev_total_dias if org else TOTAL_DAYS,
    )
    return effective_dev_mode(sources, today)


def eyes_mode(org_text: str | None, source: str) -> EyesMode:
    """Quatro olhos da org (ADR 0030); sem org, o padrão (estrito)."""
    if org_text is None:
        return EyesMode.ESTRITO
    return parse_contract(org_text, source, HermesOrgConfig).governanca.quatro_olhos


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
        icon=icon if identity.icone is None else identity.icone,
        docs=identity.documentacao,
        version=f"v{__version__}",
        run_url=run_url(),
    )
