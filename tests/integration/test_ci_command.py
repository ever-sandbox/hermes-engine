"""``hermes ci`` local gera um hermes-report.json válido e o resumo em Markdown."""

import json
from pathlib import Path

import pytest

from hermes.contracts.report import HermesReport
from hermes.entrypoints.cli import main
from tests.integration.test_cli import commit, git, write

ENGINE = ["--engine-repo", "acme/hermes-engine", "--engine-ref", "hermes/v0.3.0"]


def test_ci_local_writes_valid_report(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    for var in ("GITHUB_EVENT_NAME", "GITHUB_STEP_SUMMARY", "GITHUB_RUN_ID"):
        monkeypatch.delenv(var, raising=False)
    git(tmp_path, "init", "-q", "-b", "main")
    git(tmp_path, "config", "user.email", "dev@example.com")
    git(tmp_path, "config", "user.name", "dev")
    write(tmp_path, "apps/api/Api.csproj", "<Project/>")
    assert main(["init", "--repo", str(tmp_path), "--produto", "loja", *ENGINE]) == 0
    base = commit(tmp_path, "chore: init")
    write(tmp_path, "apps/api/X.cs")
    commit(tmp_path, "feat: x")
    report_path = tmp_path / "out" / "hermes-report.json"
    code = main(["ci", "--repo", str(tmp_path), "--base", base, "--report", str(report_path)])
    assert code == 0
    report = HermesReport.model_validate(json.loads(report_path.read_text()))
    assert report.run.event == "local"
    assert [t.id for t in report.plan.targets if t.selected] == ["apps-api"]
    assert report.gates[0].gate == "compliance"
    assert "Hermes · ✅ CI aprovado" in capsys.readouterr().out


def test_ci_with_root_target(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Regressão: alvo na raiz do repo (path '.') gerava relatório inválido."""
    for var in ("GITHUB_EVENT_NAME", "GITHUB_STEP_SUMMARY", "GITHUB_RUN_ID"):
        monkeypatch.delenv(var, raising=False)
    git(tmp_path, "init", "-q", "-b", "main")
    git(tmp_path, "config", "user.email", "dev@example.com")
    git(tmp_path, "config", "user.name", "dev")
    write(tmp_path, "Service.csproj", "<Project/>")
    assert main(["init", "--repo", str(tmp_path), "--produto", "svc", *ENGINE]) == 0
    commit(tmp_path, "chore: init")
    report_path = tmp_path / "hermes-report.json"
    assert main(["ci", "--repo", str(tmp_path), "--report", str(report_path)]) == 0
    report = HermesReport.model_validate(json.loads(report_path.read_text()))
    assert [(t.id, t.path, t.selected) for t in report.plan.targets] == [("root", ".", True)]
    capsys.readouterr()


def test_policy_job_writes_its_part_the_gate_list_and_a_short_summary(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """ADR 0032: o job Política avalia as regras, diz quais gates rodam e junta-se depois."""
    for var in ("GITHUB_EVENT_NAME", "GITHUB_STEP_SUMMARY", "GITHUB_RUN_ID"):
        monkeypatch.delenv(var, raising=False)
    outputs = tmp_path / "outputs"
    monkeypatch.setenv("GITHUB_OUTPUT", str(outputs))
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    git(repo, "config", "user.email", "dev@example.com")
    git(repo, "config", "user.name", "dev")
    write(repo, "apps/api/Api.csproj", "<Project/>")
    assert main(["init", "--repo", str(repo), "--produto", "loja", *ENGINE]) == 0
    commit(repo, "chore: init")
    part = tmp_path / "hermes-report-politica.json"
    code = main(["ci", "--repo", str(repo), "--gate", "politica", "--report", str(part)])
    assert code == 0
    report = HermesReport.model_validate_json(part.read_text())
    assert report.gates[0].gate == "compliance"
    assert all(g.status.startswith("skipped") for g in report.gates[1:])
    assert not any(f.rule_id == "ENG001" and "secrets" in f.message for f in report.findings)
    written = outputs.read_text()
    assert "gates=,secrets," in written
    assert "entregar=false" in written
    out = capsys.readouterr().out
    assert "✅ Política" in out
    assert "Plano:" not in out
    merged = tmp_path / "hermes-report.json"
    monkeypatch.setenv("HERMES_GATES", "")
    assert main(["relatorio", "juntar", "--partes", str(tmp_path), "--report", str(merged)]) == 0
    together = HermesReport.model_validate_json(merged.read_text())
    assert [(g.gate, g.status) for g in together.gates] == [
        (g.gate, g.status) for g in report.gates
    ]
    assert together.gates[0].findings == report.findings
