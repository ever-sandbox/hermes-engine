"""Casos de uso ``hermes apps criar`` e ``hermes apps conferir``."""

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from hermes.adapters.app_setup import AppKey, AppStore
from hermes.adapters.github import GitHubClient, GitHubError
from hermes.domain.github_apps import AppSpec

__all__ = ["AppSource", "KeyLostError", "check_app", "create_app", "lost_key_help", "register_app"]

CODE_SECONDS = 55 * 60
"""O código que o GitHub manda vale uma hora."""


class KeyLostError(RuntimeError):
    """O App pode já existir no GitHub, mas a chave dele não chegou."""


@dataclass(frozen=True)
class AppSource:
    """De onde vem o App novo: a confirmação no navegador e a troca do código pela chave."""

    ask: Callable[[AppSpec], str]
    convert: Callable[[str], Mapping[str, Any]]


def lost_key_help(spec: AppSpec, org: str) -> str:
    """O que fazer quando o App foi criado no GitHub e a chave não foi gravada."""
    return (
        f"o App {spec.name!r} pode já existir sem a chave aqui. Não crie outro: em "
        f"https://github.com/organizations/{org}/settings/apps abra o App, gere uma chave privada "
        "(Generate a private key) e registre-o:\n"
        f"  hermes apps registrar {org} --config hermes-org.yml --app {spec.key} "
        "--id <App ID> --pem <arquivo.pem>\n"
        "Se ele não estiver na lista, rode o criar de novo."
    )


def _code(store: AppStore, spec: AppSpec, org: str, source: AppSource) -> str:
    """Código desta criação, ou o de uma interrompida que ainda vale."""
    saved = store.code(spec.key)
    if saved is not None and saved[1] < CODE_SECONDS:
        return saved[0]
    if saved is not None:
        store.drop_code(spec.key)
        raise KeyLostError(lost_key_help(spec, org))
    code = source.ask(spec)
    store.save_code(spec.key, code)
    return code


def create_app(
    store: AppStore, spec: AppSpec, org: str, source: AppSource
) -> tuple[list[str], str | None]:
    """Cria o App, se ainda não existe; devolve as linhas e a página de instalação.

    Interrompido depois da confirmação no navegador, o próximo ``criar`` termina."""
    if store.load(spec.key) is not None:
        return [f"{spec.key}: já criado (a chave está em {store.root}); nada a fazer"], None
    orphan = store.orphan(spec.key)
    if orphan is not None:
        raise KeyLostError(f"há uma chave sem o App ID em {orphan}: {lost_key_help(spec, org)}")
    code = _code(store, spec, org, source)
    try:
        data = source.convert(code)
    except GitHubError as error:
        if error.status is None or error.status >= 500 or error.status in (403, 429):
            msg = f"{error}; o código ficou guardado: rode o criar de novo em até uma hora"
            raise GitHubError(msg, error.status) from error
        store.drop_code(spec.key)
        raise KeyLostError(f"{error}: {lost_key_help(spec, org)}") from error
    store.save(spec.key, data)
    lines = [
        f"{spec.key}: criado (App ID {data['id']}, {data['slug']})",
        f"  instale só em: {', '.join(spec.repos) or '(nenhum repositório)'}",
    ]
    return lines, f"https://github.com/apps/{data['slug']}/installations/new"


def register_app(
    store: AppStore,
    spec: AppSpec,
    org: str,
    key: AppKey | None,
    client: Callable[[AppKey], GitHubClient],
) -> list[str]:
    """Registra um App que já existe, ou atualiza o nome de um já registrado (``key`` nula).

    Só grava depois de o GitHub aceitar a chave como sendo daquele App, nesta org."""
    known = store.load(spec.key)
    key = key or known
    if key is None:
        msg = f"{spec.key}: nenhum App registrado; informe --id e --pem"
        raise ValueError(msg)
    if known is not None and known.app_id != key.app_id:
        msg = f"{spec.key}: já registrado com o App ID {known.app_id}; mova a chave antes de trocar"
        raise ValueError(msg)
    app = client(key).get("/app") or {}
    owner = str((app.get("owner") or {}).get("login", ""))
    if int(app.get("id") or 0) != key.app_id or owner.lower() != org.lower():
        msg = f"{spec.key}: a chave não é do App {key.app_id} da org {org}"
        raise ValueError(msg)
    before = store.info(spec.key)["slug"] if known is not None else None
    pem = key.pem.read_text(encoding="utf-8")
    store.save(spec.key, {**{k: app[k] for k in ("id", "slug", "client_id")}, "pem": pem})
    renamed = f" (antes {before})" if before not in (None, app["slug"]) else ""
    return [
        f"{spec.key}: registrado {app.get('name')!r}, App ID {app['id']}, {app['slug']}{renamed}",
        f"  client ID (variable): {app['client_id']}",
        *_permissions(spec, app.get("permissions") or {}, "App"),
    ]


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
