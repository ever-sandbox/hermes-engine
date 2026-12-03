"""Casos de uso ``hermes apps criar`` e ``hermes apps conferir``."""

from collections.abc import Callable, Mapping
from typing import Any

from hermes.adapters.app_setup import AppKey, AppStore
from hermes.adapters.github import GitHubClient
from hermes.domain.github_apps import AppSpec

__all__ = ["check_app", "create_app"]

Create = Callable[[AppSpec], Mapping[str, Any]]


def create_app(store: AppStore, spec: AppSpec, create: Create) -> tuple[list[str], str | None]:
    """Cria o App, se ainda não existe; devolve as linhas e a página de instalação."""
    if store.load(spec.key) is not None:
        return [f"{spec.key}: já criado (a chave está em {store.root}); nada a fazer"], None
    data = create(spec)
    store.save(spec.key, data)
    lines = [
        f"{spec.key}: criado (App ID {data['id']}, {data['slug']})",
        f"  instale só em: {', '.join(spec.repos) or '(nenhum repositório)'}",
    ]
    return lines, f"https://github.com/apps/{data['slug']}/installations/new"


def check_app(
    store: AppStore, spec: AppSpec, org: str, client: Callable[[AppKey], GitHubClient]
) -> list[str]:
    """Diferenças entre o App real e o esperado (vazio = confere)."""
    key = store.load(spec.key)
    if key is None:
        return [f"{spec.key}: ainda não criado"]
    gh = client(key)
    app = gh.get("/app") or {}
    problems = _permissions(spec, app.get("permissions") or {}, "App")
    found = gh.get(f"/orgs/{org}/installation")
    if found is None:
        return [*problems, f"{spec.key}: não está instalado na org {org}"]
    if found.get("suspended_at"):
        problems.append(f"{spec.key}: instalação suspensa")
    problems += _permissions(spec, found.get("permissions") or {}, "instalação")
    if found.get("repository_selection") != "selected":
        problems.append(f"{spec.key}: instalado em todos os repositórios; escolha só os da lista")
    return problems + _repos(spec, _installed(gh, int(found["id"])))


def _permissions(spec: AppSpec, real: Mapping[str, str], where: str) -> list[str]:
    wrong = sorted(
        f"{name}: {real.get(name, 'nenhuma')} (esperado {spec.permissions.get(name, 'nenhuma')})"
        for name in {*real, *spec.permissions}
        if real.get(name) != spec.permissions.get(name)
    )
    return [f"{spec.key}: permissões ({where}) diferem: {'; '.join(wrong)}"] if wrong else []


def _installed(gh: GitHubClient, installation: int) -> set[str]:
    path = f"/app/installations/{installation}/access_tokens"
    token = gh.call("POST", path, {"permissions": {"metadata": "read"}})["token"]
    inst, names, page = GitHubClient(token), set[str](), 1
    try:
        while True:
            answer = inst.get(f"/installation/repositories?per_page=100&page={page}") or {}
            batch = answer.get("repositories") or []
            names |= {str(r["name"]) for r in batch}
            if len(batch) < 100:
                return names
            page += 1
    finally:
        inst.call("DELETE", "/installation/token")


def _repos(spec: AppSpec, real: set[str]) -> list[str]:
    extra, missing = sorted(real - set(spec.repos)), sorted(set(spec.repos) - real)
    problems = [f"{spec.key}: instalado a mais em {', '.join(extra)}"] if extra else []
    return problems + ([f"{spec.key}: falta instalar em {', '.join(missing)}"] if missing else [])
