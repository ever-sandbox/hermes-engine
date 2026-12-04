"""Coleta, só leitura (GET), do estado da org no GitHub para as políticas (``estado.json`` v2).

Mapeia as respostas da API REST para o contrato das políticas, sem nenhuma regra: o que a API
não devolve (403, campo ausente) vira ``None`` e nunca é inventado. A seção ``coleta`` diz o que
ficou de fora (repos que o token não vê, pacotes não lidos). Quem julga é o OPA.
"""

from functools import partial

from hermes.adapters.github import GitHubClient, GitHubError
from hermes.adapters.github_branch_rules import branch_rules
from hermes.adapters.github_fetch import Json, fetch, fetch_list
from hermes.adapters.github_workflow_uses import (
    own_references,
    repo_actions,
    repo_workflows,
    workflow_uses,
)

__all__ = ["collect_org_state", "workflow_uses"]

_ORG_FIELDS = (
    "default_repository_permission",
    "members_can_create_repositories",
    "members_can_create_private_repositories",
    "members_can_create_internal_repositories",
    "members_can_create_public_repositories",
    "members_can_fork_private_repositories",
)
_PACKAGE_TYPES = ("container", "docker", "npm", "maven", "nuget", "rubygems")
_CODEOWNERS = ("CODEOWNERS", ".github/CODEOWNERS", "docs/CODEOWNERS")
_NO_FILES: Json = {"readme": False, "codeowners": False, "gitignore": False}


def _exists(gh: GitHubClient, path: str, absent: bool | None) -> bool | None:
    """O arquivo existe? ``None`` se o token não puder ver (``absent``: resposta para 404)."""
    found = fetch(lambda: gh.get(path), absent=False)
    return absent if found is False else (None if found is None else True)


def _org_raw(gh: GitHubClient, org: str) -> Json:
    raw = fetch(lambda: gh.get(f"/orgs/{org}"))
    if not isinstance(raw, dict):
        msg = f"org {org} não encontrada ou sem acesso (confira o GH_TOKEN)"
        raise GitHubError(msg)
    return raw


def _sees_all(raw: Json) -> bool:
    """A API só devolve as configurações da org a quem a administra.

    Sem isso, listas de membros e times vêm incompletas (sem os ocultos), sem erro nenhum.
    """
    return raw.get("default_repository_permission") is not None


def _org(gh: GitHubClient, org: str, raw: Json) -> Json:
    owners = fetch_list(gh, f"/orgs/{org}/members?role=admin") if _sees_all(raw) else None
    perms = fetch(lambda: gh.get(f"/orgs/{org}/actions/permissions")) or {}
    workflow = fetch(lambda: gh.get(f"/orgs/{org}/actions/permissions/workflow")) or {}
    return {
        "login": raw.get("login", org),
        "plano": (raw.get("plan") or {}).get("name"),
        **{key: raw.get(key) for key in _ORG_FIELDS},
        "owners": None if owners is None else sorted(m["login"] for m in owners),
        "actions": {
            "default_workflow_permissions": workflow.get("default_workflow_permissions"),
            "can_approve_pull_request_reviews": workflow.get("can_approve_pull_request_reviews"),
            "allowed_actions": perms.get("allowed_actions"),
            "sha_pinning_required": perms.get("sha_pinning_required"),
        },
    }


def _teams(gh: GitHubClient, org: str) -> list[Json] | None:
    teams = fetch_list(gh, f"/orgs/{org}/teams")
    if teams is None:
        return None
    return sorted(({"slug": t["slug"], "nome": t.get("name")} for t in teams), key=_slug)


def _slug(item: Json) -> str:
    return str(item["slug"])


def _packages(gh: GitHubClient, org: str) -> tuple[list[Json] | None, list[str]]:
    """Pacotes lidos (``None`` se nenhum tipo) e os tipos que o token não conseguiu ler."""
    found: list[Json] = []
    unread: list[str] = []
    for kind in _PACKAGE_TYPES:
        packages = fetch_list(gh, f"/orgs/{org}/packages?package_type={kind}")
        if packages is None:
            unread.append(kind)
            continue
        found.extend(
            {
                "nome": p.get("name"),
                "tipo": p.get("package_type", kind),
                "visibilidade": p.get("visibility"),
                "repositorio": (p.get("repository") or {}).get("name"),
            }
            for p in packages
        )
    return (None if len(unread) == len(_PACKAGE_TYPES) else found), unread


def _files(gh: GitHubClient, slug: str, absent: bool | None) -> Json:
    owners = [_exists(gh, f"/repos/{slug}/contents/{p}", absent) for p in _CODEOWNERS]
    codeowners = True if True in owners else (None if None in owners else False)
    return {
        "readme": _exists(gh, f"/repos/{slug}/readme", absent),
        "codeowners": codeowners,
        "gitignore": _exists(gh, f"/repos/{slug}/contents/.gitignore", absent),
    }


