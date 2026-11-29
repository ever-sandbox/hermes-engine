"""Promoção sob demanda pela CLI: caller gerado pelo init, doctor e recusas."""

from pathlib import Path

import pytest

from hermes.entrypoints.cli import main
from tests.integration.test_cli import repo

__all__ = ["repo"]


def test_init_generates_the_on_demand_promotion_caller(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    caller = (repo / ".github/workflows/hermes-promover.yml").read_text()
    assert "acme/hermes-engine/.github/workflows/promote.yml@hermes/v0.1.0" in caller
    assert "workflow_dispatch" in caller
    assert main(["doctor", "--repo", str(repo)]) == 0
    assert "✓ promover" in capsys.readouterr().out
    (repo / ".github/workflows/hermes-promover.yml").unlink()
    assert main(["doctor", "--repo", str(repo)]) == 0  # aviso, não bloqueia
    assert "! promover" in capsys.readouterr().out


@pytest.mark.parametrize("env", ["inexistente", "dev"])
def test_on_demand_promotion_refuses_invalid_destination(
    repo: Path, env: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("HERMES_TOKEN", "x")
    monkeypatch.setenv("GITHUB_REPOSITORY", "acme/loja")
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    assert main(["promote", "--repo", str(repo), "--ambiente", env]) == 2
    assert f"✗ ambiente '{env}'" in capsys.readouterr().err
