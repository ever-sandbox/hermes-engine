"""Contrato ``hermes.yml`` v2: o ciclo de entrega e a segurança de um repositório.

O arquivo descreve o ciclo; ninguém o edita para disparar uma ação. Promoção, rollback e
hotfix acontecem por PR. Em PRs, o Hermes lê este arquivo da branch base, nunca do head.
"""

from enum import StrEnum
from typing import Annotated, Literal, Self

from pydantic import ConfigDict, Field, StringConstraints, model_validator

from hermes.contracts.common import Approver, EngineRef, RelativePath, Slug, StrictModel
from hermes.contracts.database_config import RepoDatabaseConfig
from hermes.contracts.org_config import (
    DeployConfirmation,
    DevMode,
    TeamsNotifications,
    TrunkConfig,
)
from hermes.domain.levels import GateMode, SecurityLevel

__all__ = [
    "Channel",
    "Cycle",
    "Delivery",
    "Engine",
    "Environment",
    "HermesRepoConfig",
    "HotfixPolicy",
    "RepoNotifications",
    "RepoTeamsNotifications",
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
    implantacao: DeployConfirmation | None = Field(
        default=None,
        description="Confirmação da implantação neste ambiente (ADR 0031). Vazio herda o ciclo.",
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
    implantacao: DeployConfirmation | None = Field(
        default=None,
        description=(
            "Confirmação da implantação pelo GitHub Deployments (ADR 0031) em todos os "
            "ambientes; cada ambiente sobrescreve. Vazio herda a org."
        ),
    )
    linhas_de_manutencao: bool | None = Field(
        default=None,
        description=(
            "Linhas release/<alvo>/X.Y só com correções (ADR 0026). Vazio herda "
            "governanca.linhas_de_manutencao da org; true/false sobrescreve. Exige hotfix ligado."
        ),
    )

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


TargetKey = Annotated[
    str,
    StringConstraints(pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]*$"),
    Field(description="ID de um target ou contexto (prefixo do ID antes de '-')."),
]


class RepoTeamsNotifications(TeamsNotifications):
    """Teams do repositório: sobrescreve a org campo a campo e, por target/contexto, o repo."""

    targets: dict[TargetKey, TeamsNotifications] = Field(
        default_factory=dict,
        description=(
            "Por ID de target ou contexto do monorepo (ex.: 'loja' vale para 'loja-api' e "
            "'loja-worker'; o ID exato vence). Mesma forma: ligado, canal, eventos."
        ),
    )


class RepoNotifications(StrictModel):
    """Notificações deste repositório (ADR 0025)."""

    teams: RepoTeamsNotifications = RepoTeamsNotifications()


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
    fila_de_merge: bool | None = Field(
        default=None,
        description=(
            "Fila de merge deste repo no ruleset hermes-main (ADR 0040): sobrescreve o "
            "governanca.fila_de_merge da org, se a org deixar (fila_de_merge_no_repo). Vale na "
            "próxima governança (todo dia ou o workflow hermes-governanca à mão)."
        ),
    )
    trunk: TrunkConfig | None = Field(
        default=None,
        description=(
            "Garantias trunk-based deste repo (ADR 0035): sobrescreve a org campo a campo. "
            "Afrouxar num PR pede um aprovador da org (GOV010)."
        ),
    )
    notificacoes: RepoNotifications | None = Field(
        default=None,
        description=(
            "Avisos no Teams deste repo (ADR 0024/0025): sobrescreve a org campo a campo e "
            "pode mandar cada target/contexto para outro canal."
        ),
    )
    banco: RepoDatabaseConfig | None = Field(
        default=None,
        description=(
            "Migrações de banco deste repo (ADR 0037): sobrescreve a org campo a campo, e "
            "'alvos' por target. Afrouxar 'regras' num PR pede um aprovador da org (GOV010)."
        ),
    )
