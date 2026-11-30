from datetime import date
from functools import partial
from typing import Any

from hermes.adapters.github import GitHubClient
from hermes.adapters.worktree import read_template
from hermes.domain.org_setup import GovernanceSpec, desired_ruleset
from hermes.services.org_setup import apply_steps, plan_setup

ORG_YML = """version: 1
engine: {repo: acme/hermes-engine, ref: hermes/v0.3.0}
registry: ghcr.io/acme
aprovadores_padrao: [acme*plataforma]
governanca:
  repositorios: [app, vazio, sumido]
  aprovacoes_minimas: 0
"""
HERMES_YML = """version: 2
produto: app
ciclo:
  ambientes:
    - {nome: dev}
    - {nome: prod, promove_de: dev, producao: true}
seguranca: {nivel: bronze}
engine: {ref: hermes/v0.3.0}
"""


class FakeGitHub(GitHubClient):
    def __init__(self, state: dict[str, Any]) -> None:
        super().__init__(token="x")
        object.__setattr__(self, "state", state)
        object.__setattr__(self, "calls", [])

    def get(self, path: str) -> Any:
        return self.state.get(path)  # type: ignore[attr-defined]

    def read_file(self, repo: str, path: str) -> tuple[str, str] | None:
        text = self.state.get(f"file:{repo}:{path}")  # type: ignore[attr-defined]
        return None if text is None else (text, "sha")

    def write_file(self, repo: str, path: str, content: str, message: str) -> None:
        self.calls.append(("WRITE", f"{repo}:{path}"))  # type: ignore[attr-defined]

    def call(self, method: str, path: str, body: Any = None) -> Any:
        self.calls.append((method, path))  # type: ignore[attr-defined]


def _state(**extra: Any) -> dict[str, Any]:
    return {
        "/repos/acme/app": {
            "name": "app",
            "allow_auto_merge": True,
            "allow_squash_merge": True,
            "allow_merge_commit": False,
            "allow_rebase_merge": False,
            "delete_branch_on_merge": True,
            "squash_merge_commit_title": "PR_TITLE",
            "squash_merge_commit_message": "PR_BODY",
            "security_and_analysis": {
                "secret_scanning": {"status": "enabled"},
                "secret_scanning_push_protection": {"status": "enabled"},
            },
        },
        "/repos/acme/app/branches": [{"name": "main"}],
        "file:acme/app:hermes.yml": HERMES_YML,
        "/repos/acme/vazio": {"name": "vazio"},
        "/repos/acme/vazio/branches": [],
        **extra,
    }


def test_fresh_org_plan_and_apply() -> None:
    gh = FakeGitHub(_state())
    steps = plan_setup(gh, "acme", ORG_YML)
    summary = [(s.status, s.target) for s in steps]
    assert ("criar", "acme/.github:hermes-org.yml") in summary
    assert ("criar", "variable HERMES_ENGINE_REPO") in summary
    assert ("pendente", "secret HERMES_PAT") in summary
    assert ("criar", "acme/app ruleset") in summary
    assert ("criar", "acme/app env prod") in summary
    assert ("pular", "acme/vazio") in summary
    assert ("pular", "acme/sumido") in summary
    applied = apply_steps(steps)
    assert applied == sum(1 for s in steps if s.apply is not None)
    assert ("POST", "/repos/acme/app/rulesets") in gh.calls  # type: ignore[attr-defined]


def _governance_yml() -> str:
    text = read_template("governance-caller.yml.tmpl")
    return text.replace("@@ENGINE_REPO@@", "acme/hermes-engine").replace(
        "@@ENGINE_REF@@", "hermes/v0.3.0"
    )


def test_fresh_org_gets_the_daily_governance_workflow() -> None:
    gh = FakeGitHub(_state())
    steps = {s.target: s for s in plan_setup(gh, "acme", ORG_YML)}
    step = steps["acme/.github:.github/workflows/hermes-governanca.yml"]
    assert step.status == "criar"
    assert isinstance(step.apply, partial)
    text = step.apply.args[2]
    assert "uses: acme/hermes-engine/.github/workflows/org-setup.yml@hermes/v0.3.0" in text
    assert "@@" not in text


