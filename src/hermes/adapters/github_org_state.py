"""Coleta, só leitura (GET), do estado da org no GitHub para as políticas (``estado.json`` v1).

Mapeia as respostas da API REST para o contrato das políticas, sem nenhuma regra: o que a API
não devolve (403, campo ausente) vira ``None`` e nunca é inventado. Quem julga é o OPA.
"""

from collections.abc import Callable
from functools import partial
from typing import Any
from urllib.parse import quote

from hermes.adapters.github import GitHubClient, GitHubError
from hermes.adapters.yaml_loader import ContractError, load_yaml

__all__ = ["collect_org_state", "workflow_uses"]

Json = dict[str, Any]

_ORG_FIELDS = (
    "default_repository_permission",
    "members_can_create_repositories",
    "members_can_create_private_repositories",
    "members_can_create_internal_repositories",
    "members_can_create_public_repositories",
    "members_can_fork_private_repositories",
)
_PACKAGE_TYPES = ("container", "npm", "maven", "nuget")
_CODEOWNERS = ("CODEOWNERS", ".github/CODEOWNERS", "docs/CODEOWNERS")
_WORKFLOWS_DIR = ".github/workflows"
_NO_FILES: Json = {"readme": False, "codeowners": False, "gitignore": False}


def _fetch(read: Callable[[], Any], absent: Any = None) -> Any:
    """Lê da API: 404/409 (não existe, repo vazio) → ``absent``; 403 (sem acesso) → ``None``."""
    try:
        found = read()
    except GitHubError as exc:
        if exc.status == 409:
            return absent
        if exc.status == 403:
            return None
        raise
    return absent if found is None else found


def _exists(gh: GitHubClient, path: str) -> bool | None:
    """O arquivo existe? ``None`` se o token não puder ver."""
    found = _fetch(lambda: gh.get(path), absent=False)
    return None if found is None else found is not False


