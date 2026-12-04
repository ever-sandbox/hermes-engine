"""O estado coletado segue o schema estrito do repositório de políticas (todas as chaves)."""

import json
from pathlib import Path
from typing import Any

import pytest
from jsonschema import Draft202012Validator

from hermes.adapters.github_org_state import collect_org_state
from tests.unit.test_politicas_coleta import (
    NOW,
    PACKAGE_TYPES,
    FakeGitHub,
    _org_state,
    _repo_state,
    forbidden,
)

# Cópia de schemas/estado.schema.json do hermes-politicas (contrato v2).
SCHEMA = Path(__file__).parent.parent / "fixtures" / "politicas" / "estado.schema.json"


def _validator() -> Draft202012Validator:
    schema = json.loads(SCHEMA.read_text(encoding="utf-8"))
    return Draft202012Validator(schema, format_checker=Draft202012Validator.FORMAT_CHECKER)


def _without_access() -> dict[str, Any]:
    state = {**_org_state(), **_repo_state()}
    for path in (
        "/orgs/acme/members?role=admin",
        "/orgs/acme/teams",
        "/orgs/acme/actions/permissions",
        "/repos/acme/vendas-loja-api",
        "/repos/acme/vendas-loja-api/branches",
        "/repos/acme/vendas-loja-api/readme",
        "/repos/acme/vendas-loja-api/contents/.github/workflows",
    ):
        state[path] = forbidden(path)
    for kind in PACKAGE_TYPES:
        state[f"/orgs/acme/packages?package_type={kind}"] = forbidden(kind)
    return state


@pytest.mark.parametrize("state", [{**_org_state(), **_repo_state()}, _without_access()])
def test_collected_state_matches_policy_schema(state: dict[str, Any]) -> None:
    collected = collect_org_state(FakeGitHub(state), "acme", NOW)
    errors = [f"{list(e.absolute_path)}: {e.message}" for e in _validator().iter_errors(collected)]
    assert errors == []
