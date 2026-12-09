from datetime import date
from functools import partial
from typing import Any

import pytest

from hermes.adapters.github import GitHubError
from hermes.adapters.worktree import read_template
from hermes.domain.dev_mode import DevDeclaration
from hermes.domain.org_setup import GovernanceSpec, desired_ruleset
from hermes.services.app_setup import DELIVERY
from hermes.services.org_setup import (
    PRIVATE_PLAN_DETAIL,
    apply_steps,
    enable_security,
    plan_setup,
    rulesets_blocked_by_plan,
)
from tests.unit.org_fakes import FakeGitHub, org_repo_ready, ready_app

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


EMPTY_ORG_REPO = {
    "/repos/acme/.github": {"default_branch": "main"},
    "/repos/acme/.github/branches": [],
}


def test_fresh_org_plan_and_apply() -> None:
    gh = FakeGitHub(_state(**EMPTY_ORG_REPO))
    steps = plan_setup(gh, "acme", ORG_YML)
    summary = [(s.status, s.target) for s in steps]
    assert ("criar", "acme/.github:hermes-org.yml") in summary
    assert ("criar", "variable HERMES_ENGINE_REPO") in summary
    assert ("ok", "secret HERMES_PAT") in summary
    assert ("criar", "acme/app env hermes-entrega") in summary
    assert ("pendente", "acme/app App Hermes Entrega") in summary
    assert ("pular", "acme/hermes-engine ruleset das tags") in summary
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
    gh = FakeGitHub(_state(**EMPTY_ORG_REPO))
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
            **ready_app("acme/app", DELIVERY),
            **org_repo_ready(),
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


