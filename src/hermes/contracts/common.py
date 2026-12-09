"""Tipos e configuração compartilhados pelos contratos."""

from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from hermes.domain.engine_ref import ENGINE_REF_PATTERN

__all__ = [
    "Approver",
    "EngineRef",
    "RelativePath",
    "RepoSlug",
    "Slug",
    "StrictModel",
    "TargetPath",
]


class StrictModel(BaseModel):
    """Base de todo contrato: chave desconhecida é erro e o valor é imutável."""

    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)


Slug = Annotated[
    str,
    StringConstraints(pattern=r"^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$"),
    Field(description="Identificador em minúsculas com hífens (ex.: pagamentos-api)."),
]

Approver = Annotated[
    str,
    StringConstraints(pattern=r"^[A-Za-z0-9][A-Za-z0-9-]*(\*[A-Za-z0-9][A-Za-z0-9._-]*)?$"),
    Field(description="Usuário do GitHub ou time no formato <org>*<time>."),
]

EngineRef = Annotated[
    str,
    StringConstraints(pattern=ENGINE_REF_PATTERN),
    Field(description="Versão fixa do engine (hermes/vX.Y.Z). Refs móveis não são aceitas."),
]

RepoSlug = Annotated[
    str,
    StringConstraints(pattern=r"^[A-Za-z0-9][A-Za-z0-9-]*/[A-Za-z0-9._-]+$"),
    Field(description="Repositório no formato <owner>/<nome>."),
]

RelativePath = Annotated[
    str,
    # Nenhum segmento começa com '.', o que exclui '..' e caminhos absolutos sem look-around.
    StringConstraints(pattern=r"^[A-Za-z0-9_-][A-Za-z0-9._-]*(/[A-Za-z0-9_-][A-Za-z0-9._-]*)*$"),
    Field(description="Caminho relativo à raiz do repositório, sem '..' e sem '/' inicial."),
]

TargetPath = Annotated[
    str,
    StringConstraints(
        pattern=r"^(\.|[A-Za-z0-9_-][A-Za-z0-9._-]*(/[A-Za-z0-9_-][A-Za-z0-9._-]*)*)$"
    ),
    Field(description="Diretório do target; '.' quando o target é a raiz do repositório."),
]
