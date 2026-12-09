"""Quando o E2E roda num PR, e as garantias do workflow dele."""

from pathlib import Path
from typing import Any

import pytest
from ruamel.yaml import YAML
from tools.e2e_scope import should_run

ROOT = Path(__file__).resolve().parents[2]


def _pr(*labels: str, action: str = "synchronize", added: str = "") -> dict[str, Any]:
    pr = {"labels": [{"name": n} for n in labels]}
    return {"action": action, "label": {"name": added}, "pull_request": pr}


@pytest.mark.parametrize("event", ["schedule", "workflow_dispatch"])
def test_outside_a_pr_it_always_runs(event: str) -> None:
    assert should_run(event, {}, [])


@pytest.mark.parametrize(
    ("path", "runs"),
    [
        (".github/workflows/ci.yml", True),
        (".github/workflows/promote.yml", True),
        (".github/workflows/rollback.yml", True),
        (".github/workflows/quebra-vidro.yml", True),
        ("images/hermes-liquibase/Dockerfile", True),
        # O E2E é portão da tag: código do engine e o próprio E2E não disparam no PR.
        ("src/hermes/services/promote.py", False),
        ("src/hermes/templates/caller.yml.tmpl", False),
        ("tests/e2e/lab/hub.py", False),
        (".github/workflows/e2e.yml", False),
        ("tools/e2e_scope.py", False),
        ("uv.lock", False),
        ("docs/index.md", False),
        (".github/workflows/org-setup.yml", False),
    ],
)
def test_critical_paths(path: str, runs: bool) -> None:
    assert should_run("pull_request", _pr(), ["docs/x.md", path]) is runs


def test_the_label_is_enough_and_other_labels_do_not_start_it_again() -> None:
    assert should_run("pull_request", _pr("e2e"), ["docs/x.md"])
    assert should_run("pull_request", _pr("e2e", action="labeled", added="e2e"), [])
    other = _pr("docs", action="labeled", added="docs")
    assert not should_run("pull_request", other, [".github/workflows/ci.yml"])


def test_the_tag_gate_can_run_it_on_main() -> None:
    """Antes da tag, o E2E é disparado na ``main``: o workflow aceita disparo manual."""
    text = (ROOT / ".github/workflows/e2e.yml").read_text(encoding="utf-8")
    workflow = YAML(typ="safe").load(text)
    triggers = workflow.get("on", workflow.get(True))
    assert list(triggers) == ["workflow_dispatch"]  # nunca em PR, na noite nem na tag


def test_the_workflow_has_no_secret_and_only_reads() -> None:
    text = (ROOT / ".github/workflows/e2e.yml").read_text(encoding="utf-8")
    workflow = YAML(typ="safe").load(text)
    assert workflow["permissions"] == {"contents": "read"}
    assert all("permissions" not in job for job in workflow["jobs"].values())
    assert "secrets." not in text and "pull_request_target" not in text
    uses = [s["uses"] for j in workflow["jobs"].values() for s in j["steps"] if "uses" in s]
    assert all(len(u.partition("@")[2]) == 40 for u in uses)


def test_the_engine_has_no_switch_for_the_lab() -> None:
    """O laboratório troca a rede em volta do processo, nunca o código: não há variável, opção ou
    URL de API alternativa em ``src/``."""
    found = [
        str(path.relative_to(ROOT))
        for path in (ROOT / "src").rglob("*.py")
        if any(
            word in path.read_text(encoding="utf-8") for word in ("E2E", "insecure", "HERMES_API")
        )
    ]
    assert not found


def test_the_required_check_never_waits_for_the_e2e() -> None:
    """``Hermes CI`` (único check exigido) não depende do E2E: pulado, ele não segura o PR."""
    load = YAML(typ="safe").load
    self_ci = load((ROOT / ".github/workflows/self-ci.yml").read_text(encoding="utf-8"))
    e2e = load((ROOT / ".github/workflows/e2e.yml").read_text(encoding="utf-8"))
    assert self_ci["jobs"]["hermes-ci"]["name"] == "Hermes CI"
    assert set(self_ci["jobs"]["hermes-ci"]["needs"]) <= set(self_ci["jobs"]) - {"hermes-ci"}
    assert all(job.get("name") != "Hermes CI" for job in e2e["jobs"].values())


def test_slow_tests_leave_only_the_pr() -> None:
    """PR pula os testes ``lento``; fila de merge e main rodam todos."""
    text = (ROOT / ".github/workflows/self-ci.yml").read_text(encoding="utf-8")
    steps = YAML(typ="safe").load(text)["jobs"]["test"]["steps"]
    runs = {s.get("if", ""): s["run"] for s in steps if "pytest" in s.get("run", "")}
    assert "not lento" in runs["github.event_name == 'pull_request'"]
    assert "lento" not in runs["github.event_name != 'pull_request'"]
