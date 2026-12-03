"""Tokens dos comandos: o de leitura (App Hermes Leitura) e o de automação (ADR 0027)."""

import os
import sys
from collections.abc import Mapping
from dataclasses import dataclass

from hermes.adapters.github import GitHubClient, GitHubError, client_from_env
from hermes.adapters.github_prs import PullRequests
from hermes.adapters.yaml_loader import parse_contract
from hermes.contracts.org_config import HermesOrgConfig
from hermes.domain.engine_ref import identity_problem
from hermes.domain.findings import ExitCode
from hermes.domain.tokens import fallback_warning, refusal

__all__ = [
    "NO_ORG_ENV",
    "ORG_FILE",
    "Automation",
    "automation_token",
    "engine_identity_problem",
    "pat_allowed",
    "pull_requests",
    "read_token_env",
    "setup_token_problem",
]

ORG_FILE = "hermes-org.yml"
NO_ORG_ENV = "HERMES_SEM_ORG"
"""Variable do Actions: ``true`` desiste da org de propósito (só vale se ela não for legível)."""


def read_token_env() -> dict[str, str] | None:
    """Ambiente com o token da App Hermes Leitura, ou ``None`` se ela não estiver configurada."""
    token = os.environ.get("HERMES_TOKEN_LEITURA")
    return {"GITHUB_TOKEN": token} if token else None


def pull_requests(slug: str) -> PullRequests:
    """PRs com o ``GITHUB_TOKEN`` e, se houver, a App Hermes Leitura para os membros de time."""
    reading = read_token_env()
    return PullRequests(client_from_env(), slug, client_from_env(reading) if reading else None)


def engine_identity_problem(env: Mapping[str, str]) -> str | None:
    """No Actions, o engine-ref do caller tem de ser a tag do workflow que está rodando."""
    if "HERMES_WORKFLOW_REF" not in env:
        return None
    return identity_problem(env.get("HERMES_ENGINE_REF", ""), env["HERMES_WORKFLOW_REF"])


def _published(client: GitHubClient, owner: str) -> str | None:
    found = client.read_file(f"{owner}/.github", ORG_FILE)
    return found[0] if found else None


def pat_allowed(owner: str, clients: list[GitHubClient]) -> bool | None:
    """``governanca.permitir_pat`` do hermes-org.yml publicado no repo ``.github`` (nunca do PR
    nem de arquivo local); ``None`` se ninguém conseguir lê-lo."""
    for client in clients:
        text = _published(client, owner)
        if text is not None:
            org = parse_contract(text, f"{owner}/.github:{ORG_FILE}", HermesOrgConfig)
            return org.governanca.permitir_pat
    return None


@dataclass(frozen=True)
class Automation:
    """Token de automação aceito e o aviso a registrar (reserva em uso)."""

    token: str
    warning: str | None = None


def _policy(owner: str, token: str) -> bool:
    """O PAT vale nesta org? No Actions, hermes-org.yml ilegível é falha fechada."""
    readers = [os.environ.get("HERMES_TOKEN_LEITURA"), os.environ.get("GITHUB_TOKEN"), token]
    if not os.environ.get("GITHUB_ACTIONS") and not os.environ.get("GITHUB_TOKEN"):
        return True  # local, sem acesso à org: o token é da própria pessoa
    clients = [client_from_env({"GITHUB_TOKEN": t}) for t in readers if t]
    allowed = pat_allowed(owner, clients)
    if allowed is not None:
        return allowed
    if not os.environ.get("GITHUB_ACTIONS") or os.environ.get(NO_ORG_ENV) == "true":
        return True  # sem org (ADR 0005) não há política a aplicar
    msg = (
        f"não foi possível ler {owner}/.github:{ORG_FILE}, que diz quais tokens a org aceita. "
        "Se o repo .github é privado, configure a App Hermes Leitura."
    )
    raise GitHubError(msg)


def automation_token(slug: str) -> Automation | ExitCode:
    """Token de automação (``HERMES_TOKEN``) aceito pela política da org, ou o código de saída."""
    token = os.environ.get("HERMES_TOKEN")
    if not token:
        sys.stderr.write(
            "✗ HERMES_TOKEN ausente: configure a App Hermes Entrega (ou o PAT de reserva). PR "
            "aberto com GITHUB_TOKEN não dispara o CI.\n"
        )
        return ExitCode.INFRASTRUCTURE_ERROR
    problem = refusal(token, os.environ.get("GITHUB_TOKEN"), True)
    problem = problem or refusal(token, None, _policy(slug.split("/", 1)[0], token))
    if problem:
        sys.stderr.write(f"✗ token recusado: {problem}\n")
        return ExitCode.BLOCKED_BY_POLICY
    return Automation(token, fallback_warning(token, os.environ.get("HERMES_APP_RESULTADO", "")))


def setup_token_problem(gh: GitHubClient, org: str, actions_token: str | None) -> str | None:
    """Motivo de recusar o ``GH_TOKEN`` do ``hermes setup org``, pela política já publicada.

    Sem hermes-org.yml publicado (org nova, fora do Actions), o PAT vale: é ele que publica o
    primeiro."""
    problem = refusal(gh.token, actions_token, allow_pat=True)
    if problem:
        return problem
    allowed = pat_allowed(org, [gh])
    if allowed is None and actions_token:
        return f"não foi possível ler {org}/.github:{ORG_FILE}"
    if allowed is not False:
        return None
    return refusal(gh.token, None, allow_pat=False)
