"""Contratos publicados: schemas atualizados e exemplos válidos."""

import io
import json
from pathlib import Path

import pytest

from hermes.adapters.schema_files import check_schemas, validate_file
from hermes.contracts.schemas import CONTRACTS

ROOT = Path(__file__).resolve().parents[2]


def test_published_schemas_match_models() -> None:
    out = io.StringIO()
    assert check_schemas(ROOT / "schemas", out) == 0, out.getvalue()


@pytest.mark.parametrize("name", list(CONTRACTS))
def test_schemas_are_valid_json_with_id(name: str) -> None:
    schema = json.loads((ROOT / "schemas" / name).read_text(encoding="utf-8"))
    assert schema["$id"].endswith(name)


@pytest.mark.parametrize(
    ("example", "contract"),
    [
        ("hermes.yml", "repo"),
        ("hermes-org.yml", "org"),
        ("waivers.yml", "waivers"),
        ("novo/single.json", "novo"),
        ("novo/monorepo.json", "novo"),
    ],
)
def test_examples_follow_contract(example: str, contract: str) -> None:
    out = io.StringIO()
    assert validate_file(ROOT / "examples" / example, contract, out) == 0, out.getvalue()


def test_gate_names_are_published_in_report_schema() -> None:
    schema = (ROOT / "schemas" / "hermes-report.schema.json").read_text(encoding="utf-8")
    for gate in ("compliance", "secrets", "sast", "test", "sbom", "dast"):
        assert f'"{gate}"' in schema