def test_second_run_is_all_ok() -> None:
    wanted = desired_ruleset(GovernanceSpec(0, True, False))
    variables = {
        "HERMES_ENGINE_REPO": "acme/hermes-engine",
        "HERMES_ENGINE_REF": "hermes/v0.3.0",
        "HERMES_REGISTRY": "ghcr.io/acme",
        "HERMES_RUNNER": "ubuntu-latest",
    }
    state = _state(
        **{f"/orgs/acme/actions/variables/{k}": {"value": v} for k, v in variables.items()},
        **{
            "file:acme/.github:hermes-org.yml": ORG_YML,
            "file:acme/.github:.github/workflows/hermes-governanca.yml": _governance_yml(),
            "/orgs/acme/actions/secrets/HERMES_PAT": {"name": "HERMES_PAT"},
            "/repos/acme/app/rulesets": [{"id": 1, "name": "hermes-main"}],
            "/repos/acme/app/rulesets/1": {**wanted, "id": 1, "source": "acme/app"},
            "/repos/acme/app/environments/dev": {},
            "/repos/acme/app/environments/prod": {},
        },
    )
    steps = plan_setup(FakeGitHub(state), "acme", ORG_YML)
    assert {s.status for s in steps} == {"ok", "pular"}


def test_squash_defaults_are_corrected_to_pr_title_and_body() -> None:
    """Regressão: o padrão do GitHub usa a mensagem do commit em PR de um commit só."""
    state = _state()
    state["/repos/acme/app"] = {
        **state["/repos/acme/app"],
        "squash_merge_commit_title": "COMMIT_OR_PR_TITLE",
        "squash_merge_commit_message": "COMMIT_MESSAGES",
    }
    steps = plan_setup(FakeGitHub(state), "acme", ORG_YML)
    merge = next(s for s in steps if s.target == "acme/app merge")
    assert merge.status == "atualizar"
    assert "squash_merge_commit_message" in merge.detail
    assert "squash_merge_commit_title" in merge.detail


TODAY = date(2026, 11, 30)
ORG_STRICT = ORG_YML.replace(
    "aprovacoes_minimas: 0", "aprovacoes_minimas: 1\n  modo_dev_no_repo: true"
)
HERMES_DEV = HERMES_YML + "modo_dev: {expira: 2027-01-15, motivo: projeto novo em adoção}\n"


def _ruleset(org_yml: str, hermes_yml: str, today: date = TODAY) -> tuple[str, int]:
    """(detalhe do passo, aprovações exigidas no ruleset que seria criado)."""
    gh = FakeGitHub(_state(**{"file:acme/app:hermes.yml": hermes_yml}))
    step = next(s for s in plan_setup(gh, "acme", org_yml, today) if s.target == "acme/app ruleset")
    assert isinstance(step.apply, partial)
    rules = step.apply.args[2]["rules"]
    pr_rule = next(r for r in rules if r["type"] == "pull_request")
    return step.detail, pr_rule["parameters"]["required_approving_review_count"]


def test_repo_in_dev_mode_needs_no_github_approval() -> None:
    detail, approvals = _ruleset(ORG_STRICT, HERMES_DEV)
    assert approvals == 0
    assert "modo desenvolvimento até 2027-01-15" in detail


def test_repo_dev_mode_expired_restores_org_minimum() -> None:
    _, approvals = _ruleset(ORG_STRICT, HERMES_DEV, date(2027, 1, 16))
    assert approvals == 1


def test_repo_dev_mode_without_org_permission_keeps_minimum() -> None:
    no_permission = ORG_STRICT.replace("\n  modo_dev_no_repo: true", "")
    _, approvals = _ruleset(no_permission, HERMES_DEV)
    assert approvals == 1


def test_repo_without_dev_mode_keeps_minimum() -> None:
    _, approvals = _ruleset(ORG_STRICT, HERMES_YML)
    assert approvals == 1


def test_secret_scanning_is_turned_on() -> None:
    state = _state()
    state["/repos/acme/app"] = {**state["/repos/acme/app"], "security_and_analysis": None}
    steps = {s.target: s for s in plan_setup(FakeGitHub(state), "acme", ORG_YML, TODAY)}
    step = steps["acme/app segredos"]
    assert step.status == "atualizar"
    assert "secret_scanning_push_protection" in step.detail
    assert isinstance(step.apply, partial)
    assert step.apply.args[:2] == ("PATCH", "/repos/acme/app")
