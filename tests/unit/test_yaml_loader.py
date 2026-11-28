from pathlib import Path

import pytest

from hermes.adapters.yaml_loader import ContractError, load_contract, load_yaml
from hermes.contracts.repo_config import HermesRepoConfig


def test_rejects_duplicate_keys() -> None:
    with pytest.raises(ContractError, match="YAML inválido"):
        load_yaml("a: 1\na: 2\n", "x.yml")


def test_rejects_aliases() -> None:
    with pytest.raises(ContractError, match="aliases"):
        load_yaml("a: &x 1\nb: *x\n", "x.yml")


def test_rejects_huge_files() -> None:
    with pytest.raises(ContractError, match="KiB"):
        load_yaml("a: " + "x" * 300_000, "x.yml")


def test_validation_errors_point_to_field(tmp_path: Path) -> None:
    path = tmp_path / "hermes.yml"
    path.write_text("version: 2\nprodutoo: x\n", encoding="utf-8")
    with pytest.raises(ContractError) as exc:
        load_contract(path, HermesRepoConfig)
    assert "produtoo" in str(exc.value)
    assert str(path) in str(exc.value)


def test_dump_never_wraps_digests() -> None:
    from hermes.adapters.yaml_loader import dump_yaml  # noqa: PLC0415

    digest = "sha256:" + "e" * 64
    assert f"digest: {digest}\n" in dump_yaml({"images": [{"name": "x", "digest": digest}]})
