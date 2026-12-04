"""Invariantes dos workflows reutilizáveis: quem alcança chave, OIDC e token de automação."""

from pathlib import Path
from typing import Any

import pytest
from ruamel.yaml import YAML

ROOT = Path(__file__).resolve().parents[2]
WORKFLOWS = ROOT / ".github" / "workflows"
REUSABLE = ("ci", "promote", "rollback", "org-setup")


def _load(name: str) -> dict[str, Any]:
    found: dict[str, Any] = YAML(typ="safe").load((WORKFLOWS / f"{name}.yml").read_text())
    return found


def _steps(job: dict[str, Any]) -> str:
    return repr(job.get("steps"))


def test_only_the_delivery_job_reaches_the_key_and_the_automation_token() -> None:
    jobs = _load("ci")["jobs"]
    assert {n for n, j in jobs.items() if "environment" in j} == {"entrega"}
    assert {n for n, j in jobs.items() if "HERMES_ENTREGA_CHAVE" in repr(j)} == {"entrega"}
    assert {n for n, j in jobs.items() if "secrets.hermes-token" in repr(j)} == {"entrega"}


def test_only_the_signing_job_has_the_oidc_token() -> None:
    jobs = _load("ci")["jobs"]
    assert {n for n, j in jobs.items() if j["permissions"].get("id-token") == "write"} == {
        "assinar"
    }
    others = [_load(n)["jobs"] for n in REUSABLE if n != "ci"]
    assert "id-token" not in repr(others)


def test_the_job_that_runs_pr_code_cannot_write_to_the_repository() -> None:
    plan = _load("ci")["jobs"]["plan"]
    assert plan["permissions"] == {
        "contents": "read",
        "packages": "write",
        "pull-requests": "read",
    }
    assert "teams-" not in repr(plan)


@pytest.mark.parametrize("job", ["assinar", "entrega"])
def test_delivery_jobs_run_only_on_push(job: str) -> None:
    found = _load("ci")["jobs"][job]
    assert "github.event_name == 'push'" in found["if"]
    assert "needs.plan.outputs.entregar == 'true'" in found["if"]
    assert "always()" not in found["if"]


def test_verdict_waits_for_every_job_that_can_fail_it() -> None:
    assert _load("ci")["jobs"]["hermes-ci"]["needs"] == ["plan", "assinar", "entrega"]


def test_report_hash_comes_from_job_outputs() -> None:
    jobs = _load("ci")["jobs"]
    assert "needs.plan.outputs.relatorio-sha256" in _steps(jobs["assinar"])
    assert "needs.assinar.outputs.relatorio-sha256" in _steps(jobs["entrega"])


@pytest.mark.parametrize("name", REUSABLE)
def test_engine_code_is_pinned_to_the_workflow_commit(name: str) -> None:
    for job in _load(name)["jobs"].values():
        for step in job["steps"]:
            if "run" not in step:
                assert len(step["uses"].partition("@")[2]) == 40
                continue
            assert "git+https://github.com/$HERMES_ENGINE_REPO@$HERMES_ENGINE_SHA" in step["run"]
            assert step["env"]["HERMES_ENGINE_REPO"] == "${{ job.workflow_repository }}"
            assert step["env"]["HERMES_ENGINE_SHA"] == "${{ job.workflow_sha }}"
            assert step["env"]["HERMES_WORKFLOW_REF"] == "${{ job.workflow_ref }}"


@pytest.mark.parametrize("name", REUSABLE)
def test_pat_is_optional_and_environment_is_never_created_by_accident(name: str) -> None:
    workflow = _load(name)
    call = workflow.get("on") or workflow.get(True)
    assert not any(s.get("required") for s in call["workflow_call"]["secrets"].values())
    jobs = [j for j in workflow["jobs"].values() if "environment" in j]
    assert len(jobs) == 1
    assert jobs[0]["environment"].startswith("${{ vars.HERMES_")
    assert jobs[0]["environment"].endswith("|| '' }}")
    app = next(s for s in jobs[0]["steps"] if s.get("id") == "app")
    assert app["continue-on-error"] is True
    assert app["if"] == "env.HERMES_TEM_APP == 'true'"


def _step(job: dict[str, Any], text: str) -> dict[str, Any]:
    return next(s for s in job["steps"] if text in s.get("run", ""))


def test_reading_token_and_key_never_reach_the_step_with_pr_code() -> None:
    plan = _load("ci")["jobs"]["plan"]
    reached = [
        i
        for i, s in enumerate(plan["steps"])
        if "steps.leitura.outputs" in repr(s) or "private-key" in repr(s)
    ]
    checkout = next(i for i, s in enumerate(plan["steps"]) if "checkout" in s.get("uses", ""))
    ci = plan["steps"].index(_step(plan, " hermes ci "))
    assert len(reached) == 2
    assert max(reached) < checkout < ci
    assert "hermes leitura" in plan["steps"][reached[1]]["run"]
    assert "LEITURA_CHAVE }}" not in repr(plan["env"])  # só se ela existe, nunca o valor
    assert plan["steps"][reached[0]]["with"]["skip-token-revoke"] is True  # o comando revoga


