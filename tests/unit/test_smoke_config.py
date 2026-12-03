"""CFG014: smoke ligado sem nada para testar é aviso, nunca bloqueio."""

from datetime import date
from pathlib import Path

import pytest

from hermes.adapters.worktree import Worktree
from hermes.domain.findings import ExitCode, exit_code_for
from hermes.services.validation import validate_worktree

BASE = """version: 2
produto: loja
ciclo:
  ambientes:
    - {{nome: dev, automatico: true, smoke: {smoke}}}
seguranca: {{nivel: wood}}
engine: {{ref: hermes/v0.31.0}}
"""
CHECK = "alvos: {{smoke: {{{target}: {{porta: 8080}}}}}}\n"


def _rules(root: Path, text: str, csproj: bool = True) -> list[str]:
    (root / "hermes.yml").write_text(text)
    if csproj:
        (root / "apps" / "backend" / "loja-api").mkdir(parents=True, exist_ok=True)
        (root / "apps" / "backend" / "loja-api" / "Api.csproj").write_text("<Project/>\n")
    findings = validate_worktree(Worktree(root), None, date(2026, 12, 3))
    assert exit_code_for(findings) is ExitCode.PASS
    return [f.rule_id for f in findings]


def test_smoke_without_any_check_is_a_warning(tmp_path: Path) -> None:
    assert _rules(tmp_path, BASE.format(smoke="true")) == ["CFG014"]


def test_check_of_a_target_that_does_not_exist_does_not_count(tmp_path: Path) -> None:
    text = BASE.format(smoke="true") + CHECK.format(target="outro")
    assert _rules(tmp_path, text) == ["CFG014"]


@pytest.mark.parametrize("smoke", ["true", "false"])
def test_with_a_check_or_without_smoke_there_is_nothing_to_say(tmp_path: Path, smoke: str) -> None:
    text = BASE.format(smoke=smoke) + CHECK.format(target="loja-api")
    assert _rules(tmp_path, text) == []
    assert _rules(tmp_path, BASE.format(smoke="false")) == []


def test_repository_without_targets_is_not_warned(tmp_path: Path) -> None:
    assert _rules(tmp_path, BASE.format(smoke="true"), csproj=False) == []
