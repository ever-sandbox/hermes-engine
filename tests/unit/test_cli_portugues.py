"""CLI em português (ENG-P1-13/14/15/16): ajuda, erros, doctor e ambientes."""

from datetime import date
from pathlib import Path

import pytest

from hermes.adapters.worktree import Worktree
from hermes.entrypoints.argparse_pt import translate_error
from hermes.entrypoints.cli import main
from hermes.services.doctor import run_doctor


def test_help_is_in_portuguese_and_every_command_has_a_description(
    capsys: pytest.CaptureFixture[str],
) -> None:
    with pytest.raises(SystemExit) as done:
        main(["--ajuda"])
    assert done.value.code == 0
    out = capsys.readouterr().out
    assert out.startswith("uso: hermes")
    assert "opções:" in out and "comandos:" in out
    assert "usage:" not in out and "show this help" not in out
    for name in ("validate", "plan", "init", "doctor", "ci", "status", "promote", "rollback"):
        line = next(x for x in out.splitlines() if x.strip().startswith(name + " "))
        assert len(line.split()) > 1, name


def test_argparse_errors_are_translated(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as done:
        main(["plan"])
    assert done.value.code == 2
    assert "✗ hermes plan: faltam os argumentos: --base" in capsys.readouterr().err
    assert translate_error("argument --modo: invalid choice: 'x' (choose from 'a', 'b')") == (
        "argumento --modo: opção inválida: 'x' (escolha entre 'a', 'b')"
    )


def test_outside_git_is_a_config_error_with_a_way_out(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["plan", "--repo", str(tmp_path), "--base", "HEAD"]) == 2
    err = capsys.readouterr().err
    assert "✗ config: esta pasta não é um repositório git; rode dentro do clone" in err
    assert "Códigos de saída" in err
    assert "fatal:" not in err


def test_ambientes_without_config_says_cfg002_and_what_to_do(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["ambientes", "--repo", str(tmp_path)]) == 2
    assert "✗ CFG002 hermes.yml não encontrado. Rode `hermes init`" in capsys.readouterr().err


class _NoGit:
    def ensure_full_history(self) -> None:
        return None

    def is_shallow(self) -> bool:
        return False


def test_doctor_skips_what_has_nothing_to_check(tmp_path: Path) -> None:
    checks = {c.name: c for c in run_doctor(Worktree(tmp_path), _NoGit(), None, date.today())}  # type: ignore[arg-type]
    for name in ("teams", "app", "padrão", "kustomize"):
        assert checks[name].skipped, name
    assert checks["teams"].detail == "pulado (sem caller)"
    assert checks["padrão"].detail == "pulado (sem targets para conferir)"
    assert not checks["targets"].ok
