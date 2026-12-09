"""Catálogo dos contratos publicados e geração canônica dos JSON Schemas.

Os modelos pydantic são a única fonte de verdade. Os arquivos em ``schemas/`` são gerados
daqui, e um teste de contrato falha se estiverem desatualizados.
"""

import json
from collections.abc import Mapping
from types import MappingProxyType

from pydantic import BaseModel

from hermes.contracts.new_repo import NewRepoSpec
from hermes.contracts.org_config import HermesOrgConfig
from hermes.contracts.quarantine import QuarantineRelease
from hermes.contracts.repo_config import HermesRepoConfig
from hermes.contracts.report import HermesReport
from hermes.contracts.waivers import WaiversFile

__all__ = ["CONTRACTS", "render_schema"]

SCHEMA_BASE_URI = "https://hermes.schemas/"

CONTRACTS: Mapping[str, type[BaseModel]] = MappingProxyType(
    {
        "hermes.schema.json": HermesRepoConfig,
        "hermes-org.schema.json": HermesOrgConfig,
        "hermes-waivers.schema.json": WaiversFile,
        "hermes-quarentena.schema.json": QuarantineRelease,
        "hermes-report.schema.json": HermesReport,
        "hermes-novo.schema.json": NewRepoSpec,
    }
)
"""Nome do arquivo publicado → modelo que o gera."""


def render_schema(filename: str) -> str:
    """JSON Schema canônico (chaves ordenadas, indentação fixa, newline final)."""
    model = CONTRACTS[filename]
    schema = model.model_json_schema(by_alias=True, mode="validation")
    schema = {"$schema": "https://json-schema.org/draft/2020-12/schema", **schema}
    schema["$id"] = SCHEMA_BASE_URI + filename
    return json.dumps(schema, indent=2, sort_keys=True, ensure_ascii=False) + "\n"
