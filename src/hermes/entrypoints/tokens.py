"""Tokens dos comandos: o de leitura (App Hermes Leitura) e o de automação (ADR 0027)."""

import json
import os
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from hermes.adapters.github import GitHubClient, GitHubError, client_from_env
from hermes.adapters.github_prs import PullRequests
from hermes.adapters.yaml_loader import parse_contract
from hermes.contracts.org_config import HermesOrgConfig
from hermes.domain.engine_ref import identity_problem
from hermes.domain.findings import ExitCode
from hermes.domain.org_reading import OrgReading
from hermes.domain.tokens import TokenKind, fallback_warning, refusal, token_kind

__all__ = [
    "NO_ORG_ENV",
    "ORG_FILE",
    "PRIVATE_ORG_HELP",
    "Automation",
    "automation_token",
    "engine_identity_problem",
    "opted_out",
    "org_reading",
    "pat_allowed",
    "pull_requests",
    "read_token_env",
    "reading_path",
    "run_identity",
    "setup_token_problem",
]

ORG_FILE = "hermes-org.yml"
NO_ORG_ENV = "HERMES_SEM_ORG"
"""Variable do Actions: ``true`` desiste da org de propósito (só vale se ela não for legível)."""


def read_token_env() -> dict[str, str] | None:
    """Ambiente com o token da App Hermes Leitura, ou ``None`` se ela não estiver configurada."""
    token = os.environ.get("HERMES_TOKEN_LEITURA")
    return {"GITHUB_TOKEN": token} if token else None


def run_identity() -> str:
    """Execução e tentativa do Actions."""
    return f"{os.environ.get('GITHUB_RUN_ID', '')}/{os.environ.get('GITHUB_RUN_ATTEMPT', '')}"


def reading_path() -> Path | None:
    """Arquivo do ``hermes leitura``, na pasta temporária do job (fora do checkout)."""
    folder = os.environ.get("RUNNER_TEMP")
    return Path(folder) / "hermes-leitura.json" if folder else None


def org_reading() -> OrgReading | None:
    """O que o ``hermes leitura`` leu nesta execução, ou ``None``."""
    path = reading_path()
    if path is None or not path.is_file():
        return None
    try:
        found = OrgReading.from_doc(json.loads(path.read_text(encoding="utf-8")))
    except (AttributeError, KeyError, TypeError, ValueError):
        return None
    return found if found.run == run_identity() else None


def reading_configured() -> bool:
    """A org tem a App Hermes Leitura (mesmo que o token dela não tenha saído)?"""
    return os.environ.get("HERMES_LEITURA_CONFIGURADA") == "true"


def opted_out() -> bool:
    """``HERMES_SEM_ORG=true``. Quem tem escrita no repositório cria a variable; por isso não vale
    onde a App Hermes Leitura prova que há org."""
    return os.environ.get(NO_ORG_ENV) == "true" and not reading_configured()


PRIVATE_ORG_HELP = (
    "Se o repositório .github é privado, configure a App Hermes Leitura (hermes apps criar) e "
    "repasse HERMES_LEITURA_CHAVE no caller"
)


def pull_requests(slug: str) -> PullRequests:
    """PRs com o ``GITHUB_TOKEN`` e, se houver, a App Hermes Leitura para os membros de time."""
    token = read_token_env()
    reader = client_from_env(token) if token else None
    return PullRequests(client_from_env(), slug, reader, org_reading())


def engine_identity_problem(env: Mapping[str, str]) -> str | None:
    """No Actions, o engine-ref do caller tem de ser a tag do workflow que está rodando.

    Exceção: o próprio engine chamando o workflow dele por caminho relativo (``uses: ./…``, como
    o caller do quebra-vidro do engine). O workflow e o código são o mesmo commit do repositório,
    então não há versão para divergir."""
    if "HERMES_WORKFLOW_REF" not in env:
        return None
    own = env.get("GITHUB_REPOSITORY", "")
    if own and env["HERMES_WORKFLOW_REF"].startswith(f"{own}/.github/workflows/"):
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


def _policy(slug: str, token: str) -> bool:
    """O PAT vale nesta org? No Actions, hermes-org.yml ilegível é falha fechada."""
    owner = slug.split("/", 1)[0]
    readers = [os.environ.get("HERMES_TOKEN_LEITURA"), os.environ.get("GITHUB_TOKEN"), token]
    if not os.environ.get("GITHUB_ACTIONS") and not os.environ.get("GITHUB_TOKEN"):
        return True  # local, sem acesso à org: o token é da própria pessoa
    clients = [client_from_env({"GITHUB_TOKEN": t}) for t in readers if t]
    allowed = pat_allowed(owner, clients)
    if allowed is not None:
        return allowed
    if not os.environ.get("GITHUB_ACTIONS"):
        return True
    if opted_out() and (token_kind(token) is TokenKind.INSTALLATION or _without_org(slug, clients)):
        return True  # sem org (ADR 0005) não há política a aplicar
    msg = (
        f"não foi possível ler {owner}/.github:{ORG_FILE}, que diz quais tokens a org aceita. "
        f"{PRIVATE_ORG_HELP}. Sem org de propósito, com PAT: {NO_ORG_ENV}=true tem de ser uma "
        "variable da org (ADR 0005)."
    )
    raise GitHubError(msg)


def _without_org(slug: str, clients: Sequence[GitHubClient]) -> bool:
    """Não há mesmo org? ``.github`` invisível (404) pode ser só privado: aí, com PAT, vale a
    variable criada na org, que quem só escreve no repositório não cria."""
    owner = slug.split("/", 1)[0]
    if any((c.get(f"/users/{owner}") or {}).get("type") == "User" for c in clients):
        return True
    if any(c.get(f"/repos/{owner}/.github") is not None for c in clients):
        return True  # o repositório é legível e não tem o arquivo
    return any(_org_variable(c, slug) for c in clients)


def _org_variable(client: GitHubClient, slug: str) -> bool:
    path = f"/repos/{slug}/actions/organization-variables"
    try:
        for page in range(1, 11):
            found = (client.get(f"{path}?per_page=30&page={page}") or {}).get("variables") or []
            if any(v["name"] == NO_ORG_ENV and v["value"] == "true" for v in found):
                return True
            if len(found) < 30:
                return False
    except GitHubError:  # token sem leitura de variables
        return False
    return False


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
    problem = problem or refusal(token, None, _policy(slug, token))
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