def test_repo_that_spent_its_dev_days_goes_back_to_the_org_minimum(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    spent = [DevDeclaration(date(2026, 1, 1), date(2026, 3, 30)), DevDeclaration(TODAY, None)]
    monkeypatch.setattr("hermes.services.org_setup.api_history", lambda *_: spent)
    assert _ruleset(ORG_STRICT, HERMES_DEV)[1] == 0  # 89 dias, abaixo do total
    tight = ORG_STRICT.replace("modo_dev_no_repo", "modo_dev_total_dias: 80\n  modo_dev_no_repo")
    detail, approvals = _ruleset(tight, HERMES_DEV)
    assert (approvals, "modo desenvolvimento" in detail) == (1, False)


def _queue(org_yml: str, hermes_yml: str) -> tuple[str, bool]:
    """(detalhe do passo, fila de merge no ruleset que seria criado)."""
    gh = FakeGitHub(_state(**{"file:acme/app:hermes.yml": hermes_yml}))
    step = next(s for s in plan_setup(gh, "acme", org_yml, TODAY) if s.target == "acme/app ruleset")
    assert isinstance(step.apply, partial)
    return step.detail, any(r["type"] == "merge_queue" for r in step.apply.args[2]["rules"])


ORG_QUEUE = ORG_YML.replace("aprovacoes_minimas: 0", "aprovacoes_minimas: 0\n  fila_de_merge: true")


def test_repo_inherits_the_org_merge_queue() -> None:
    for org, wanted in ((ORG_QUEUE, True), (ORG_YML, False)):
        detail, queue = _queue(org, HERMES_YML)
        assert (queue, "fila de merge" in detail) == (wanted, False)


def test_repo_chooses_its_own_merge_queue() -> None:
    """ADR 0040: começar sem a fila e ligar depois, só no hermes.yml."""
    detail, queue = _queue(ORG_QUEUE, HERMES_YML + "fila_de_merge: false\n")
    assert (queue, "desligada pelo hermes.yml" in detail) == (False, True)
    detail, queue = _queue(ORG_YML, HERMES_YML + "fila_de_merge: true\n")
    assert (queue, "ligada pelo hermes.yml" in detail) == (True, True)


def test_org_can_keep_the_merge_queue_out_of_the_repo_hands() -> None:
    locked = ORG_QUEUE.replace(
        "fila_de_merge: true", "fila_de_merge: true\n  fila_de_merge_no_repo: false"
    )
    detail, queue = _queue(locked, HERMES_YML + "fila_de_merge: false\n")
    assert queue
    assert "ignorado" in detail


def test_secret_scanning_is_turned_on() -> None:
    state = _state()
    state["/repos/acme/app"] = {**state["/repos/acme/app"], "security_and_analysis": None}
    steps = {s.target: s for s in plan_setup(FakeGitHub(state), "acme", ORG_YML, TODAY)}
    step = steps["acme/app segredos"]
    assert step.status == "atualizar"
    assert "secret_scanning_push_protection" in step.detail
    assert isinstance(step.apply, partial)
    gh = step.apply.args[0]
    step.apply()
    assert gh.calls == [("PATCH", "/repos/acme/app")]
    assert "advanced_security" not in gh.bodies[0]["security_and_analysis"]


class _NoGhasField(FakeGitHub):
    """Org só com o Secret Protection: o GitHub recusa o campo advanced_security."""

    def call(self, method: str, path: str, body: Any = None) -> Any:
        found = super().call(method, path, body)
        if "advanced_security" in ((body or {}).get("security_and_analysis") or {}):
            raise GitHubError("advanced_security", 422)
        return found


@pytest.mark.parametrize("fake", [FakeGitHub, _NoGhasField])
def test_private_repo_with_ghas_turns_it_on_with_secret_scanning(fake: type[FakeGitHub]) -> None:
    gh = fake({})
    off = {"status": "disabled"}
    info = {"security_and_analysis": {"advanced_security": off, "secret_scanning": off}}
    enable_security(gh, "acme/app", info)
    sent = [set(b["security_and_analysis"]) for b in gh.bodies]  # type: ignore[attr-defined]
    assert "advanced_security" in sent[0]
    assert "secret_scanning_push_protection" in sent[-1]
    assert len(sent) == (2 if fake is _NoGhasField else 1)


def test_private_repo_without_rulesets_in_plan_does_not_stop_the_others() -> None:
    """GitHub Free: repo privado sem rulesets (403) vira pendência, não derruba a org."""
    refused = GitHubError(
        "GitHub GET: HTTP 403 Upgrade to GitHub Pro or make this repository public", 403
    )
    private = {**_state()["/repos/acme/app"], "name": "fechado", "private": True}
    gh = FakeGitHub(
        _state(
            **{
                "/repos/acme/fechado": private,
                "/repos/acme/fechado/branches": [{"name": "main"}],
                "/repos/acme/fechado/rulesets": refused,
                "file:acme/fechado:hermes.yml": HERMES_YML,
            }
        )
    )
    steps = plan_setup(gh, "acme", ORG_YML.replace("[app, vazio, sumido]", "[fechado, app]"))
    summary = {(s.status, s.target): s.detail for s in steps}
    assert summary[("pendente", "acme/fechado")] == PRIVATE_PLAN_DETAIL
    assert ("ok", "acme/fechado merge") in summary
    assert not any(t.startswith("acme/fechado ") and "ruleset" in t for _, t in summary)
    assert ("criar", "acme/app ruleset") in summary


def test_403_for_lack_of_permission_is_not_taken_as_plan_limit() -> None:
    refused = GitHubError("GitHub GET: HTTP 403 Resource not accessible by integration", 403)
    gh = FakeGitHub({"/repos/acme/x/rulesets": refused})
    assert not rulesets_blocked_by_plan(gh, "acme/x", {"private": True})
    assert not rulesets_blocked_by_plan(gh, "acme/x", {"private": False})


def test_variable_with_another_value_shows_before_and_after() -> None:
    state = _state(**{"/orgs/acme/actions/variables/HERMES_REGISTRY": {"value": "ghcr.io/velho"}})
    step = next(s for s in plan_setup(FakeGitHub(state), "acme", ORG_YML) if "REGISTRY" in s.target)
    assert step.status == "atualizar"
    assert step.detail == "'ghcr.io/velho' → 'ghcr.io/acme'"


def test_merge_settings_show_before_and_after() -> None:
    state = _state()
    state["/repos/acme/app"] = {**state["/repos/acme/app"], "allow_merge_commit": True}
    step = next(
        s for s in plan_setup(FakeGitHub(state), "acme", ORG_YML) if s.target == "acme/app merge"
    )
    assert "allow_merge_commit: True → False" in step.detail
