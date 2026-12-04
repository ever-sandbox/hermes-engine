"""Leitura estrita de YAML 1.2 para os contratos.

Recusa o que torna um arquivo de config ambíguo ou perigoso: âncoras e aliases, chaves
duplicadas, tags customizadas e arquivos grandes demais. Erros dizem arquivo e linha.
"""

import io
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ValidationError
from ruamel.yaml import YAML
from ruamel.yaml.error import YAMLError
from ruamel.yaml.events import AliasEvent

__all__ = [
    "ContractError",
    "dump_yaml",
    "load_all_yaml",
    "load_contract",
    "load_yaml",
    "parse_contract",
]

MAX_BYTES = 256 * 1024


class ContractError(Exception):
    """Arquivo de contrato inválido; a mensagem já diz onde e como corrigir."""


def _reject_aliases(text: str, source: str) -> None:
    for event in YAML(typ="safe", pure=True).parse(text):
        if isinstance(event, AliasEvent) or getattr(event, "anchor", None):
            line = event.start_mark.line + 1 if event.start_mark else "?"
            msg = f"{source}:{line}: âncoras/aliases não são permitidos; repita o valor."
            raise ContractError(msg)


def load_yaml(text: str, source: str) -> Any:
    """Carrega um documento YAML estrito e retorna estruturas Python simples."""
    if len(text.encode()) > MAX_BYTES:
        msg = f"{source}: arquivo maior que {MAX_BYTES // 1024} KiB."
        raise ContractError(msg)
    yaml = YAML(typ="safe", pure=True)
    yaml.allow_duplicate_keys = False
    try:
        _reject_aliases(text, source)
        return yaml.load(text)
    except YAMLError as exc:
        msg = f"{source}: YAML inválido: {exc}"
        raise ContractError(msg) from exc


def load_all_yaml(text: str, source: str) -> list[Any]:
    """Documentos de um manifesto renderizado (sem limite de tamanho: é saída de ferramenta)."""
    yaml = YAML(typ="safe", pure=True)
    yaml.allow_duplicate_keys = False
    try:
        return list(yaml.load_all(text))
    except (YAMLError, ValueError) as exc:
        msg = f"{source}: YAML inválido: {exc}"
        raise ContractError(msg) from exc


def parse_contract[M: BaseModel](text: str, source: str, model: type[M]) -> M:
    """Valida um texto YAML contra o modelo, com erros que apontam arquivo e campo."""
    data = load_yaml(text, source)
    try:
        return model.model_validate(data)
    except ValidationError as exc:
        problems = "\n".join(
            f"  - {'.'.join(str(p) for p in err['loc']) or '(raiz)'}: {err['msg']}"
            for err in exc.errors()
        )
        msg = f"{source}: não segue o contrato {model.__name__}:\n{problems}"
        raise ContractError(msg) from exc


def load_contract[M: BaseModel](path: Path, model: type[M]) -> M:
    """Lê e valida um arquivo de contrato do disco."""
    return parse_contract(path.read_text(encoding="utf-8"), str(path), model)


def dump_yaml(data: Any) -> str:
    """YAML 1.2 em bloco, sem aliases, na ordem das chaves recebidas."""
    yaml = YAML(typ="safe", pure=True)
    yaml.default_flow_style = False
    yaml.width = 4096  # digests e URLs nunca quebram de linha
    yaml.representer.ignore_aliases = lambda _data: True
    stream = io.StringIO()
    yaml.dump(data, stream)
    return stream.getvalue()
