"""Opções de execução em contêiner do ``hermes ci`` (``--execute``), lidas do ambiente do Actions.

Publicar imagem só em evento confiável (push na branch padrão) ou numa linha que pode publicar.
As imagens de migração (ADR 0037) vêm do ``banco`` confiável: org e ``hermes.yml`` da base (no
push, o do próprio commit, que já foi revisado).
"""

import argparse
import os

from hermes.adapters.yaml_loader import load_contract, parse_contract
from hermes.contracts.org_config import HermesOrgConfig
from hermes.contracts.repo_config import HermesRepoConfig
from hermes.domain.ci_event import EventFacts
from hermes.domain.registry import default_registry
from hermes.domain.signature import SignerIdentity
from hermes.entrypoints.database_context import OrgText, migrations
from hermes.services.execute import ExecOptions

__all__ = ["ci_registry", "exec_options"]


def ci_registry(args: argparse.Namespace, org: OrgText) -> str | None:
    """Raiz das imagens: ``--registry`` (variable ``HERMES_REGISTRY``), o ``registry`` do
    ``hermes-org.yml`` ou, sem nenhum dos dois, ``ghcr.io/<dono do repositório>``. A imagem de
    cada target é ``<raiz>/<repositório>/<target>`` (ADR 0039)."""
    if args.registry:
        return str(args.registry)
    if org[0]:
        return parse_contract(org[0], org[1], HermesOrgConfig).registry
    return default_registry(os.environ.get("GITHUB_REPOSITORY_OWNER"))


def exec_options(
    args: argparse.Namespace,
    facts: EventFacts,
    engine_repo: str | None,
    banco: tuple[OrgText, str | None],
    line_ok: bool = False,
) -> ExecOptions | None:
    """Opções de execução (``None`` sem ``--execute``); ``banco``: org e hermes.yml confiável."""
    if not args.execute:
        return None
    product = load_contract(args.repo / "hermes.yml", HermesRepoConfig).produto
    slug = os.environ.get("GITHUB_REPOSITORY", "local/repo")
    registry = ci_registry(args, banco[0])
    return ExecOptions(
        product=product,
        head_sha=facts.head_sha,
        registry=registry,
        publish=(facts.trusted or line_ok) and bool(registry),
        username=os.environ.get("GITHUB_ACTOR", "hermes"),
        token=os.environ.get("GITHUB_TOKEN"),
        signer=SignerIdentity(engine_repo, slug, facts.default_branch) if engine_repo else None,
        migrations=migrations(args.repo, *banco)[0],
        repo=slug,
    )
