"""Environments e chaves das Apps no ``hermes setup org`` (ADR 0027).

O engine cria e corrige o environment; a chave quem guarda é uma pessoa. A variable que liga o
environment no workflow só é criada com tudo pronto: antes disso o job roda sem environment, e
o GitHub nunca cria um sem proteção.
"""

from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from functools import partial
from typing import Any

from hermes.adapters.github import GitHubClient
from hermes.domain.environments import (
    DELIVERY_ENV,
    GOVERNANCE_ENV,
    holds,
    policy_plan,
    protection_body,
)
from hermes.domain.tokens import PAT_SECRET
from hermes.services.setup_step import Step, exists, readable

__all__ = ["DELIVERY", "GOVERNANCE", "REFUSED", "AppPlace", "app_ready", "app_steps", "pat_steps"]

REFUSED = "recusado"


@dataclass(frozen=True)
class AppPlace:
    """Onde a chave de uma App mora: environment, secret e variables."""

    label: str
    environment: str
    secret: str
    client_id: str
    switch: str
    """Variable do repositório que liga o environment no workflow."""


DELIVERY = AppPlace(
    "App Hermes Entrega",
    DELIVERY_ENV,
    "HERMES_ENTREGA_CHAVE",
    "HERMES_ENTREGA_CLIENT_ID",
    "HERMES_ENTREGA_AMBIENTE",
)
GOVERNANCE = AppPlace(
    "App Hermes Governança",
    GOVERNANCE_ENV,
    "HERMES_GOVERNANCA_CHAVE",
    "HERMES_GOVERNANCA_CLIENT_ID",
    "HERMES_GOVERNANCA_AMBIENTE",
)


def _env_path(repo: str, place: AppPlace) -> str:
    return f"/repos/{repo}/environments/{place.environment}"


def _policies(gh: GitHubClient, path: str) -> list[dict[str, Any]]:
    found = gh.get(f"{path}/deployment-branch-policies?per_page=100") or {}
    return list(found.get("branch_policies") or [])


def _protect(
    gh: GitHubClient, path: str, branches: Sequence[str], current: dict[str, Any] | None
) -> None:
    """Só as branches listadas. Revisores e espera que já existam ficam (o PUT os apagaria) e
    só sai política de deploy que o Hermes cria (``policy_plan``)."""
    gh.call("PUT", path, protection_body(current))
    plan = policy_plan(_policies(gh, path), branches)
    for policy in plan.extra:
        gh.call("DELETE", f"{path}/deployment-branch-policies/{policy}")
    for name in plan.missing:
        body = {"name": name, "type": "branch"}
        gh.call("POST", f"{path}/deployment-branch-policies", body)


def _branch_rule(current: dict[str, Any] | None) -> str:
    """Política de deploy atual, para o plano mostrar antes → depois."""
    policy = (current or {}).get("deployment_branch_policy") or {}
    if policy.get("custom_branch_policies"):
        return "branches listadas"
    return "branches protegidas" if policy.get("protected_branches") else "qualquer branch"


def _environment(gh: GitHubClient, repo: str, place: AppPlace, branches: Sequence[str]) -> Step:
    path = _env_path(repo, place)
    target, detail = f"{repo} env {place.environment}", f"só {', '.join(branches)}"
    current = gh.get(path)
    plan = policy_plan(_policies(gh, path) if current is not None else [], branches)
    rule = _branch_rule(current)
    changes = [
        *([f"{rule} → branches listadas"] if rule != "branches listadas" else []),
        *(f"+{name}" for name in plan.missing),
        *(f"-{name}" for name in plan.removed),
    ]
    if current is None:
        return Step("criar", target, detail, partial(_protect, gh, path, branches, current))
    held = holds(current)
    if changes:
        if held:
            detail += f" (mantém {', '.join(held)})"
        detail += f"; {'; '.join(changes)}"
        return Step("atualizar", target, detail, partial(_protect, gh, path, branches, current))
    if held:
        detail = (
            f"{', '.join(held)} travam a automação: um admin precisa removê-los "
            "(o Hermes não remove)"
        )
        return Step("pendente", target, detail)
    return Step("ok", target, detail)


def _foreign_policies(
    gh: GitHubClient, repo: str, place: AppPlace, branches: Sequence[str]
) -> Iterator[Step]:
    """Política de deploy que o Hermes não criou: fica, mas também alcança a chave."""
    path = _env_path(repo, place)
    if gh.get(path) is None:
        return
    for name in policy_plan(_policies(gh, path), branches).foreign:
        detail = (
            "política de deploy não criada pelo Hermes: mantida; ela também lê a chave "
            "(remova à mão se não for intencional)"
        )
        yield Step("pendente", f"{repo} env {place.environment} {name}", detail)


