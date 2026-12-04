"""Coleta do estado da org (estado.json v2) com um GitHub falso, sem rede."""

from typing import Any

import pytest

from hermes.adapters.github import GitHubClient, GitHubError
from hermes.adapters.github_org_state import collect_org_state, workflow_uses

NOW = "2026-11-30T12:00:00Z"
CI_YML = """name: ci
on: [push]
jobs:
  build:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@11d5960a326750d5838078e36cf38b85af677262
      - run: echo oi
      - uses: ./.github/actions/x
      - uses: actions/checkout@11d5960a326750d5838078e36cf38b85af677262
  hermes:
    uses: acme/eng/.github/workflows/ci.yml@hermes/v1.0.0
"""

ACTION_YML = """runs:
  using: composite
  steps:
    - uses: terceiro/x@v1
    - run: echo oi
  image: docker://alpine:3.20
"""
PACKAGE_TYPES = ("container", "docker", "npm", "maven", "nuget", "rubygems")
RULESET_MAIN = {
    "origem": "ruleset",
    "nome": "hermes-main",
    "bypass": [{"tipo": "Integration", "id": 7, "modo": "always"}],
    "pr_obrigatorio": True,
    "aprovacoes": 1,
    "code_owners": False,
    "descarta_aprovacoes": True,
    "conversas_resolvidas": False,
    "bloqueia_force_push": True,
    "bloqueia_exclusao": False,
    "checks": [{"contexto": "Hermes CI", "app_id": 15368}],
}
RULESET_OUTRO = {
    "origem": "ruleset",
    "nome": "outro",
    "bypass": None,
    "pr_obrigatorio": False,
    "aprovacoes": 0,
    "code_owners": False,
    "descarta_aprovacoes": False,
    "conversas_resolvidas": False,
    "bloqueia_force_push": False,
    "bloqueia_exclusao": True,
    "checks": [],
}


def forbidden(path: str) -> GitHubError:
    return GitHubError(f"GitHub GET {path}: HTTP 403", 403)


class FakeGitHub(GitHubClient):
    """``state[path]``: resposta; uma ``GitHubError`` no lugar é levantada; ausente = 404."""

    def __init__(self, state: dict[str, Any]) -> None:
        super().__init__(token="x")
        object.__setattr__(self, "state", state)
        object.__setattr__(self, "calls", [])

    def _answer(self, path: str) -> Any:
        self.calls.append(path)  # type: ignore[attr-defined]
        found = self.state.get(path)  # type: ignore[attr-defined]
        if isinstance(found, GitHubError):
            raise found
        return found

    def get(self, path: str) -> Any:
        return self._answer(path)

    def get_all(self, path: str) -> list[Any] | None:
        found = self._answer(path)
        return None if found is None else list(found)

    def probe(self, path: str) -> int:
        return int(self.state.get(f"probe:{path}", 404))  # type: ignore[attr-defined]

    def read_file(self, repo: str, path: str) -> tuple[str, str] | None:
        found = self._answer(f"/repos/{repo}/contents/{path}")
        return None if found is None else (found["text"], "sha")

    def call(self, method: str, path: str, body: Any = None) -> Any:
        raise AssertionError(f"coleta não pode escrever: {method} {path}")


def _org_state() -> dict[str, Any]:
    return {
        "/orgs/acme": {
            "login": "acme",
            "public_repos": 0,
            "total_private_repos": 2,
            "plan": {"name": "team"},
            "default_repository_permission": "read",
            "members_can_create_repositories": False,
            "members_can_fork_private_repositories": True,
        },
        "/orgs/acme/members?role=admin": [{"login": "bia"}, {"login": "ana"}],
        "/orgs/acme/actions/permissions": {"allowed_actions": "selected"},
        "/orgs/acme/actions/permissions/workflow": {
            "default_workflow_permissions": "read",
            "can_approve_pull_request_reviews": False,
        },
        "/orgs/acme/teams": [{"slug": "vendas-loja-devs", "name": "vendas-loja-devs"}],
        "/orgs/acme/packages?package_type=container": [
            {
                "name": "loja-api",
                "package_type": "container",
                "visibility": "private",
                "repository": {"name": "vendas-loja-api"},
            },
            {"name": "solto", "package_type": "container", "visibility": "public"},
        ],
        "/orgs/acme/packages?package_type=npm": forbidden("npm"),
        **{f"/orgs/acme/packages?package_type={k}": [] for k in ("docker", "maven", "nuget")},
        "/orgs/acme/repos?type=all": [{"name": "vendas-loja-api"}, {"name": "vazio"}],
    }


