"""Gravação e conferência dos JSON Schemas, e validação de arquivos de contrato."""

from pathlib import Path
from typing import TextIO

from pydantic import BaseModel

from hermes.adapters.yaml_loader import ContractError, load_contract
from hermes.contracts.new_repo import NewRepoSpec
from hermes.contracts.org_config import HermesOrgConfig
from hermes.contracts.repo_config import HermesRepoConfig
from hermes.contracts.schemas import CONTRACTS, render_schema
from hermes.contracts.waivers import WaiversFile
from hermes.domain.findings import ExitCode

__all__ = ["check_schemas", "export_schemas", "validate_file"]

_BY_NAME: dict[str, type[BaseModel]] = {
    "repo": HermesRepoConfig,
    "org": HermesOrgConfig,
    "waivers": WaiversFile,
    "novo": NewRepoSpec,
}


def export_schemas(directory: Path, out: TextIO) -> int:
    """Grava todos os schemas no diretório."""
    directory.mkdir(parents=True, exist_ok=True)
    for filename in CONTRACTS:
        (directory / filename).write_text(render_schema(filename), encoding="utf-8")
        out.write(f"gerado {directory / filename}\n")
    return ExitCode.PASS


def check_schemas(directory: Path, out: TextIO) -> int:
    """Confere se os schemas publicados batem com os modelos."""
    stale = [
        name
        for name in CONTRACTS
        if not (directory / name).is_file()
        or (directory / name).read_text(encoding="utf-8") != render_schema(name)
    ]
    for name in stale:
        out.write(f"CFG001 {directory / name} desatualizado. Rode: hermes-schemas export\n")
    return ExitCode.CONFIG_ERROR if stale else ExitCode.PASS


def validate_file(path: Path, contract: str, out: TextIO) -> int:
    """Valida um YAML (ou JSON, que é YAML válido) contra o contrato escolhido."""
    try:
        load_contract(path, _BY_NAME[contract])
    except ContractError as exc:
        out.write(f"{exc}\n")
        return ExitCode.CONFIG_ERROR
    out.write(f"{path}: ok ({contract})\n")
    return ExitCode.PASS