def _has_client_id(gh: GitHubClient, repo: str, place: AppPlace) -> bool:
    org = repo.split("/", 1)[0]
    places = (
        f"/orgs/{org}/actions/variables",
        f"/repos/{repo}/actions/variables",
        f"{_env_path(repo, place)}/variables",
    )
    return any(exists(gh, f"{p}/{place.client_id}") for p in places)


def _missing(gh: GitHubClient, repo: str, place: AppPlace) -> list[str]:
    """O que uma pessoa ainda precisa guardar (nome, nunca valor)."""
    org, missing = repo.split("/", 1)[0], []
    found = exists(gh, f"{_env_path(repo, place)}/secrets/{place.secret}")
    if found is None:
        missing.append(f"conferir o secret {place.secret} (sem permissão: Environments read)")
    elif not found:
        cmd = f"gh secret set {place.secret} --repo {repo} --env {place.environment}"
        missing.append(f"secret {place.secret} ({cmd} < chave.pem)")
    if not _has_client_id(gh, repo, place):
        cmd = f"gh variable set {place.client_id} --org {org} --visibility all"
        missing.append(f"variable {place.client_id} ({cmd})")
    return missing


def _loose_copies(gh: GitHubClient, repo: str, place: AppPlace) -> Iterator[Step]:
    """A chave só pode existir no environment: na org ou no repo, qualquer branch a lê."""
    org = repo.split("/", 1)[0]
    for where in (f"/orgs/{org}", f"/repos/{repo}"):
        if exists(gh, f"{where}/actions/secrets/{place.secret}"):
            detail = f"apague a cópia de {where}: a chave só pode ficar no environment"
            yield Step("pendente", f"{repo} secret {place.secret}", detail)


def _switch(gh: GitHubClient, repo: str, place: AppPlace) -> Step:
    path = f"/repos/{repo}/actions/variables"
    allowed, current = readable(gh, f"{path}/{place.switch}")
    target = f"{repo} variable {place.switch}"
    if not allowed:
        detail = "sem permissão para ver as variables do repo (App: Variables write)"
        return Step("pendente", target, detail)
    if current is not None and current.get("value") == place.environment:
        return Step("ok", target, place.environment)
    body = {"name": place.switch, "value": place.environment}
    method, url = ("POST", path) if current is None else ("PATCH", f"{path}/{place.switch}")
    status = "criar" if current is None else "atualizar"
    detail = "liga a App no workflow"
    if current is not None:
        detail += f" ({current.get('value')!r} → {place.environment!r})"
    return Step(status, target, detail, partial(gh.call, method, url, body))


def app_ready(gh: GitHubClient, repo: str, place: AppPlace, branches: Sequence[str]) -> bool:
    """A App já entrega neste repo: environment protegido, chave, client ID e variable."""
    return (
        _environment(gh, repo, place, branches).status == "ok"
        and not _missing(gh, repo, place)
        and _switch(gh, repo, place).status == "ok"
    )


def app_steps(
    gh: GitHubClient, repo: str, place: AppPlace, branches: Sequence[str]
) -> Iterator[Step]:
    """Environment protegido, o que falta guardar e a variable que liga a App."""
    yield _environment(gh, repo, place, branches)
    yield from _foreign_policies(gh, repo, place, branches)
    yield from _loose_copies(gh, repo, place)
    missing = _missing(gh, repo, place)
    if missing:
        yield Step("pendente", f"{repo} {place.label}", "falta " + "; ".join(missing))
    else:
        yield _switch(gh, repo, place)


def _pat_places(gh: GitHubClient, org: str, repos: Sequence[str]) -> dict[str, bool | None]:
    """Onde o PAT está (``True``) ou não deu para conferir (``None``)."""
    paths = [f"/orgs/{org}", *(f"/repos/{repo}" for repo in repos)]
    seen = {p: exists(gh, f"{p}/actions/secrets/{PAT_SECRET}") for p in paths}
    return {p: found for p, found in seen.items() if found is not False}


def pat_steps(
    gh: GitHubClient, org: str, repos: Sequence[str], allowed: bool, not_ready: Sequence[str]
) -> Iterator[Step]:
    """Situação do PAT de reserva e, com ele desligado, o que falta para viver sem ele."""
    found = _pat_places(gh, org, repos)
    target = f"secret {PAT_SECRET}"
    if allowed:
        detail = "reserva disponível" if True in found.values() else "sem reserva (opcional)"
        yield Step("ok", target, detail)
        return
    for place, seen in found.items():
        detail = f"apague de {place} e revogue o PAT: enquanto existir, continua alcançável"
        if seen is None:
            detail = f"sem permissão para conferir {place}: confira à mão"
        yield Step("pendente", target, detail)
    for repo in not_ready:
        yield Step("pendente", f"{repo} token", "sem App pronta e permitir_pat: false")
