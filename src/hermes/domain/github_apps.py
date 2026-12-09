"""Os GitHub Apps do Hermes: nome padrão, permissões mínimas e onde cada um é instalado.

São três, e não um: quem obtiver a chave de um App só consegue o que aquele App pode fazer.
"""

from collections.abc import Collection, Mapping
from dataclasses import dataclass, replace

__all__ = [
    "APPS",
    "DEFAULT_PREFIX",
    "NAME_LIMIT",
    "AppSpec",
    "app_specs",
    "manifest",
    "name_problem",
]

NAME_LIMIT = 34
"""Limite do GitHub para o nome de um App (o nome é único no GitHub inteiro)."""
DEFAULT_PREFIX = "Hermes"


@dataclass(frozen=True)
class AppSpec:
    """Um App: chave usada no CLI, nome, para que serve, permissões e repositórios."""

    key: str
    name: str
    purpose: str
    permissions: Mapping[str, str]
    repos: tuple[str, ...] = ()


APPS: tuple[AppSpec, ...] = (
    AppSpec(
        "entrega",
        "Entrega",
        "Abre PRs de promocao, rollback e hotfix; cria tags e Releases.",
        {"contents": "write", "members": "read", "metadata": "read", "pull_requests": "write"},
    ),
    AppSpec(
        "governanca",
        "Governanca",
        "Aplica o hermes-org.yml: rulesets, environments e variables.",
        {
            "actions": "read",
            "actions_variables": "write",
            "administration": "write",
            "contents": "write",
            "environments": "read",
            "metadata": "read",
            "organization_actions_variables": "write",
            "organization_secrets": "read",
            "pull_requests": "write",
            "secrets": "read",
            "workflows": "write",
        },
    ),
    AppSpec(
        "leitura",
        "Leitura",
        "Le os times da org, o hermes-org.yml e o codigo do engine no CI.",
        {"contents": "read", "members": "read", "metadata": "read"},
    ),
)


def name_problem(name: str) -> str | None:
    """Por que o nome não serve (``None`` = serve)."""
    if not name.strip() or name != name.strip():
        return "o nome não pode ser vazio nem começar ou terminar com espaço"
    if len(name) > NAME_LIMIT:
        return f"o nome {name!r} tem {len(name)} caracteres (máx. {NAME_LIMIT})"
    if not name.isascii() or not name.isprintable():
        return f"use só letras sem acento, números, espaço e hífen em {name!r}"
    return None


def app_specs(
    governed: Collection[str],
    engine_repo: str,
    prefix: str = DEFAULT_PREFIX,
    names: Mapping[str, str] | None = None,
    delivery: Collection[str] | None = None,
) -> tuple[AppSpec, ...]:
    """Os Apps desta org. A Entrega nunca entra no engine nem no ``.github``."""
    engine = engine_repo.rsplit("/", maxsplit=1)[-1]
    blocked = {engine, ".github"}
    chosen = governed if delivery is None else delivery
    repos = {
        "entrega": tuple(sorted(set(chosen) - blocked)),
        "governanca": tuple(sorted({*governed, ".github"})),
        "leitura": tuple(sorted({".github", engine})),  # o engine: privado ou interno também
    }
    custom = names or {}
    return tuple(
        replace(a, name=custom.get(a.key) or f"{prefix} {a.name}".strip(), repos=repos[a.key])
        for a in APPS
    )


def manifest(spec: AppSpec, homepage: str, redirect_url: str) -> dict[str, object]:
    """Manifesto do App: privado, sem webhook e sem eventos."""
    return {
        "name": spec.name,
        "url": homepage,
        "description": spec.purpose,
        "public": False,
        "redirect_url": redirect_url,
        "default_events": [],
        "hook_attributes": {"url": "https://example.invalid/", "active": False},
        "default_permissions": dict(spec.permissions),
    }
