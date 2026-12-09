"""Invariantes dos workflows reutilizáveis: quem alcança chave, OIDC e token de automação."""

from pathlib import Path
from typing import Any

import pytest
from ruamel.yaml import YAML

ROOT = Path(__file__).resolve().parents[2]
WORKFLOWS = ROOT / ".github" / "workflows"
REUSABLE = ("ci", "promote", "rollback", "org-setup")
WITHOUT_KEY = ("quebra-vidro",)
"""Reutilizáveis sem chave de App nem environment (só o ``GITHUB_TOKEN``)."""
GATE_JOBS = (
    "segredos",
    "sast",
    "vulnerabilidades",
    "licencas",
    "sbom",
    "testes",
    "assinatura",
    "build",
)
PR_CODE_JOBS = ("politica", *GATE_JOBS)
"""Jobs que fazem checkout e rodam código do PR (ADR 0032)."""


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


@pytest.mark.parametrize("name", PR_CODE_JOBS)
def test_the_jobs_that_run_pr_code_cannot_write_to_the_repository(name: str) -> None:
    job = _load("ci")["jobs"][name]
    assert job["permissions"]["contents"] == "read"
    assert job["permissions"].get("pull-requests", "read") == "read"
    assert job["permissions"].get("statuses", "read") == "read"
    assert set(job["permissions"]) <= {"contents", "packages", "pull-requests", "statuses"}
    assert "teams-" not in repr(job)
    assert "environment" not in job


def test_only_the_build_job_may_publish_images() -> None:
    jobs = _load("ci")["jobs"]
    writers = {n for n in PR_CODE_JOBS if jobs[n]["permissions"].get("packages") == "write"}
    assert writers == {"build"}


def test_publishing_waits_for_every_gate_on_push() -> None:
    build = _load("ci")["jobs"]["build"]
    assert set(build["needs"]) == {"politica", *GATE_JOBS} - {"build"}
    assert "github.event_name != 'push'" in build["if"]
    assert "!contains(needs.*.result, 'failure')" in build["if"]
    assert "!contains(needs.*.result, 'cancelled')" in build["if"]


@pytest.mark.parametrize("name", GATE_JOBS)
def test_each_gate_job_runs_only_its_gate_when_the_policy_lists_it(name: str) -> None:
    job = _load("ci")["jobs"][name]
    gate = job["env"]["HERMES_GATE"]
    assert f"contains(needs.politica.outputs.gates, ',{gate},')" in job["if"]
    assert job["steps"] == _load("ci")["jobs"]["politica"]["steps"]


def test_the_report_waits_for_every_job_and_runs_no_pr_code() -> None:
    report = _load("ci")["jobs"]["relatorio"]
    assert set(report["needs"]) == set(PR_CODE_JOBS)
    assert report["if"] == "always()"
    checkouts = [s for s in report["steps"] if "actions/checkout" in s.get("uses", "")]
    assert [s["with"]["path"] for s in checkouts] == [".hermes-engine"]  # só o código do engine
    assert report["permissions"] == {"contents": "read"}


@pytest.mark.parametrize("job", ["assinar", "entrega"])
def test_delivery_jobs_run_only_on_push(job: str) -> None:
    found = _load("ci")["jobs"][job]
    assert "github.event_name == 'push'" in found["if"]
    assert "needs.politica.outputs.entregar == 'true'" in found["if"]
    assert "always()" not in found["if"]
    # Sem função de estado, o success() implícito olha todos os ancestrais: um gate pulado pelo
    # nível pularia a entrega. Cada need é conferido à mão.
    assert found["if"].startswith("!cancelled() && ")
    for need in found["needs"]:
        assert f"needs.{need}.result == 'success'" in found["if"], need


def test_verdict_waits_for_every_job_that_can_fail_it() -> None:
    assert _load("ci")["jobs"]["hermes-ci"]["needs"] == [
        "politica",
        "relatorio",
        "assinar",
        "entrega",
    ]


def test_only_the_policy_job_reads_commit_statuses() -> None:
    """TBD003 lê o Hermes CI da main; os jobs de gate (código do PR) não precisam."""
    jobs = _load("ci")["jobs"]
    assert jobs["politica"]["permissions"]["statuses"] == "read"
    assert all("statuses" not in jobs[g]["permissions"] for g in GATE_JOBS)


