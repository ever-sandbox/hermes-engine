"""O que a coleta não viu aparece no estado: nunca parece que está tudo certo."""

from typing import Any

import pytest

from hermes.adapters.github import GitHubClient
from hermes.adapters.github_branch_rules import branch_rules, ref_matches, tag_protection
from hermes.adapters.github_fetch import fetch_list
from hermes.adapters.github_org_state import collect_org_state
from hermes.adapters.github_workflow_uses import own_references, repo_actions, repo_workflows
from tests.unit.test_politicas_coleta import (
    NOW,
    PACKAGE_TYPES,
    FakeGitHub,
    _org_state,
    _repo_state,
    forbidden,
)

R = "/repos/acme/vendas-loja-api"
SLUG = "acme/vendas-loja-api"


def _collect(**changes: Any) -> dict[str, Any]:
    state = {**_org_state(), **_repo_state()}
    for path, value in changes.items():
        if value is None:
            state.pop(path, None)
        else:
            state[path] = value
    return collect_org_state(FakeGitHub(state), "acme", NOW)


def _repo(state: dict[str, Any]) -> dict[str, Any]:
    return next(r for r in state["repos"] if r["nome"] == "vendas-loja-api")


def test_totals_and_unread_package_types() -> None:
    assert _collect()["coleta"] == {
        "repos_total": 2,
        "repos_coletados": 2,
        "visao_de_administrador": True,
        "pacotes_nao_lidos": ["npm", "rubygems"],  # 403 e 404
    }


def test_hidden_repos_show_as_difference() -> None:
    org = {**_org_state()["/orgs/acme"], "public_repos": 3, "total_private_repos": 4}
    coleta = _collect(**{"/orgs/acme": org})["coleta"]
    assert (coleta["repos_total"], coleta["repos_coletados"]) == (7, 2)


def test_without_admin_view_lists_are_unknown() -> None:
    state = _collect(**{"/orgs/acme": {"login": "acme", "public_repos": 2}})
    assert state["coleta"]["repos_total"] is None
    assert state["coleta"]["visao_de_administrador"] is False
    assert state["org"]["owners"] is None and state["times"] is None
    assert state["org"]["plano"] is None


def test_all_package_types_unread_is_null() -> None:
    gone = {f"/orgs/acme/packages?package_type={k}": forbidden(k) for k in PACKAGE_TYPES}
    state = _collect(**gone)
    assert state["pacotes"] is None
    assert state["coleta"]["pacotes_nao_lidos"] == list(PACKAGE_TYPES)


def test_unreadable_branches_make_missing_content_unknown() -> None:
    gone = {
        f"{R}/branches": None,
        f"{R}/contents/.github/workflows": None,
        f"{R}/readme": None,
        f"{R}/git/trees/main?recursive=1": None,
    }
    repo = _repo(_collect(**gone))
    assert repo["vazio"] is None and repo["workflows"] is None and repo["actions"] is None
    assert repo["arquivos"]["readme"] is None
    known = _repo(_collect(**{k: v for k, v in gone.items() if "branches" not in k}))
    assert known["workflows"] == [] and known["arquivos"]["readme"] is False


def test_alerts_404_without_admin_is_unknown() -> None:
    raw = {**_repo_state()[R], "permissions": {"admin": False}}
    off = f"probe:{R}/vulnerability-alerts"
    assert _repo(_collect(**{R: raw, off: None}))["seguranca"]["dependabot_alerts"] is None
    assert _repo(_collect(**{off: None}))["seguranca"]["dependabot_alerts"] is False


def test_cut_list_is_unknown() -> None:
    gh = FakeGitHub({"/x": [{}] * 10_000, "/y": [{}]})
    assert fetch_list(gh, "/x") is None and fetch_list(gh, "/y") == [{}]


class ManyEnvironments(FakeGitHub):
    def get(self, path: str) -> Any:
        if path.startswith(f"{R}/environments"):
            size = 100 if path.endswith("page=1") else 1
            return {"environments": [{"name": "e"}] * size}
        return super().get(path)


def test_environments_follow_pages() -> None:
    gh = ManyEnvironments({**_org_state(), **_repo_state()})
    assert len(_repo(collect_org_state(gh, "acme", NOW))["environments"]) == 101


CLASSIC = {
    "required_pull_request_reviews": {
        "required_approving_review_count": 2,
        "dismiss_stale_reviews": True,
        "bypass_pull_request_allowances": {"apps": [{"id": 9}]},
    },
    "required_status_checks": {"checks": [{"context": "ci", "app_id": 5}]},
    "enforce_admins": {"enabled": False},
    "allow_force_pushes": {"enabled": False},
    "allow_deletions": {"enabled": True},
}


def _classic_state(**extra: Any) -> dict[str, Any]:
    state = {f"{R}/branches/main": {"protection": {"enabled": True}}}
    return {**state, f"{R}/branches/main/protection": CLASSIC, **extra}


def test_classic_protection_is_added_and_shows_who_bypasses() -> None:
    found = branch_rules(
        FakeGitHub(_classic_state(**{f"{R}/rules/branches/main": []})), SLUG, "main", False
    )
    assert found is not None
    assert found["aprovacoes"] == 2 and found["checks_obrigatorios"] == ["ci"]
    assert found["bloqueia_force_push"] is True and found["bloqueia_exclusao"] is False
    (source,) = found["fontes"]
    assert source["bypass"] == [
        {"tipo": "RepositoryAdmin", "id": None, "modo": "always"},
        {"tipo": "Integration", "id": 9, "modo": "pull_request"},
    ]
    assert source["checks"] == [{"contexto": "ci", "app_id": 5}]


