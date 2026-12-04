"""Orquestração do ``hermes politicas auditar`` com OPA falso, sem rede."""

import hashlib
import json
import stat
import subprocess
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from hermes import __version__
from hermes.adapters import opa
from hermes.adapters.github import GitHubClient
from hermes.entrypoints import politicas_commands
from hermes.entrypoints.cli import main
from hermes.services.politicas import Audit, audit, summary_lines
from tests.unit.test_politicas_coleta import FakeGitHub, _org_state, _repo_state

CATALOGO = """version: 1
politica: {codigo: POL-ACME-GH-001, titulo: Política, versao: "1.0", data: 2026-11-16}
parametros: {camada: green}
dominios: [{id: REPO, nome: Repositórios}, {id: IAM, nome: Identidade}]
regras:
  - {id: GOV-REPO-001, dominio: REPO, checagem: repo_nome}
  - {id: GOV-IAM-002, dominio: IAM, checagem: iam_colaboradores_diretos}
  - {id: GOV-ORG-001, dominio: ORG, checagem: null}
"""
RELATORIO = {
    "version": 1,
    "gerado_em": "2026-11-30T12:00:00Z",
    "org": "acme",
    "politica": {"codigo": "POL-ACME-GH-001", "versao": "1.0"},
    "resumo": {
        "conforme": 0,
        "parcial": 0,
        "nao_conforme": 2,
        "a_verificar": 1,
        "nao_aplicavel": 0,
    },
    "regras": [
        {
            "id": "GOV-IAM-002",
            "status": "nao_conforme",
            "motivo": None,
            "achados": [{"alvo": "repo vendas-loja-api", "mensagem": "colaborador direto"}],
        },
        {
            "id": "GOV-ORG-001",
            "status": "a_verificar",
            "motivo": "sem checagem automática",
            "achados": [],
        },
        {"id": "GOV-REPO-001", "status": "nao_conforme", "motivo": None, "achados": []},
    ],
}


def _inputs(tmp_path: Path) -> Audit:
    regras = tmp_path / "policy"
    regras.mkdir()
    catalogo = tmp_path / "catalogo.yml"
    catalogo.write_text(CATALOGO, encoding="utf-8")
    return Audit("acme", catalogo, regras, tmp_path / "saida")


def _gh() -> GitHubClient:
    return FakeGitHub({**_org_state(), **_repo_state()})


def test_audit_writes_state_and_report_as_returned(tmp_path: Path) -> None:
    request = _inputs(tmp_path)
    seen: list[tuple[Path, Path, Path]] = []

    def fake_opa(regras: Path, catalogo: Path, estado: Path) -> Any:
        seen.append((regras, catalogo, estado))
        assert json.loads(estado.read_text(encoding="utf-8"))["org"]["login"] == "acme"
        return RELATORIO

    result = audit(_gh(), request, fake_opa)
    assert seen == [(request.regras, request.catalogo, request.saida / "estado.json")]
    assert result.relatorio == request.saida / "conformidade.json"
    saved = json.loads(result.relatorio.read_text(encoding="utf-8"))
    provenance = saved.pop("proveniencia")
    assert saved == RELATORIO
    assert provenance["engine"] == {"versao": __version__}
    assert provenance["estado"]["version"] == 2
    digest = hashlib.sha256(request.catalogo.read_bytes()).hexdigest()
    assert provenance["catalogo"] == {"sha256": digest}


def _provenance(request: Audit) -> Any:
    return audit(_gh(), request, lambda *_: RELATORIO).value["proveniencia"]


def test_provenance_changes_with_rules_and_names_the_commit(tmp_path: Path) -> None:
    request = _inputs(tmp_path)
    assert _provenance(request)["regras"]["commit"] is None
    (request.regras / "a.rego").write_text("package a\n", encoding="utf-8")
    first = _provenance(request)["regras"]["sha256"]
    (request.regras / "notas.md").write_text("não é regra\n", encoding="utf-8")
    assert _provenance(request)["regras"]["sha256"] == first
    (request.regras / "a.rego").write_text("package b\n", encoding="utf-8")
    assert _provenance(request)["regras"]["sha256"] != first
    for args in (
        ("init", "-q"),
        ("add", "."),
        ("-c", "user.name=a", "-c", "user.email=a@b.c", "commit", "-qm", "x"),
    ):
        subprocess.run(["git", "-C", str(request.regras), *args], check=True)
    commit = _provenance(request)["regras"]["commit"]
    assert commit is not None and len(commit) == 40
    (request.regras / "a.rego").write_text("package c\n", encoding="utf-8")
    assert _provenance(request)["regras"]["commit"] is None  # não é o que está no commit


def test_history_keeps_one_dated_copy_per_run(tmp_path: Path) -> None:
    request = replace(_inputs(tmp_path), historico=tmp_path / "historico")
    for day in (1, 2):
        audit(_gh(), request, lambda *_: RELATORIO, datetime(2026, 12, day, 10, 30, 5, tzinfo=UTC))
    folder = tmp_path / "historico" / "acme"
    assert sorted(p.name for p in folder.iterdir()) == [
        "20261201T103005Z-conformidade.json",
        "20261201T103005Z-estado.json",
        "20261202T103005Z-conformidade.json",
        "20261202T103005Z-estado.json",
    ]
    saved = (folder / "20261202T103005Z-conformidade.json").read_text(encoding="utf-8")
    assert saved == (request.saida / "conformidade.json").read_text(encoding="utf-8")
    with pytest.raises(FileExistsError):
        audit(_gh(), request, lambda *_: RELATORIO, datetime(2026, 12, 2, 10, 30, 5, tzinfo=UTC))