def test_metrics_never_delay_or_fail_the_delivery() -> None:
    """ADR 0035: as métricas rodam em paralelo à entrega, só no push da branch padrão, e um erro
    nelas não reprova o job nem o veredito."""
    jobs = _load("ci")["jobs"]
    found = jobs["metricas"]
    assert found["needs"] == ["politica"]
    assert "metricas" not in jobs["hermes-ci"]["needs"]
    assert "github.event_name == 'push'" in found["if"]
    assert "default_branch" in found["if"]
    assert found["permissions"] == {
        "contents": "read",
        "pull-requests": "read",
        "statuses": "read",
    }
    assert _step(found, "hermes metricas")["continue-on-error"] is True


def test_only_the_break_glass_audit_writes_issues_and_it_never_touches_the_verdict() -> None:
    """ADR 0036: o pedido de ``issues: write`` fica num workflow e num caller à parte. No ci.yml,
    um caller antigo (sem a permissão) faria o GitHub recusar iniciar o CI de todo repositório."""
    for name in (*REUSABLE, *WITHOUT_KEY):
        workflow = _load(name)
        writers = {n for n, j in workflow["jobs"].items() if "issues" in j.get("permissions", {})}
        assert writers == ({"quebra-vidro"} if name == "quebra-vidro" else set()), name
        assert "issues" not in workflow["permissions"]
    (job,) = _load("quebra-vidro")["jobs"].values()
    assert job["permissions"] == {
        "contents": "read",
        "pull-requests": "read",
        "statuses": "read",
        "issues": "write",
    }
    assert "needs" not in job
    assert "github.event_name == 'push'" in job["if"]
    assert "default_branch" in job["if"]
    assert "environment" not in job
    assert "secrets.hermes-token" not in repr(job)
    assert _step(job, "hermes quebra-vidro")["continue-on-error"] is True
    assert "quebra-vidro" not in repr(_load("ci"))


def test_break_glass_caller_grants_exactly_what_the_audit_asks() -> None:
    text = (ROOT / "src/hermes/templates/quebra-vidro-caller.yml.tmpl").read_text()
    caller: dict[str, Any] = YAML(typ="safe").load(text.replace("@@", "x"))
    assert caller["permissions"] == _load("quebra-vidro")["jobs"]["quebra-vidro"]["permissions"]
    assert "/.github/workflows/quebra-vidro.yml@" in text
    assert "issues" not in (ROOT / "src/hermes/templates/caller.yml.tmpl").read_text()


def test_report_hash_comes_from_job_outputs() -> None:
    jobs = _load("ci")["jobs"]
    assert "needs.relatorio.outputs.relatorio-sha256" in _steps(jobs["assinar"])
    assert "needs.assinar.outputs.relatorio-sha256" in _steps(jobs["entrega"])


@pytest.mark.parametrize("name", [*REUSABLE, *WITHOUT_KEY])
def test_engine_code_is_pinned_to_the_workflow_commit(name: str) -> None:
    for job in _load(name)["jobs"].values():
        for step in job["steps"]:
            if "run" not in step:
                assert len(step["uses"].partition("@")[2]) == 40
                continue
            assert "uvx --from ./.hermes-engine hermes " in step["run"]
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


@pytest.mark.parametrize("name", PR_CODE_JOBS)
def test_reading_token_and_key_never_reach_the_step_with_pr_code(name: str) -> None:
    plan = _load("ci")["jobs"][name]
    reached = [
        i
        for i, s in enumerate(plan["steps"])
        if "steps.leitura.outputs" in repr(s) or ("private-key" in repr(s) and s["id"] != "engine")
    ]
    checkout = next(
        i
        for i, s in enumerate(plan["steps"])
        if "checkout" in s.get("uses", "") and "repository" not in s["with"]
    )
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
    ("ci", "metricas", "hermes metricas"),
    ("quebra-vidro", "quebra-vidro", "hermes quebra-vidro"),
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
    ("workflow", "job", "command"),
    [*OTHER_READERS, ("ci", "politica", " hermes ci "), ("ci", "relatorio", "hermes relatorio")],
)
def test_engine_knows_that_the_org_has_the_reading_app(
    workflow: str, job: str, command: str
) -> None:
    text = _step(_load(workflow)["jobs"][job], command)["env"]["HERMES_LEITURA_CONFIGURADA"]
    assert "vars.HERMES_LEITURA_CLIENT_ID" in text and "||" in text


@pytest.mark.parametrize("name", [*REUSABLE, *WITHOUT_KEY])
def test_uv_version_is_never_chosen_by_the_repository(name: str) -> None:
    for job in _load(name)["jobs"].values():
        for step in job["steps"]:
            if "setup-uv" in step.get("uses", ""):
                assert step["with"]["version"] == "latest"
                assert "version-file" not in step["with"]


