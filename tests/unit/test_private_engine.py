"""Engine privado ou interno: o código dele fica na cópia do repositório e não é do repositório."""

from pathlib import Path

import pytest

from hermes.adapters.worktree import Worktree, read_template
from hermes.domain.branding import header
from hermes.domain.source_scope import ENGINE_DIR, EXCLUDED, versioned_outputs
from hermes.entrypoints.event_context import brand
from tests.unit.test_workflows import REUSABLE, WITHOUT_KEY, WORKFLOWS, _load

ORG = "version: 1\nengine: {repo: acme/hermes-engine, ref: hermes/v0.43.0}\n"
ORG += "registry: ghcr.io/acme\naprovadores_padrao: [ana]\n"


def test_engine_checkout_is_not_part_of_the_repository(tmp_path: Path) -> None:
    (tmp_path / ENGINE_DIR / "src").mkdir(parents=True)
    (tmp_path / ENGINE_DIR / "pyproject.toml").write_text("[project]\n")
    (tmp_path / ENGINE_DIR / "src" / "Dockerfile").write_text("FROM x\n")
    (tmp_path / "app").mkdir()
    (tmp_path / "app" / "pyproject.toml").write_text("[project]\n")
    (tmp_path / "app" / ENGINE_DIR).mkdir()
    (tmp_path / "app" / ENGINE_DIR / "x").write_text("x")
    assert Worktree(tmp_path).list_files() == ("app/.hermes-engine/x", "app/pyproject.toml")
    assert ENGINE_DIR in EXCLUDED
    assert versioned_outputs(["src/a.py"]) == ()


def test_empty_icon_hides_the_engine_icon_that_a_private_engine_cannot_serve() -> None:
    default = brand(ORG, "hermes-org.yml", "acme/loja")
    assert default.icon.startswith("https://raw.githubusercontent.com/acme/hermes-engine/")
    hidden = brand(ORG + "identidade: {icone: ''}\n", "hermes-org.yml", "acme/loja")
    assert hidden.icon == ""
    assert "<img" not in header(hidden, "CI")
    own = brand(ORG + "identidade: {icone: 'https://x.example/i.png'}\n", "hermes-org.yml", "a/b")
    assert own.icon == "https://x.example/i.png"


def test_generated_makefile_tells_how_to_reach_a_private_engine() -> None:
    assert "gh auth setup-git" in read_template("novo/Makefile.tmpl")


# Nenhum job baixa o engine por
# git+https anônimo. Cada job faz checkout do engine (commit do workflow) e roda dali.
ENGINE_WORKFLOWS = (*REUSABLE, *WITHOUT_KEY, "org-simular", "novo-repo")
ENGINE_CHECKOUT = {
    "repository": "${{ job.workflow_repository }}",
    "ref": "${{ job.workflow_sha }}",
    "path": ".hermes-engine",
    "token": "${{ steps.engine.outputs.token || github.token }}",
    "persist-credentials": False,
}


def _engine_jobs() -> list[tuple[str, str]]:
    return [
        (name, job)
        for name in ENGINE_WORKFLOWS
        for job, found in _load(name)["jobs"].items()
        if any("uvx" in s.get("run", "") for s in found["steps"])
    ]


def test_no_workflow_downloads_the_engine_anonymously() -> None:
    for path in sorted(WORKFLOWS.glob("*.yml")):
        assert "git+https" not in path.read_text(encoding="utf-8"), path.name


@pytest.mark.parametrize(("name", "job"), _engine_jobs())
def test_every_engine_command_runs_from_the_engine_checkout(name: str, job: str) -> None:
    """O último checkout antes de cada ``uvx`` é o do engine: o checkout do repositório apaga a
    pasta de trabalho, então o do engine vem depois dele."""
    steps = _load(name)["jobs"][job]["steps"]
    last = None
    for step in steps:
        if "checkout" in step.get("uses", ""):
            last = step.get("with") or {}
        if "uvx" in step.get("run", ""):
            assert step["run"].startswith("uvx --from ./.hermes-engine hermes ")
            assert last == ENGINE_CHECKOUT, f"{name}:{job}: {step['run']}"


@pytest.mark.parametrize(("name", "job"), _engine_jobs())
def test_engine_token_is_the_reading_app_only_for_the_engine(name: str, job: str) -> None:
    """Sem App Leitura (ou sem ela no engine), o GITHUB_TOKEN lê o engine público."""
    workflow = _load(name)
    found = workflow["jobs"][job]
    token = [s for s in found["steps"] if s.get("id") == "engine"]
    assert len(token) == 1
    assert token[0]["if"] == "env.HERMES_TEM_LEITURA == 'true'"
    assert token[0]["continue-on-error"] is True
    assert token[0]["with"] == {
        "client-id": "${{ vars.HERMES_LEITURA_CLIENT_ID }}",
        "private-key": "${{ secrets.HERMES_LEITURA_CHAVE }}",
        "repositories": "${{ job.workflow_repository }}",
        "permission-contents": "read",
    }
    first = next(i for i, s in enumerate(found["steps"]) if "uvx" in s.get("run", ""))
    assert found["steps"].index(token[0]) < first
    assert "secrets.HERMES_LEITURA_CHAVE != ''" in found["env"]["HERMES_TEM_LEITURA"]
    call = workflow.get("on") or workflow.get(True)
    assert "HERMES_LEITURA_CHAVE" in call["workflow_call"]["secrets"]
    # O token só vai para o checkout do engine, nunca para um passo que roda algo.
    for step in found["steps"]:
        if "steps.engine.outputs" in repr(step):
            assert step.get("with", {}).get("path") == ".hermes-engine"