@pytest.mark.parametrize("missing", ["rules/branches/main", "branches/main/protection"])
def test_unread_source_never_becomes_false(missing: str) -> None:
    state = _classic_state(**{f"{R}/rules/branches/main": [], f"{R}/{missing}": forbidden("x")})
    found = branch_rules(FakeGitHub(state), SLUG, "main", False)
    assert found is not None
    assert len(found["fontes_nao_lidas"]) == 1
    assert found["bloqueia_exclusao"] is None and found["aprovacoes"] is None
    assert found["checks_obrigatorios"] is None
    assert found["pr_obrigatorio"] is (True if found["fontes"] else None)


def test_no_source_readable_is_null() -> None:
    assert branch_rules(FakeGitHub({}), SLUG, "main", False) is None


@pytest.mark.parametrize(
    ("include", "exclude", "ref", "expected"),
    [
        (["refs/tags/hermes/v*"], [], "refs/tags/hermes/v1.0.0", True),
        (["refs/tags/v*"], [], "refs/tags/v1/x", False),
        (["refs/tags/**/*"], [], "refs/tags/hermes/v1", True),
        (["~ALL"], [], "refs/tags/x", True),
        (["~ALL"], ["refs/tags/hermes/*"], "refs/tags/hermes/v1", False),
        (["refs/tags/v[0-9]"], [], "refs/tags/v1", False),
        (["~ALL"], ["refs/tags/v[0-9]"], "refs/tags/x", False),
        ([], [], "refs/tags/x", False),
    ],
)
def test_ref_matches(include: list[str], exclude: list[str], ref: str, expected: bool) -> None:
    assert ref_matches({"ref_name": {"include": include, "exclude": exclude}}, ref) is expected


ENG = "/repos/acme/eng"
TAGS_RULESET = {
    "name": "hermes-tags",
    "conditions": {"ref_name": {"include": ["refs/tags/hermes/v*"], "exclude": []}},
    "rules": [{"type": "update"}, {"type": "deletion"}],
    "bypass_actors": [],
}
LISTED = {"id": 5, "target": "tag", "enforcement": "active"}
RULESETS = f"{ENG}/rulesets?targets=tag&per_page=100"


def _tags(**extra: Any) -> GitHubClient:
    return FakeGitHub({RULESETS: [LISTED], f"{ENG}/rulesets/5": TAGS_RULESET, **extra})


def test_tag_protection_only_from_rulesets_that_match() -> None:
    assert tag_protection(_tags(), "acme/eng", "hermes/v1.0.0") == {
        "protecoes": [{"nome": "hermes-tags", "regras": ["deletion", "update"], "bypass": []}]
    }
    assert tag_protection(_tags(), "acme/eng", "v1") == {"protecoes": []}
    off = _tags(**{RULESETS: [{**LISTED, "enforcement": "disabled"}]})
    assert tag_protection(off, "acme/eng", "hermes/v1.0.0") == {"protecoes": []}
    unread = _tags(**{f"{ENG}/rulesets/5": forbidden("r")})
    assert tag_protection(unread, "acme/eng", "hermes/v1.0.0") == {"protecoes": None}


def _uses(*uses: str) -> list[dict[str, Any]]:
    return [{"workflows": [{"usos": list(uses)}, {"usos": None}], "actions": None}]


def test_own_references_tell_tag_from_branch() -> None:
    gh = _tags(
        **{
            f"{ENG}/git/ref/tags/hermes/v1.0.0": {"ref": "refs/tags/hermes/v1.0.0"},
            f"{ENG}/git/ref/heads/main": {"ref": "refs/heads/main"},
            f"{ENG}/git/ref/heads/dupla": {"ref": "refs/heads/dupla"},
            f"{ENG}/git/ref/tags/dupla": {"ref": "refs/tags/dupla"},
            f"{ENG}/git/ref/tags/cega": forbidden("ref"),
        }
    )
    flow = "acme/eng/.github/workflows/ci.yml"
    repos = _uses(
        "ACME/eng/.github/workflows/ci.yml@hermes/v1.0.0",
        *(f"{flow}@{ref}" for ref in ("main", "dupla", "cega", "sumiu", "a" * 40)),
        "outra/eng/.github/workflows/ci.yml@main",
        "acme/eng@v1",
    )
    found = {r["ref"]: r for r in own_references(gh, "acme", repos)}
    assert {k: v["tipo"] for k, v in found.items()} == {
        "hermes/v1.0.0": "tag",
        "main": "branch",
        "dupla": "branch",
        "cega": None,
        "sumiu": None,
    }
    assert found["hermes/v1.0.0"]["alvo"] == "acme/eng"
    assert found["hermes/v1.0.0"]["protecoes"][0]["nome"] == "hermes-tags"
    assert found["main"]["protecoes"] is None


def test_cut_tree_and_undecodable_file_are_unknown() -> None:
    tree = f"{R}/git/trees/main?recursive=1"
    cut = FakeGitHub({tree: {"truncated": True, "tree": []}})
    assert repo_actions(cut, SLUG, "main") is None

    class Binary(FakeGitHub):
        def read_file(self, repo: str, path: str) -> tuple[str, str] | None:
            raise UnicodeDecodeError("utf-8", b"x", 0, 1, "x")

    listing = {f"{R}/contents/.github/workflows": [{"type": "file", "path": "a.yml"}]}
    assert repo_workflows(Binary(listing), SLUG, []) == [{"caminho": "a.yml", "usos": None}]