def _environment(raw: Json) -> Json:
    reviews = [
        r for r in raw.get("protection_rules") or [] if r.get("type") == "required_reviewers"
    ]
    return {
        "nome": raw.get("name"),
        "revisores": sum(len(r.get("reviewers") or []) for r in reviews),
        "impede_autoaprovacao": all(r.get("prevent_self_review") is True for r in reviews)
        if reviews
        else None,
        "admins_podem_pular": raw.get("can_admins_bypass"),
    }


def _environments(gh: GitHubClient, slug: str) -> list[Json] | None:
    found: list[Json] = []
    page = 1
    while True:
        path = f"/repos/{slug}/environments?per_page=100&page={page}"
        raw = fetch(partial(gh.get, path))
        if not isinstance(raw, dict):
            return None
        items = raw.get("environments") or []
        found += [_environment(env) for env in items]
        if len(items) < 100:
            return found
        page += 1


def _security(gh: GitHubClient, slug: str, raw: Json) -> Json:
    analysis = raw.get("security_and_analysis")

    def enabled(key: str) -> bool | None:
        if not isinstance(analysis, dict) or not isinstance(analysis.get(key), dict):
            return None
        return bool(analysis[key].get("status") == "enabled")

    return {
        "secret_scanning": enabled("secret_scanning"),
        "push_protection": enabled("secret_scanning_push_protection"),
        "dependabot_alerts": _vulnerability_alerts(gh, slug, raw),
        "dependabot_security_updates": enabled("dependabot_security_updates"),
    }


def _vulnerability_alerts(gh: GitHubClient, slug: str, raw: Json) -> bool | None:
    """204 ligado, 404 desligado, 403 não verificável; outro código é falha da API.

    Sem ser administrador do repositório o 404 também quer dizer "sem acesso".
    """
    path = f"/repos/{slug}/vulnerability-alerts"
    code = gh.probe(path)
    if code in {200, 204}:
        return True
    if code == 404:
        return None if (raw.get("permissions") or {}).get("admin") is False else False
    if code == 403:
        return None
    msg = f"GitHub GET {path}: HTTP {code}"
    raise GitHubError(msg, code)


def _content(gh: GitHubClient, slug: str, default: str | None, names: list[str] | None) -> Json:
    """O que depende de ler o código. Sem ler as branches, 404 pode ser falta de acesso."""
    if names == []:
        return {"arquivos": dict(_NO_FILES), "workflows": [], "actions": []}
    known = names is not None
    return {
        "arquivos": _files(gh, slug, False if known else None),
        "workflows": repo_workflows(gh, slug, [] if known else None),
        "actions": repo_actions(gh, slug, default) if default else None,
    }


def _repo(gh: GitHubClient, org: str, listed: Json) -> Json:
    name = str(listed["name"])
    slug = f"{org}/{name}"
    raw = fetch(lambda: gh.get(f"/repos/{slug}")) or listed
    branches = fetch_list(gh, f"/repos/{slug}/branches")
    names = None if branches is None else [str(b["name"]) for b in branches]
    empty = None if names is None else not names
    default = raw.get("default_branch")
    collaborators = fetch_list(gh, f"/repos/{slug}/collaborators?affiliation=direct")
    return {
        "nome": name,
        "visibilidade": raw.get("visibility"),
        "arquivado": raw.get("archived"),
        "vazio": empty,
        "descricao": raw.get("description"),
        "branch_padrao": default,
        "pushed_at": raw.get("pushed_at"),
        "colaboradores_diretos": None
        if collaborators is None
        else sorted(c["login"] for c in collaborators),
        "branches": names,
        "regras_branch_padrao": branch_rules(gh, slug, default, empty is True) if default else None,
        **_content(gh, slug, default, names),
        "environments": _environments(gh, slug),
        "seguranca": _security(gh, slug, raw),
    }


def _total(raw: Json) -> int | None:
    """Repositórios que a org diz ter; ``None`` se a API não contou os privados."""
    public, private = raw.get("public_repos"), raw.get("total_private_repos")
    return public + private if isinstance(public, int) and isinstance(private, int) else None


def collect_org_state(gh: GitHubClient, org: str, collected_at: str) -> Json:
    """Estado da org no contrato ``estado.json`` v2 (repos ordenados por nome)."""
    raw = _org_raw(gh, org)
    listed = fetch_list(gh, f"/orgs/{org}/repos?type=all")
    if listed is None:
        msg = f"sem acesso à lista de repositórios da org {org}"
        raise GitHubError(msg)
    repos = [_repo(gh, org, r) for r in sorted(listed, key=lambda r: str(r["name"]))]
    packages, unread = _packages(gh, org)
    return {
        "version": 2,
        "coletado_em": collected_at,
        "coleta": {
            "repos_total": _total(raw),
            "repos_coletados": len(repos),
            "visao_de_administrador": _sees_all(raw),
            "pacotes_nao_lidos": unread,
        },
        "org": _org(gh, org, raw),
        "times": _teams(gh, org) if _sees_all(raw) else None,
        "pacotes": packages,
        "repos": repos,
        "referencias": own_references(gh, org, repos),
    }