def _org(gh: GitHubClient, org: str) -> Json:
    raw = _fetch(lambda: gh.get(f"/orgs/{org}"))
    if not isinstance(raw, dict):
        msg = f"org {org} não encontrada ou sem acesso (confira o GH_TOKEN)"
        raise GitHubError(msg)
    owners = _fetch(lambda: gh.get_all(f"/orgs/{org}/members?role=admin"))
    perms = _fetch(lambda: gh.get(f"/orgs/{org}/actions/permissions")) or {}
    workflow = _fetch(lambda: gh.get(f"/orgs/{org}/actions/permissions/workflow")) or {}
    return {
        "login": raw.get("login", org),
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
    teams = _fetch(lambda: gh.get_all(f"/orgs/{org}/teams"), absent=[])
    if teams is None:
        return None
    return sorted(({"slug": t["slug"], "nome": t.get("name")} for t in teams), key=_slug)


def _slug(item: Json) -> str:
    return str(item["slug"])


def _packages(gh: GitHubClient, org: str) -> list[Json] | None:
    found: list[Json] = []
    readable = False
    for kind in _PACKAGE_TYPES:
        path = f"/orgs/{org}/packages?package_type={kind}"
        packages = _fetch(partial(gh.get_all, path), absent=[])
        if packages is None:
            continue
        readable = True
        found.extend(
            {
                "nome": p.get("name"),
                "tipo": p.get("package_type", kind),
                "visibilidade": p.get("visibility"),
                "repositorio": (p.get("repository") or {}).get("name"),
            }
            for p in packages
        )
    return found if readable else None


def workflow_uses(text: str, source: str) -> list[str] | None:
    """Valores de ``uses`` (jobs reutilizáveis e passos), na ordem, sem repetir; ``None`` se
    o YAML não puder ser lido."""
    try:
        data = load_yaml(text, source)
    except ContractError:
        return None
    jobs = data.get("jobs") if isinstance(data, dict) else None
    uses: list[str] = []
    for job in jobs.values() if isinstance(jobs, dict) else ():
        if not isinstance(job, dict):
            continue
        raw_steps = job.get("steps")
        steps: list[Any] = raw_steps if isinstance(raw_steps, list) else []
        candidates = [job.get("uses"), *(s.get("uses") for s in steps if isinstance(s, dict))]
        for value in candidates:
            if isinstance(value, str) and value not in uses:
                uses.append(value)
    return uses


def _workflows(gh: GitHubClient, slug: str) -> list[Json] | None:
    listing = _fetch(lambda: gh.get(f"/repos/{slug}/contents/{_WORKFLOWS_DIR}"), absent=[])
    if not isinstance(listing, list):
        return None if listing is None else []
    result: list[Json] = []
    for entry in sorted(listing, key=lambda e: str(e.get("path"))):
        path = str(entry.get("path"))
        if entry.get("type") != "file" or not path.endswith((".yml", ".yaml")):
            continue
        found = _fetch(partial(gh.read_file, slug, path))
        usos = None if found is None else workflow_uses(found[0], f"{slug}:{path}")
        result.append({"caminho": path, "usos": usos})
    return result


def _files(gh: GitHubClient, slug: str) -> Json:
    owners = [_exists(gh, f"/repos/{slug}/contents/{p}") for p in _CODEOWNERS]
    codeowners = True if True in owners else (None if None in owners else False)
    return {
        "readme": _exists(gh, f"/repos/{slug}/readme"),
        "codeowners": codeowners,
        "gitignore": _exists(gh, f"/repos/{slug}/contents/.gitignore"),
    }


def _branch_rules(rules: list[Json]) -> Json:
    """Regras efetivas do branch (``GET /rules/branches/{b}``) no formato do contrato."""
    params = [r.get("parameters") or {} for r in rules if r.get("type") == "pull_request"]
    kinds = {r.get("type") for r in rules}
    checks = {
        str(c.get("context"))
        for r in rules
        if r.get("type") == "required_status_checks"
        for c in (r.get("parameters") or {}).get("required_status_checks", [])
    }
    return {
        "pr_obrigatorio": bool(params),
        "aprovacoes": max(
            (int(p.get("required_approving_review_count", 0)) for p in params), default=0
        ),
        "code_owners": any(p.get("require_code_owner_review") for p in params),
        "descarta_aprovacoes": any(p.get("dismiss_stale_reviews_on_push") for p in params),
        "conversas_resolvidas": any(p.get("required_review_thread_resolution") for p in params),
        "bloqueia_force_push": "non_fast_forward" in kinds,
        "bloqueia_exclusao": "deletion" in kinds,
        "checks_obrigatorios": sorted(checks),
    }


def _environments(gh: GitHubClient, slug: str) -> list[Json] | None:
    found = _fetch(lambda: gh.get(f"/repos/{slug}/environments?per_page=100"))
    if not isinstance(found, dict):
        return None
    return [
        {
            "nome": env.get("name"),
            "revisores": sum(
                len(rule.get("reviewers") or [])
                for rule in env.get("protection_rules") or []
                if rule.get("type") == "required_reviewers"
            ),
        }
        for env in found.get("environments") or []
    ]


def _security(gh: GitHubClient, slug: str, raw: Json) -> Json:
    analysis = raw.get("security_and_analysis")

    def enabled(key: str) -> bool | None:
        if not isinstance(analysis, dict) or not isinstance(analysis.get(key), dict):
            return None
        return bool(analysis[key].get("status") == "enabled")

    return {
        "secret_scanning": enabled("secret_scanning"),
        "push_protection": enabled("secret_scanning_push_protection"),
        "dependabot_alerts": _vulnerability_alerts(gh, slug),
        "dependabot_security_updates": enabled("dependabot_security_updates"),
    }


def _vulnerability_alerts(gh: GitHubClient, slug: str) -> bool | None:
    """204 ligado, 404 desligado, 403 não verificável; outro código é falha da API."""
    path = f"/repos/{slug}/vulnerability-alerts"
    code = gh.probe(path)
    if code in {200, 204, 404, 403}:
        return None if code == 403 else code != 404
    msg = f"GitHub GET {path}: HTTP {code}"
    raise GitHubError(msg, code)


def _repo(gh: GitHubClient, org: str, listed: Json) -> Json:
    name = str(listed["name"])
    slug = f"{org}/{name}"
    raw = _fetch(lambda: gh.get(f"/repos/{slug}")) or listed
    branches = _fetch(lambda: gh.get_all(f"/repos/{slug}/branches"), absent=[])
    names = None if branches is None else [str(b["name"]) for b in branches]
    empty = None if names is None else not names
    default = raw.get("default_branch")
    rules = None
    if not empty and default:
        rules = _fetch(lambda: gh.get_all(f"/repos/{slug}/rules/branches/{quote(default)}"))
    collaborators = _fetch(lambda: gh.get_all(f"/repos/{slug}/collaborators?affiliation=direct"))
    return {
        "nome": name,
        "visibilidade": raw.get("visibility"),
        "arquivado": raw.get("archived"),
        "vazio": empty,
        "descricao": raw.get("description"),
        "branch_padrao": default,
        "pushed_at": raw.get("pushed_at"),
        "arquivos": dict(_NO_FILES) if empty else _files(gh, slug),
        "colaboradores_diretos": None
        if collaborators is None
        else sorted(c["login"] for c in collaborators),
        "branches": names,
        "regras_branch_padrao": None if rules is None else _branch_rules(rules),
        "workflows": [] if empty else _workflows(gh, slug),
        "environments": _environments(gh, slug),
        "seguranca": _security(gh, slug, raw),
    }


def collect_org_state(gh: GitHubClient, org: str, collected_at: str) -> Json:
    """Estado da org no contrato ``estado.json`` v1 (repos ordenados por nome)."""
    listed = _fetch(lambda: gh.get_all(f"/orgs/{org}/repos?type=all"))
    if listed is None:
        msg = f"sem acesso à lista de repositórios da org {org}"
        raise GitHubError(msg)
    return {
        "version": 1,
        "coletado_em": collected_at,
        "org": _org(gh, org),
        "times": _teams(gh, org),
        "pacotes": _packages(gh, org),
        "repos": [_repo(gh, org, r) for r in sorted(listed, key=lambda r: str(r["name"]))],
    }
