"""Contrato ``hermes.yml`` v2: o ciclo de entrega e a segurança de um repositório.

O arquivo descreve o ciclo; ninguém o edita para disparar uma ação. Promoção, rollback e
hotfix acontecem por PR. Em PRs, o Hermes lê este arquivo da branch base, nunca do head.
"""

from enum import StrEnum
from typing import Literal, Self

from pydantic import ConfigDict, Field, model_validator

from hermes.contracts.common import Approver, EngineRef, RelativePath, Slug, StrictModel
from hermes.contracts.org_config import DevMode, Notifications
from hermes.domain.levels import GateMode, SecurityLevel

__all__ = [
    "Channel",
    "Cycle",
    "Delivery",
    "Engine",
    "Environment",
    "HermesRepoConfig",
    "HotfixPolicy",
    "Security",
    "SmokeCheck",
    "TargetOverride",
    "Targets",
]


class Channel(StrEnum):
    """Eventos que o repositório aceita processar."""

    PULL_REQUEST = "pull_request"
    MERGE_MAIN = "merge_main"
    HOTFIX_PR = "hotfix_pr"
    ROLLBACK_PR = "rollback_pr"


class Environment(StrictModel):
    """Um ambiente da cadeia de promoção."""

    nome: Slug
    promove_de: Slug | None = Field(default=None, description="Ambiente anterior na cadeia.")
    automatico: bool = Field(default=False, description="Promove sem aprovação humana.")
    smoke: bool = Field(default=False, description="Roda smoke depois do deploy.")
    producao: bool = Field(default=False, description="Exige candidata (rc) e aprovação.")
    aprovadores: tuple[Approver, ...] = Field(
        default=(), description="Vazio herda os aprovadores padrão da org.", max_length=50
    )
    aceite: tuple[Approver, ...] = Field(
        default=(),
        description="Produção: quem aceita a candidata (UAT). Vazio usa 'aprovadores'.",
        max_length=50,
    )

    @model_validator(mode="after")
    def _production_rules(self) -> Self:
        if self.producao and self.automatico:
            msg = f"ambiente {self.nome!r}: produção nunca é automática; remova 'automatico'."
            raise ValueError(msg)
        if self.aceite and not self.producao:
            msg = f"ambiente {self.nome!r}: 'aceite' só vale em ambiente de produção."
            raise ValueError(msg)
        if self.producao and self.promove_de is None:
            msg = f"ambiente {self.nome!r}: produção precisa de 'promove_de' (build uma vez)."
            raise ValueError(msg)
        return self


class HotfixPolicy(StrictModel):
    """Quem pode declarar e aprovar hotfix, e o prazo do pós-mortem."""

    declarantes: tuple[Approver, ...] = Field(min_length=1)
    aprovadores: tuple[Approver, ...] = Field(min_length=1)
    posmortem_horas: int = Field(default=48, ge=1, le=240)
    exigir_incidente: bool = True


class Delivery(StrictModel):
    """Controles operacionais da entrega."""

    pausar: tuple[Slug, ...] = Field(default=(), description="Ambientes congelados.")


class Cycle(StrictModel):
    """O ciclo de entrega: canais e cadeia linear de ambientes."""

    canais: tuple[Channel, ...] = (Channel.PULL_REQUEST, Channel.MERGE_MAIN)
    ambientes: tuple[Environment, ...] = Field(min_length=1)
    hotfix: HotfixPolicy | None = None
    entrega: Delivery = Delivery()

    @model_validator(mode="after")
    def _linear_chain(self) -> Self:
        names = [env.nome for env in self.ambientes]
        if len(set(names)) != len(names):
            msg = "ambientes: nomes repetidos."
            raise ValueError(msg)
        previous: str | None = None
        for env in self.ambientes:
            if env.promove_de != previous:
                expected = previous or "(nenhum: é o primeiro ambiente)"
                msg = f"ambiente {env.nome!r}: promove_de deve ser {expected}."
                raise ValueError(msg)
            previous = env.nome
        return self

    @model_validator(mode="after")
    def _references(self) -> Self:
        unknown = set(self.entrega.pausar) - {env.nome for env in self.ambientes}
        if unknown:
            msg = f"entrega.pausar: ambientes inexistentes {sorted(unknown)}."
            raise ValueError(msg)
        if Channel.HOTFIX_PR in self.canais and self.hotfix is None:
            msg = "canal hotfix_pr exige o bloco 'hotfix' com declarantes e aprovadores."
            raise ValueError(msg)
        return self


class Security(StrictModel):
    """Nível de segurança e modo de adoção. Nunca pode ficar abaixo do mínimo da org."""

    nivel: SecurityLevel
    modo: GateMode = GateMode.BLOCK


class TargetOverride(StrictModel):
    """Ajuste explícito de um alvo descoberto automaticamente."""

    path: RelativePath
    testes: bool | None = None


class SmokeCheck(StrictModel):
    """Smoke de um target: health HTTP depois de cada promoção para ambiente com ``smoke``.

    Sem URL do ambiente, o Hermes sobe a imagem promovida (por digest) num contêiner e chama
    ``http://<target>:<porta><caminho>``. Com URL, chama o ambiente real.
    """

    porta: int = Field(ge=1, le=65535)
    caminho: str = Field(default="/health", pattern=r"^/[A-Za-z0-9._~/?&=%-]*$")
    contem: str | None = Field(default=None, description="Texto esperado na resposta.")
    urls: dict[Slug, str] = Field(default_factory=dict, description="URL base por ambiente.")


class Targets(StrictModel):
    """Alvos: descobertos por stack; aqui só entram ajustes e smoke."""

    overrides: tuple[TargetOverride, ...] = ()
    smoke: dict[Slug, SmokeCheck] = Field(
        default_factory=dict, description="Smoke por ID de target."
    )


class Engine(StrictModel):
    """Versão fixa do engine usada por este repositório."""

    ref: EngineRef


class HermesRepoConfig(StrictModel):
    """Raiz do ``hermes.yml`` v2."""

    model_config = ConfigDict(title="hermes.yml v2")

    version: Literal[2]
    produto: Slug
    ciclo: Cycle
    seguranca: Security
    alvos: Targets = Targets()
    engine: Engine
    modo_dev: DevMode | None = Field(
        default=None,
        description="Modo desenvolvimento deste repo (ADR 0022). Só vale se a org permitir.",
    )
    notificacoes: Notifications | None = Field(
        default=None,
        description="Avisos no Teams deste repo (ADR 0024): troca a lista da org ou desliga.",
    )