def _repo_state() -> dict[str, Any]:
    r = "/repos/acme/vendas-loja-api"
    return {
        r: {
            "name": "vendas-loja-api",
            "visibility": "private",
            "archived": False,
            "description": "API da loja",
            "default_branch": "main",
            "pushed_at": "2026-11-20T10:00:00Z",
            "security_and_analysis": {
                "secret_scanning": {"status": "enabled"},
                "secret_scanning_push_protection": {"status": "disabled"},
            },
        },
        f"{r}/branches": [{"name": "main"}, {"name": "feature/x"}],
        f"{r}/rules/branches/main": [
            {
                "type": "pull_request",
                "parameters": {
                    "required_approving_review_count": 1,
                    "dismiss_stale_reviews_on_push": True,
                    "require_code_owner_review": False,
                    "required_review_thread_resolution": False,
                },
                "ruleset_id": 1,
            },
            {"type": "non_fast_forward", "ruleset_id": 1},
            {"type": "deletion", "ruleset_id": 2},
            {
                "type": "required_status_checks",
                "parameters": {
                    "required_status_checks": [{"context": "Hermes CI", "integration_id": 15368}]
                },
                "ruleset_id": 1,
            },
        ],
        f"{r}/rulesets/1": {
            "name": "hermes-main",
            "bypass_actors": [
                {"actor_type": "Integration", "actor_id": 7, "bypass_mode": "always"}
            ],
        },
        f"{r}/rulesets/2": {"name": "outro"},
        f"{r}/branches/main": {"protection": {"enabled": False}},
        f"{r}/git/trees/main?recursive=1": {
            "truncated": False,
            "tree": [
                {"type": "blob", "path": ".github/actions/x/action.yml"},
                {"type": "blob", "path": "src/minha-action.yml"},
            ],
        },
        f"{r}/contents/.github/actions/x/action.yml": {"text": ACTION_YML},
        f"{r}/collaborators?affiliation=direct": [{"login": "fulano"}],
        f"{r}/readme": {"name": "README.md"},
        f"{r}/contents/.github/CODEOWNERS": {"name": "CODEOWNERS"},
        f"{r}/contents/.gitignore": {"name": ".gitignore"},
        f"{r}/contents/.github/workflows": [
            {"type": "file", "path": ".github/workflows/ci.yml"},
            {"type": "file", "path": ".github/workflows/notas.md"},
            {"type": "file", "path": ".github/workflows/quebrado.yaml"},
        ],
        f"{r}/contents/.github/workflows/ci.yml": {"text": CI_YML},
        f"{r}/contents/.github/workflows/quebrado.yaml": {"text": "a: &x 1\nb: *x\n"},
        f"{r}/environments?per_page=100&page=1": {
            "environments": [
                {
                    "name": "prod",
                    "protection_rules": [
                        {"type": "wait_timer"},
                        {
                            "type": "required_reviewers",
                            "reviewers": [{"type": "User"}, {"type": "Team"}],
                            "prevent_self_review": True,
                        },
                    ],
                    "can_admins_bypass": True,
                },
                {"name": "dev", "protection_rules": []},
            ]
        },
        f"probe:{r}/vulnerability-alerts": 204,
        "/repos/acme/vazio": {
            "name": "vazio",
            "visibility": "internal",
            "archived": True,
            "default_branch": "main",
        },
        "/repos/acme/vazio/branches": [],
        "/repos/acme/vazio/collaborators?affiliation=direct": forbidden("collab"),
        "/repos/acme/vazio/environments?per_page=100&page=1": forbidden("envs"),
        "probe:/repos/acme/vazio/vulnerability-alerts": 403,
    }


def _collect() -> tuple[dict[str, Any], FakeGitHub]:
    gh = FakeGitHub({**_org_state(), **_repo_state()})
    return collect_org_state(gh, "acme", NOW), gh


def test_org_section_maps_fields_and_nulls() -> None:
    state, _ = _collect()
    assert state["version"] == 2 and state["coletado_em"] == NOW
    org = state["org"]
    assert org["plano"] == "team"
    assert org["owners"] == ["ana", "bia"]
    assert org["default_repository_permission"] == "read"
    assert org["members_can_fork_private_repositories"] is True
    assert org["members_can_create_public_repositories"] is None  # API não devolveu
    assert org["actions"] == {
        "default_workflow_permissions": "read",
        "can_approve_pull_request_reviews": False,
        "allowed_actions": "selected",
        "sha_pinning_required": None,
    }
    assert state["times"] == [{"slug": "vendas-loja-devs", "nome": "vendas-loja-devs"}]
    assert state["pacotes"] == [
        {
            "nome": "loja-api",
            "tipo": "container",
            "visibilidade": "private",
            "repositorio": "vendas-loja-api",
        },
        {"nome": "solto", "tipo": "container", "visibilidade": "public", "repositorio": None},
    ]