OTHER_READERS = [
    ("ci", "comentario", "hermes comment"),
    ("ci", "assinar", "hermes assinar"),
    ("ci", "entrega", "hermes promote"),
    ("ci", "hermes-ci", "hermes status"),
    ("promote", "promover", "hermes promote"),
    ("rollback", "rollback", "hermes rollback"),
]


@pytest.mark.parametrize(("workflow", "job", "command"), OTHER_READERS)
def test_every_other_job_reads_a_private_org_with_the_least_permission(
    workflow: str, job: str, command: str
) -> None:
    found = _load(workflow)["jobs"][job]
    step = _step(found, command)
    assert "steps.leitura.outputs.token" in step["env"]["HERMES_TOKEN_LEITURA"]
    app = next(s for s in found["steps"] if s.get("id") == "leitura")
    assert app["continue-on-error"] is True
    assert app["if"] == "env.HERMES_TEM_LEITURA == 'true'"
    assert app["with"]["repositories"] == ".github"
    assert {k: v for k, v in app["with"].items() if k.startswith("permission-")} == {
        "permission-contents": "read"
    }


@pytest.mark.parametrize(
    ("workflow", "job", "command"), [*OTHER_READERS, ("ci", "plan", " hermes ci ")]
)
def test_engine_knows_that_the_org_has_the_reading_app(
    workflow: str, job: str, command: str
) -> None:
    text = _step(_load(workflow)["jobs"][job], command)["env"]["HERMES_LEITURA_CONFIGURADA"]
    assert "vars.HERMES_LEITURA_CLIENT_ID" in text and "||" in text


@pytest.mark.parametrize("name", REUSABLE)
def test_uv_version_is_never_chosen_by_the_repository(name: str) -> None:
    for job in _load(name)["jobs"].values():
        for step in job["steps"]:
            if "setup-uv" in step.get("uses", ""):
                assert step["with"]["version"] == "latest"
                assert "version-file" not in step["with"]


@pytest.mark.parametrize("name", ["promote-caller", "rollback-caller", "caller"])
def test_generated_callers_pass_the_reading_key(name: str) -> None:
    text = (ROOT / "src/hermes/templates" / f"{name}.yml.tmpl").read_text()
    assert "HERMES_LEITURA_CHAVE: ${{ secrets.HERMES_LEITURA_CHAVE }}" in text


def test_delivery_token_is_scoped_to_the_repository() -> None:
    for name in ("ci", "promote", "rollback"):
        jobs = _load(name)["jobs"]
        app = next(s for j in jobs.values() for s in j["steps"] if s.get("id") == "app")
        assert set(app["with"]) == {
            "client-id",
            "private-key",
            "permission-contents",
            "permission-pull-requests",
            "permission-members",
        }


def test_delivery_is_never_serialized_by_concurrency() -> None:
    """O GitHub guarda um só pendente por grupo: a entrega do meio seria cancelada (ADR 0028)."""
    for name in ("ci", "promote", "rollback"):
        workflow = _load(name)
        assert "concurrency" not in workflow
        assert all("concurrency" not in job for job in workflow["jobs"].values())


@pytest.mark.parametrize("name", ["ci", "promote", "rollback"])
def test_delivery_jobs_can_fetch_the_current_main(name: str) -> None:
    for job in _load(name)["jobs"].values():
        if "environment" not in job:
            continue
        checkout = next(s for s in job["steps"] if "actions/checkout" in s.get("uses", ""))
        assert checkout["with"] == {"fetch-depth": 0}
        assert job["permissions"]["contents"] == "read"


def test_delivery_reads_the_status_of_previous_runs_and_writes_none() -> None:
    assert _load("ci")["jobs"]["entrega"]["permissions"]["statuses"] == "read"


def test_rollback_inputs_are_optional_and_reach_the_command_by_env() -> None:
    workflow = _load("rollback")
    inputs = (workflow.get("on") or workflow.get(True))["workflow_call"]["inputs"]
    for name in ("target", "digest"):
        assert inputs[name]["required"] is False
        assert inputs[name]["default"] == ""
    step = next(s for s in workflow["jobs"]["rollback"]["steps"] if "run" in s)
    assert '--target "$HERMES_TARGET" --digest "$HERMES_DIGEST"' in step["run"]
    assert step["env"]["HERMES_TARGET"] == "${{ inputs.target }}"
    assert step["env"]["HERMES_DIGEST"] == "${{ inputs.digest }}"
