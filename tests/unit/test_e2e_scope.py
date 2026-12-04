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
        ("src/hermes/services/promote.py", True),
        ("src/hermes/templates/caller.yml.tmpl", True),
        (".github/workflows/ci.yml", True),
        ("tests/e2e/lab/hub.py", True),
        ("uv.lock", True),
        ("docs/index.md", False),
        ("src/hermes/services/politicas.py", False),
        (".github/workflows/org-setup.yml", False),
    ],
)
def test_critical_paths(path: str, runs: bool) -> None:
    assert should_run("pull_request", _pr(), ["docs/x.md", path]) is runs


def test_the_label_is_enough_and_other_labels_do_not_start_it_again() -> None:
    assert should_run("pull_request", _pr("e2e"), ["docs/x.md"])
    assert should_run("pull_request", _pr("e2e", action="labeled", added="e2e"), [])
    other = _pr("docs", action="labeled", added="docs")
    assert not should_run("pull_request", other, ["src/hermes/services/promote.py"])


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