def test_repo_with_rules_workflows_and_environments() -> None:
    state, _ = _collect()
    repo = next(r for r in state["repos"] if r["nome"] == "vendas-loja-api")
    assert repo["vazio"] is False and repo["branches"] == ["main", "feature/x"]
    assert repo["arquivos"] == {"readme": True, "codeowners": True, "gitignore": True}
    assert repo["colaboradores_diretos"] == ["fulano"]
    assert repo["regras_branch_padrao"] == {
        "pr_obrigatorio": True,
        "aprovacoes": 1,
        "code_owners": False,
        "descarta_aprovacoes": True,
        "conversas_resolvidas": False,
        "bloqueia_force_push": True,
        "bloqueia_exclusao": True,
        "checks_obrigatorios": ["Hermes CI"],
        "fontes": [RULESET_MAIN, RULESET_OUTRO],
        "fontes_nao_lidas": [],
    }
    assert repo["actions"] == [
        {
            "caminho": ".github/actions/x/action.yml",
            "usos": ["terceiro/x@v1", "docker://alpine:3.20"],
        }
    ]
    assert repo["workflows"] == [
        {
            "caminho": ".github/workflows/ci.yml",
            "usos": [
                "actions/checkout@11d5960a326750d5838078e36cf38b85af677262",
                "./.github/actions/x",
                "acme/eng/.github/workflows/ci.yml@hermes/v1.0.0",
            ],
        },
        {"caminho": ".github/workflows/quebrado.yaml", "usos": None},
    ]
    assert repo["environments"] == [
        {
            "nome": "prod",
            "revisores": 2,
            "impede_autoaprovacao": True,
            "admins_podem_pular": True,
        },
        {
            "nome": "dev",
            "revisores": 0,
            "impede_autoaprovacao": None,
            "admins_podem_pular": None,
        },
    ]
    assert repo["seguranca"] == {
        "secret_scanning": True,
        "push_protection": False,
        "dependabot_alerts": True,
        "dependabot_security_updates": None,
    }


def test_empty_archived_repo_skips_branch_calls_and_nulls_forbidden() -> None:
    state, gh = _collect()
    repo = next(r for r in state["repos"] if r["nome"] == "vazio")
    assert repo["vazio"] is True and repo["arquivado"] is True and repo["branches"] == []
    assert repo["workflows"] == [] and repo["actions"] == []
    assert repo["arquivos"] == {"readme": False, "codeowners": False, "gitignore": False}
    assert repo["colaboradores_diretos"] is None and repo["environments"] is None
    assert repo["descricao"] is None
    assert repo["seguranca"]["dependabot_alerts"] is None
    assert not [c for c in gh.calls if c.startswith("/repos/acme/vazio/") and "contents" in c]  # type: ignore[attr-defined]


def test_forbidden_org_lists_become_null_and_missing_alerts_false() -> None:
    state = {**_org_state(), **_repo_state()}
    state["/orgs/acme/members?role=admin"] = forbidden("members")
    state["/orgs/acme/teams"] = forbidden("teams")
    for kind in PACKAGE_TYPES:
        state[f"/orgs/acme/packages?package_type={kind}"] = forbidden(kind)
    state["/repos/acme/vendas-loja-api/rules/branches/main"] = forbidden("rules")
    del state["/repos/acme/vendas-loja-api/branches/main"]
    state["/repos/acme/vendas-loja-api/readme"] = forbidden("readme")
    del state["probe:/repos/acme/vendas-loja-api/vulnerability-alerts"]
    result = collect_org_state(FakeGitHub(state), "acme", NOW)
    assert result["org"]["owners"] is None and result["times"] is None
    assert result["pacotes"] is None
    repo = next(r for r in result["repos"] if r["nome"] == "vendas-loja-api")
    assert repo["regras_branch_padrao"] is None
    assert repo["arquivos"]["readme"] is None
    assert repo["seguranca"]["dependabot_alerts"] is False


def test_org_without_access_is_infra_error() -> None:
    state = _org_state()
    state["/orgs/acme/repos?type=all"] = forbidden("repos")
    with pytest.raises(GitHubError, match="sem acesso"):
        collect_org_state(FakeGitHub(state), "acme", NOW)
    with pytest.raises(GitHubError, match="HTTP 500"):
        collect_org_state(
            FakeGitHub({**_org_state(), "/orgs/acme": GitHubError("HTTP 500", 500)}), "acme", NOW
        )


def test_workflow_uses_ignores_non_mappings() -> None:
    assert workflow_uses("", "x") is None  # a API omite o texto de arquivo grande
    assert workflow_uses("jobs: [1]\n", "x") == []
    assert workflow_uses("- a\n", "x") == []
    assert workflow_uses("jobs:\n  a: 1\n  b: {steps: [1, {run: x}]}\n", "x") == []


class PagedGitHub(GitHubClient):
    def get(self, path: str) -> Any:
        page = int(path.rsplit("page=", 1)[1])
        size = 100 if page < 3 else 7
        return [{"n": page}] * size


def test_get_all_follows_pages_until_short_page() -> None:
    items = PagedGitHub(token="x").get_all("/orgs/acme/repos?type=all")
    assert items is not None and len(items) == 207
