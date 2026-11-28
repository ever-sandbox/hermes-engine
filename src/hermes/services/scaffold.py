"""Caso de uso ``hermes init``: prepara um repositório para o Hermes, sem sobrescrever nada."""

import re
from collections.abc import Mapping
from dataclasses import dataclass

from hermes.adapters.worktree import Worktree, read_template
from hermes.adapters.yaml_loader import parse_contract
from hermes.contracts.repo_config import HermesRepoConfig
from hermes.domain.levels import GateMode, SecurityLevel
from hermes.services.snapshot import CONFIG_FILE

__all__ = ["InitOptions", "InitResult", "render_files", "scaffold"]

CALLER_FILE = ".github/workflows/hermes.yml"
_FILES: Mapping[str, str] = {
    CONFIG_FILE: "hermes.yml.tmpl",
    ".hermes/waivers.yml": "waivers.yml.tmpl",
    CALLER_FILE: "caller.yml.tmpl",
    ".github/workflows/hermes-rollback.yml": "rollback-caller.yml.tmpl",
}


@dataclass(frozen=True)
class InitOptions:
    """Parâmetros do scaffolding. ``engine_repo`` vem do hermes-org.yml ou de flag."""

    produto: str
    engine_repo: str
    engine_ref: str
    nivel: SecurityLevel = SecurityLevel.BRONZE
    modo: GateMode = GateMode.OBSERVE


@dataclass(frozen=True)
class InitResult:
    """O que foi (ou seria, em dry-run) criado e o que já existia."""

    created: tuple[str, ...]
    kept: tuple[str, ...]


def _fill(template: str, values: Mapping[str, str]) -> str:
    for key, value in values.items():
        template = template.replace(f"@@{key}@@", value)
    leftover = re.search(r"@@[A-Z_]+@@", template)
    if leftover:
        msg = f"template com variável sem valor: {leftover.group()}"
        raise ValueError(msg)
    return template


def render_files(options: InitOptions) -> dict[str, str]:
    """Conteúdo de cada arquivo. O hermes.yml gerado é validado contra o contrato."""
    values = {
        "PRODUTO": options.produto,
        "ENGINE_REPO": options.engine_repo,
        "ENGINE_REF": options.engine_ref,
        "NIVEL": options.nivel.value,
        "MODO": options.modo.value,
    }
    rendered = {path: _fill(read_template(tmpl), values) for path, tmpl in _FILES.items()}
    parse_contract(rendered[CONFIG_FILE], CONFIG_FILE, HermesRepoConfig)
    return rendered


def scaffold(tree: Worktree, options: InitOptions, dry_run: bool) -> InitResult:
    """Cria só os arquivos que faltam (idempotente). Em dry-run, não escreve nada."""
    created: list[str] = []
    kept: list[str] = []
    for path, content in render_files(options).items():
        if tree.exists(path):
            kept.append(path)
        elif dry_run or tree.write_new(path, content):
            created.append(path)
    return InitResult(tuple(created), tuple(kept))