@pytest.mark.parametrize(
    "name",
    [
        "promote-caller",
        "rollback-caller",
        "caller",
        "quebra-vidro-caller",
        "governance-caller",
        "novo-repo-caller",
        "org-config-ci",
    ],
)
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


_STATUS = ("always()", "cancelled()", "success()", "failure()")


@pytest.mark.parametrize("name", REUSABLE)
def test_no_job_is_skipped_by_a_skipped_ancestor(name: str) -> None:
    """Sem função de estado, o Actions aplica success() a TODOS os ancestrais: um ancestral
    pulado (gate desligado pelo nível) pula o job, mesmo com os needs diretos verdes. Foi o que
    parou a entrega da v0.38.1 no nível wood."""
    jobs = _load(name)["jobs"]

    def ancestors(job: str) -> set[str]:
        found: set[str] = set()
        pending = list(jobs[job].get("needs", []))
        while pending:
            parent = pending.pop()
            if parent not in found:
                found.add(parent)
                pending += jobs[parent].get("needs", [])
        return found

    for job, body in jobs.items():
        if any(s in str(body.get("if", "")) for s in _STATUS):
            continue
        skippable = sorted(a for a in ancestors(job) if "if" in jobs[a])
        assert not skippable, f"{job} seria pulado se {skippable} fosse pulado"


def test_org_simulation_only_reads_the_org_and_comments_with_the_pr_token() -> None:
    """ADR 0036, §5: a simulação do hermes-org.yml lê os repositórios e só escreve o comentário."""
    workflow = _load("org-simular")
    job = workflow["jobs"]["simular"]
    assert job["permissions"] == {"contents": "read", "pull-requests": "write"}
    app = next(s for s in job["steps"] if s.get("id") == "leitura")
    assert {k: v for k, v in app["with"].items() if k.startswith("permission-")} == {
        "permission-contents": "read"
    }
    step = _step(job, "hermes org simular")
    assert "uvx --from ./.hermes-engine hermes " in step["run"]
    assert step["env"]["HERMES_ENGINE_SHA"] == "${{ job.workflow_sha }}"
    assert "github.token" in step["env"]["GITHUB_TOKEN"]
    assert "--comentar" in step["run"]
    call = workflow.get("on") or workflow.get(True)
    assert not any(s.get("required") for s in call["workflow_call"]["secrets"].values())


def test_org_simulation_caller_pins_the_engine_tag() -> None:
    text = (ROOT / "src/hermes/templates/org-config-ci.yml.tmpl").read_text()
    assert "uses: @@ENGINE_REPO@@/.github/workflows/org-simular.yml@@@ENGINE_REF@@" in text
    assert "engine-ref: @@ENGINE_REF@@" in text
    assert "paths: [hermes-org.yml]" in text
    assert "HERMES_LEITURA_CHAVE: ${{ secrets.HERMES_LEITURA_CHAVE }}" in text


def test_job_context_only_in_steps() -> None:
    """O contexto ``job`` não existe no ``env`` do job: o GitHub recusa o arquivo inteiro."""
    for path in sorted(WORKFLOWS.glob("*.yml")):
        workflow = YAML(typ="safe").load(path.read_text(encoding="utf-8"))
        for name, job in (workflow.get("jobs") or {}).items():
            env = job.get("env") or {}
            bad = [k for k, v in env.items() if "job." in str(v)]
            assert not bad, f"{path.name}:{name}: {bad}"


ENGINE_ONLY = ("self-ci", "e2e")
"""CI do próprio engine: fica nos runners hospedados (docs/referencia/runners.md)."""
_RUNNERS = (
    "${{ vars.HERMES_RUNNER || 'ubuntu-latest' }}",
    "${{ vars.HERMES_RUNNER_LEVE || vars.HERMES_RUNNER || 'ubuntu-latest' }}",
)
_PRODUCT = sorted(p.stem for p in WORKFLOWS.glob("*.yml") if p.stem not in ENGINE_ONLY)


@pytest.mark.parametrize("name", _PRODUCT)
def test_no_product_job_hardcodes_the_runner(name: str) -> None:
    """Org sem runners hospedados (ARC no Kubernetes): todo job segue a variável HERMES_RUNNER."""
    jobs = _load(name)["jobs"]
    assert {n: j["runs-on"] for n, j in jobs.items() if j["runs-on"] not in _RUNNERS} == {}


@pytest.mark.parametrize("name", [*REUSABLE, *WITHOUT_KEY, "novo-repo", "org-simular"])
def test_every_reusable_workflow_passes_the_external_dagger_engine(name: str) -> None:
    assert _load(name)["env"]["HERMES_DAGGER_HOST"] == "${{ vars.HERMES_DAGGER_HOST }}"
