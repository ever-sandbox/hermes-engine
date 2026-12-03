"""O resultado dos scanners vem do relatório estruturado e de configuração fixa do engine."""

import json

import pytest

from hermes.adapters.containers import RunResult, _escape
from hermes.domain.levels import Enforcement, Gate
from hermes.domain.recipes import GATE_RECIPES, SOURCE_MOUNT
from hermes.domain.scan_reports import read_report
from hermes.domain.source_scope import EXCLUDED, versioned_outputs
from hermes.domain.status import CheckStatus
from hermes.services.execute import _judge


def _vuln(severity: str, number: int) -> dict[str, str]:
    return {
        "VulnerabilityID": f"CVE-2026-{number}",
        "Severity": severity,
        "PkgName": "lib",
        "InstalledVersion": "1.0",
        "FixedVersion": "1.1",
    }


def _trivy(*severities: str) -> str:
    found = [_vuln(s, n) for n, s in enumerate(severities)]
    return json.dumps({"Results": [{"Target": "package-lock.json", "Vulnerabilities": found}]})


def _gate(gate: Gate, report: str):  # type: ignore[no-untyped-def]
    return _judge(gate, Enforcement.BLOCK, RunResult(True, 0, "", 0, report=report), None)


def test_critical_in_the_middle_of_many_is_never_waivable() -> None:
    """Quem decide é o relatório inteiro, não o resumo."""
    _, finding = _gate(Gate.VULNERABILITY, _trivy(*["HIGH"] * 60, "CRITICAL", *["HIGH"] * 60))
    assert finding is not None
    assert not finding.waivable
    assert "CRITICAL CVE-2026-60" in finding.message
    assert "... e mais 91" in finding.message


def test_only_high_stays_waivable_and_none_passes() -> None:
    _, finding = _gate(Gate.VULNERABILITY, _trivy("HIGH"))
    assert finding is not None
    assert finding.waivable
    gate, nothing = _gate(Gate.VULNERABILITY, json.dumps({"Results": None}))
    assert (gate.status, nothing) == (CheckStatus.PASSED, None)


@pytest.mark.parametrize("gate", [Gate.SECRETS, Gate.SAST, Gate.VULNERABILITY])
@pytest.mark.parametrize("text", ["", "{", "null", "[1]", '"x"'])
def test_unreadable_report_is_never_a_pass(gate: Gate, text: str) -> None:
    result, finding = _gate(gate, text)
    assert result.status is CheckStatus.ERROR
    assert finding is not None
    assert finding.rule_id == "INF001"


def test_semgrep_finding_ignored_by_comment_still_counts() -> None:
    """Com --disable-nosem o Semgrep lista o achado mas sai com 0: o relatório decide."""
    item = {
        "path": "/src/a/um.py",
        "start": {"line": 3},
        "check_id": "shell-true",
        "extra": {"severity": "ERROR", "message": "shell\n  true", "is_ignored": True},
    }
    _, finding = _gate(Gate.SAST, json.dumps({"results": [item]}))
    assert finding is not None
    assert finding.rule_id == "SAS001"
    assert "a/um.py:3: shell-true (ERROR): shell true" in finding.message


def test_secret_report_never_carries_the_secret() -> None:
    item = {"File": "/hermes-scan/repo/app.py", "StartLine": 1, "RuleID": "github-pat"}
    scan = read_report(Gate.SECRETS, json.dumps([{**item, "Secret": "nunca-imprimir"}]))
    assert scan is not None
    assert scan.lines == ("app.py:1: github-pat",)


def test_scanner_configuration_comes_from_the_engine() -> None:
    secrets, sast = GATE_RECIPES[Gate.SECRETS], GATE_RECIPES[Gate.SAST]
    command = " ".join(secrets.commands[0])
    assert "--ignore-gitleaks-allow" in command
    assert "--config /hermes-cfg/gitleaks.toml" in command
    assert "--gitleaks-ignore-path /hermes-cfg/nenhum" in command
    # A pasta escaneada não é a raiz do repo: o gitleaks leria o .gitleaksignore dela.
    assert secrets.commands[0][2] != secrets.mount
    assert secrets.mount.startswith(secrets.commands[0][2] + "/")
    assert "--disable-nosem" in sast.commands[0]
    for gate in (Gate.VULNERABILITY, Gate.SCA):
        assert "--ignorefile /hermes-cfg/trivyignore" in " ".join(GATE_RECIPES[gate].commands[0])
        assert "--config /hermes-cfg/trivy.yaml" in " ".join(GATE_RECIPES[gate].commands[0])
        assert dict(GATE_RECIPES[gate].files)["/hermes-cfg/trivyignore"] == ""
    # Trivy e Semgrep procuram configuração no diretório atual.
    for gate in (Gate.SECRETS, Gate.SAST, Gate.VULNERABILITY, Gate.SCA):
        assert GATE_RECIPES[gate].workdir != SOURCE_MOUNT


def test_versioned_build_folders_are_scanned_for_secrets() -> None:
    files = [
        "apps/web/dist/a.js",
        "apps/web/dist/assets/bin/b.js",
        "lib/bin/x",
        "obj",
        "src/app.py",
        "binarios/x",
        ".venv/x",
        "a/.venv/x",
        "ação/target/y",
    ]
    assert versioned_outputs(files) == (
        ".venv",
        "apps/web/dist",
        "ação/target",
        "lib/bin",
        "obj",
    )
    assert versioned_outputs(["src/app.py"]) == ()
    assert [r for r in GATE_RECIPES.values() if r.versioned] == [GATE_RECIPES[Gate.SECRETS]]
    assert ".git" in EXCLUDED


def test_folder_names_are_literal_in_the_filter() -> None:
    assert _escape("lib/[novo]/dist") == "lib/\\[novo\\]/dist"
