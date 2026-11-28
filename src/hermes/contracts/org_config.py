"""Contrato ``hermes-org.yml``: a configuração da org, num único lugar (repo ``.github``).

Tudo que é específico de uma org (registry, runner, engine, aprovadores, pisos de segurança)
mora aqui. O código do Hermes nunca carrega nome de org fixo.
"""

from typing import Literal

from pydantic import ConfigDict, Field

from hermes.contracts.common import Approver, EngineRef, RepoSlug, Slug, StrictModel
from hermes.domain.levels import GateMode, SecurityLevel

__all__ = ["EngineSource", "Governance", "HermesOrgConfig", "SecurityFloor", "WaiverPolicy"]


class EngineSource(StrictModel):
    """De onde o engine é baixado e qual versão é o padrão da org."""

    repo: RepoSlug
    ref: EngineRef


class SecurityFloor(StrictModel):
    """Pisos de segurança: os repositórios podem subir, nunca descer."""

    nivel_minimo: SecurityLevel = SecurityLevel.WOOD
    modo_minimo: GateMode = GateMode.OBSERVE


class WaiverPolicy(StrictModel):
    """Limites para exceções (waivers)."""

    max_dias: int = Field(default=90, ge=1, le=365)
    nunca_dispensaveis: tuple[Slug, ...] = ("secrets", "critical-vuln")


class Governance(StrictModel):
    """Proteção aplicada por ``hermes setup org`` aos repositórios listados."""

    repositorios: tuple[str, ...] = Field(
        default=(), description="Repos governados (só o nome). Repos vazios são pulados."
    )
    aprovacoes_minimas: int = Field(default=1, ge=0, le=6)
    code_owners: bool = True
    fila_de_merge: bool = False


class HermesOrgConfig(StrictModel):
    """Raiz do ``hermes-org.yml``."""

    model_config = ConfigDict(title="hermes-org.yml v1")

    version: Literal[1]
    engine: EngineSource
    registry: str = Field(
        pattern=r"^[a-z0-9.-]+(:[0-9]+)?(/[a-z0-9._-]+)+$",
        description="Prefixo de imagens, ex.: ghcr.io/<org>.",
    )
    runner: str = Field(default="ubuntu-latest", min_length=1)
    aprovadores_padrao: tuple[Approver, ...] = Field(min_length=1)
    seguranca: SecurityFloor = SecurityFloor()
    waivers: WaiverPolicy = WaiverPolicy()
    governanca: Governance = Governance()
