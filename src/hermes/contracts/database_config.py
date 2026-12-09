"""Bloco ``banco`` (ADR 0037): migrações Liquibase rodadas pelo Argo CD.

Padrão org → repo → target: o ``hermes-org.yml`` dá o padrão, o ``hermes.yml`` sobrescreve
campo a campo e ``banco.alvos.<target>`` sobrescreve o repositório para um target.
"""

from typing import Annotated, Literal

from pydantic import Field, StringConstraints

from hermes.contracts.common import RelativePath, Slug, StrictModel
from hermes.domain.database import DatabasePrefs, DbMode, TargetDbPrefs
from hermes.domain.trunk import TrunkMode

__all__ = ["DatabaseConfig", "DatabaseTarget", "RepoDatabaseConfig"]

_MAX_TIMEOUT = 240

LiquibaseContext = Annotated[
    str,
    StringConstraints(pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]*$", max_length=63),
    Field(description="Valor de --contexts do Liquibase."),
]

SecretName = Annotated[
    str,
    StringConstraints(pattern=r"^[a-z0-9]([-a-z0-9.]*[a-z0-9])?$", max_length=253),
    Field(description="Nome de um Secret do Kubernetes no namespace do target."),
]

ImageReference = Annotated[
    str,
    StringConstraints(
        pattern=(
            r"^[a-z0-9]([a-z0-9._-]*[a-z0-9])?(:[0-9]+)?(/[a-z0-9]([a-z0-9._-]*[a-z0-9])?)+"
            r"(:[A-Za-z0-9_][A-Za-z0-9._-]{0,127})?(@sha256:[a-f0-9]{64})?$"
        ),
        max_length=512,
    ),
    Field(description="Referência de imagem OCI (registry/caminho[:tag][@sha256:...])."),
]

DatabaseTargetKey = Annotated[
    str,
    StringConstraints(pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]*$"),
    Field(description="ID do target."),
]


def _contexts(found: dict[str, str] | None) -> tuple[tuple[str, str], ...] | None:
    return None if found is None else tuple(found.items())


class _Shared(StrictModel):
    """Campos que valem em todos os níveis."""

    modo: DbMode | None = Field(
        default=None,
        description=(
            "aplicar: o Job do Argo CD roda o liquibase update antes da aplicação; plano: só "
            "mostra no log o SQL que rodaria (updateSQL), sem tocar no banco; desligado: sem Job. "
            "Padrão: plano."
        ),
    )
    timeout_min: int | None = Field(
        default=None,
        ge=1,
        le=_MAX_TIMEOUT,
        description="Limite do Job (activeDeadlineSeconds), em minutos. Padrão: 15.",
    )
    contextos: dict[Slug, LiquibaseContext] | None = Field(
        default=None,
        description=(
            "Ambiente -> --contexts do Liquibase (ex.: {homolog: hml}). Ambiente fora do mapa "
            "usa o próprio nome. O nível mais específico troca só os ambientes que cita."
        ),
    )


class DatabaseConfig(_Shared):
    """``banco`` da org (e base do ``banco`` do repositório). Vazio herda."""

    ferramenta: Literal["liquibase"] | None = Field(
        default=None, description="Ferramenta de migração. Só liquibase, por enquanto."
    )
    regras: TrunkMode | None = Field(
        default=None,
        description=(
            "DB001 a DB005 no PR (changeSet alterado, sem rollback, destrutivo, fora da pasta, "
            "ilegível): warn avisa, block reprova, desligado não avalia. Padrão: warn."
        ),
    )
    imagem_base: ImageReference | None = Field(
        default=None,
        description=(
            "FROM da imagem de migração de cada target "
            "(<registry>/<repositório>/<target>-banco): a hermes-liquibase publicada pelo Hermes "
            "(ex.: ghcr.io/acme/hermes-liquibase:0.42.0) "
            "ou um espelho interno que o cluster alcança. Sem ela, target com migrações fica sem "
            "imagem de migração (DB006)."
        ),
    )

    def prefs(self) -> DatabasePrefs:
        """Preferência no formato do domínio."""
        return DatabasePrefs(
            self.modo, self.timeout_min, _contexts(self.contextos), self.regras, self.imagem_base
        )


class DatabaseTarget(_Shared):
    """``banco.alvos.<target>``: o que muda para um target."""

    changelog: RelativePath | None = Field(
        default=None,
        description=(
            "Changelog mestre. Padrão: infra/database/liquibase/<target>/changelog-master.xml."
        ),
    )
    segredo: SecretName | None = Field(
        default=None,
        description=(
            "Secret do cluster com a credencial do usuário de migração (nunca no git nem no "
            "Actions). Padrão: <target>-banco."
        ),
    )

    def prefs(self) -> TargetDbPrefs:
        """Preferência no formato do domínio."""
        return TargetDbPrefs(
            self.changelog,
            self.segredo,
            self.modo,
            self.timeout_min,
            _contexts(self.contextos),
        )


class RepoDatabaseConfig(DatabaseConfig):
    """``banco`` do ``hermes.yml``: sobrescreve a org e, por target, o repositório."""

    alvos: dict[DatabaseTargetKey, DatabaseTarget] = Field(
        default_factory=dict,
        description=(
            "Por ID de target. Target com a pasta infra/database/liquibase/<target>/ entra "
            "sozinho; aqui só os ajustes."
        ),
    )

    def target_prefs(self) -> dict[str, TargetDbPrefs]:
        """Ajustes por target no formato do domínio."""
        return {name: target.prefs() for name, target in self.alvos.items()}