def test_summary_warns_partial_collection_old_rules_and_validity() -> None:
    assert "não conferem se a coleta está completa" in summary_lines(RELATORIO, CATALOGO, "c")[-1]
    partial = {**RELATORIO, "coleta": {"completa": False, "motivo": "viu 1 de 2"}}
    assert "coleta incompleta: viu 1 de 2" in summary_lines(partial, CATALOGO, "c")[-1]
    full = {**RELATORIO, "coleta": {"completa": True}, "valido_ate": "2026-12-07T12:00:00Z"}
    assert summary_lines(full, CATALOGO, "c")[3:] == ["  relatório válido até 2026-12-07T12:00:00Z"]


def test_audit_only_collect_skips_opa(tmp_path: Path) -> None:
    request = Audit("acme", tmp_path / "nao-existe.yml", tmp_path / "nada", tmp_path / "out")
    result = audit(_gh(), request, None)
    assert result.relatorio is None and result.estado.is_file()


def test_audit_rejects_missing_rules_dir_and_bad_report(tmp_path: Path) -> None:
    request = _inputs(tmp_path)
    with pytest.raises(FileNotFoundError):
        audit(
            _gh(),
            Audit("acme", request.catalogo, tmp_path / "x", request.saida),
            lambda *_: RELATORIO,
        )
    with pytest.raises(ValueError, match="não é um objeto"):
        audit(_gh(), request, lambda *_: None)


def test_summary_counts_and_failing_rules_per_domain() -> None:
    lines = summary_lines(RELATORIO, CATALOGO, "catalogo.yml")
    assert lines[0] == (
        "Conformidade da org acme: conforme 0 · parcial 0 · nao conforme 2 · a verificar 1"
        " · nao aplicavel 0"
    )
    assert lines[1:3] == ["  IAM: GOV-IAM-002", "  REPO: GOV-REPO-001"]
    clean = {"org": "acme", "regras": [{"id": "GOV-X-001", "status": "conforme"}]}
    assert summary_lines(clean, "regras: []\n", "c")[1:2] == ["  nenhuma regra não conforme"]
    assert "conforme 1" in summary_lines(clean, "regras: []\n", "c")[0]


def test_command_prints_summary_and_exits_zero(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    request = _inputs(tmp_path)
    monkeypatch.setattr(politicas_commands, "client_from_env", _gh)
    monkeypatch.setattr(politicas_commands, "run_local", lambda *_: RELATORIO)
    argv = [
        "politicas",
        "auditar",
        "--org",
        "acme",
        "--catalogo",
        str(request.catalogo),
        "--regras",
        str(request.regras),
        "--saida",
        str(request.saida),
        "--opa",
        "local",
        "--historico",
        str(tmp_path / "historico"),
    ]
    assert main(argv) == 0
    assert len(list((tmp_path / "historico" / "acme").iterdir())) == 2
    out = capsys.readouterr().out
    assert "nao conforme 2" in out and "IAM: GOV-IAM-002" in out
    assert (request.saida / "conformidade.json").is_file()


def test_command_opa_failure_is_infra_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    request = _inputs(tmp_path)

    def broken(*_: Any) -> Any:
        raise opa.OpaError("data.hermes.politicas.relatorio indefinido")

    monkeypatch.setattr(politicas_commands, "client_from_env", _gh)
    monkeypatch.setattr(politicas_commands, "run_container", broken)
    argv = [
        "politicas",
        "auditar",
        "--org",
        "acme",
        "--catalogo",
        str(request.catalogo),
        "--regras",
        str(request.regras),
        "--saida",
        str(request.saida),
    ]
    assert main(argv) == 4
    assert "indefinido" in capsys.readouterr().err


def test_parse_eval_extracts_value_or_fails() -> None:
    out = json.dumps({"result": [{"expressions": [{"value": {"version": 1}}]}]})
    assert opa.parse_eval(out) == {"version": 1}
    with pytest.raises(opa.OpaError, match="indefinido"):
        opa.parse_eval("{}")
    with pytest.raises(opa.OpaError, match="não é JSON"):
        opa.parse_eval("erro")


def test_run_local_uses_opa_from_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake = tmp_path / "bin" / "opa"
    fake.parent.mkdir()
    value = {"result": [{"expressions": [{"value": {"ok": True}}]}]}
    fake.write_text(f"#!/bin/sh\necho '{json.dumps(value)}'\n", encoding="utf-8")
    fake.chmod(fake.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setenv("PATH", str(fake.parent))
    assert opa.run_local(tmp_path, tmp_path / "c.yml", tmp_path / "e.json") == {"ok": True}
    fake.write_text("#!/bin/sh\necho 'rego_parse_error' >&2\nexit 1\n", encoding="utf-8")
    with pytest.raises(opa.OpaError, match="rego_parse_error"):
        opa.run_local(tmp_path, tmp_path / "c.yml", tmp_path / "e.json")
    monkeypatch.setenv("PATH", str(tmp_path / "vazio"))
    with pytest.raises(opa.OpaError, match="não encontrado"):
        opa.run_local(tmp_path, tmp_path / "c.yml", tmp_path / "e.json")
