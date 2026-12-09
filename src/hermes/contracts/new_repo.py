"""Contrato do pedido de repositório novo (``hermes novo --spec``): ``hermes-novo.schema.json``.

O portal monta este JSON no wizard "Criar monorepo" / "Criar single repo" e o envia ao workflow
do ``.github``; o engine valida, mostra o plano e, depois do aceite de um admin, cria o repositório
(ADR 0038). Os nomes dos campos são o acordo com o portal: mudar um é mudança de contrato.
"""

from typing import Annotated, Literal, Self

from pydantic import ConfigDict, Field, StringConstraints, model_validator

from hermes.contracts.common import StrictModel
from hermes.domain.new_repo import KEBAB_PATTERN, PlannedTarget, duplicate_ids, target_path
from hermes.domain.targets import Stack

__all__ = ["NewRepoSecurity", "NewRepoSpec", "NewRepoTarget", "NewRepoTeams"]

MAX_TARGETS = 20

Kebab = Annotated[
    str,
    StringConstraints(pattern=KEBAB_PATTERN, min_length=2, max_length=40),
    Field(description="Nome em kebab-case (minúsculas, dígitos e hífens; começa com letra)."),
]

RepoName = Annotated[
    str,
    StringConstraints(pattern=KEBAB_PATTERN, min_length=3, max_length=63),
    Field(
        description=(
            "Nome do repositório em kebab-case, 3 a 63 caracteres. No monorepo, o padrão "
            "recomendado é <bu>-<vertical>-<produto>."
        )
    ),
]

TeamSlug = Annotated[
    str,
    StringConstraints(pattern=r"^[a-z0-9][a-z0-9_-]*$", max_length=100),
    Field(description="Slug de um time do GitHub na org (sem o prefixo da org)."),
]

GitHubLogin = Annotated[
    str,
    StringConstraints(pattern=r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})$"),
    Field(description="Login de uma pessoa no GitHub."),
]


class NewRepoTeams(StrictModel):
    """Times do produto. Vazio usa o padrão do monorepo a partir do produto."""

    squad: TeamSlug | None = Field(default=None, description="Padrão: squad-<produto>.")
    lead: TeamSlug | None = Field(default=None, description="Padrão: squad-<produto>-lead.")
    release_manager: TeamSlug | None = Field(
        default=None, description="Padrão: squad-<produto>-release-manager."
    )


class NewRepoTarget(StrictModel):
    """Um target do repositório novo."""

    categoria: Literal["backend", "frontend", "services"] = Field(
        default="backend", description="Pasta em apps/. Ignorada no single repo."
    )
    nome: Kebab = Field(
        default="app", description="Nome do target (ou do subtarget). Ignorado no single repo."
    )
    bc: Kebab | None = Field(
        default=None,
        description=(
            "Bounded context: agrupa subtargets em apps/<categoria>/<bc>/<nome>/ (ID <bc>-<nome>). "
            "Ignorado no single repo."
        ),
    )
    stack: Stack
    banco: bool = Field(
        default=False,
        description="Migrações Liquibase (ADR 0037) em infra/database/liquibase/<ID>/.",
    )
    porta: int = Field(default=8080, ge=1024, le=65535, description="Porta HTTP do contêiner.")

    @model_validator(mode="after")
    def _frontend_sem_banco(self) -> Self:
        if self.stack is Stack.ANGULAR and self.banco:
            msg = f"target {self.nome!r}: angular não tem banco; ponha o banco num backend."
            raise ValueError(msg)
        return self


class NewRepoSecurity(StrictModel):
    """Nível e modo de segurança iniciais. Os padrões são os seguros para começar."""

    nivel: Literal["bronze", "silver", "gold"] = Field(
        default="bronze",
        description=(
            "Nível de segurança do hermes.yml (nomes do engine: bronze, silver, gold; wood não "
            "é oferecido para repositório novo)."
        ),
    )
    modo: Literal["warn", "block"] = Field(
        default="warn",
        description="warn avisa nos gates de segurança; block reprova. Segredos sempre bloqueiam.",
    )


class NewRepoSpec(StrictModel):
    """Pedido de repositório novo, como o portal o envia."""

    model_config = ConfigDict(title="Pedido de repositório novo (hermes novo)")

    version: Literal[1]
    tipo: Literal["monorepo", "single"]
    nome: RepoName
    produto: Kebab
    descricao: str = Field(default="", max_length=200, description="Uma linha sobre o produto.")
    visibilidade: Literal["private", "internal"] = "private"
    times: NewRepoTeams = NewRepoTeams()
    alvos: tuple[NewRepoTarget, ...] = Field(min_length=1, max_length=MAX_TARGETS)
    seguranca: NewRepoSecurity = NewRepoSecurity()
    fila_de_merge: bool | None = Field(
        default=None,
        description=(
            "Fila de merge do repositório (vai para o hermes.yml; ADR 0040). Ausente: a da org. "
            "Dá para começar sem e ligar depois, no hermes.yml."
        ),
    )
    pedido_por: GitHubLogin = Field(description="Quem pediu (login do GitHub).")

    @model_validator(mode="after")
    def _alvos_por_tipo(self) -> Self:
        if self.tipo == "single" and len(self.alvos) != 1:
            msg = f"single repo tem exatamente 1 target (recebi {len(self.alvos)})."
            raise ValueError(msg)
        if self.tipo == "single":
            return self
        repeated = duplicate_ids(target_path(a.categoria, a.nome, a.bc) for a in self.alvos)
        if repeated:
            msg = f"IDs de target repetidos: {', '.join(repeated)} (IDs são únicos no monorepo)."
            raise ValueError(msg)
        direct = {(a.categoria, a.nome) for a in self.alvos if a.bc is None}
        clash = sorted({a.bc for a in self.alvos if a.bc and (a.categoria, a.bc) in direct})
        if clash:
            msg = f"{', '.join(clash)}: é target e bounded context na mesma categoria; renomeie."
            raise ValueError(msg)
        return self

    def team(self, role: Literal["squad", "lead", "release_manager"]) -> str:
        """Slug do time, com o padrão do monorepo quando o pedido não diz."""
        defaults = {
            "squad": f"squad-{self.produto}",
            "lead": f"squad-{self.produto}-lead",
            "release_manager": f"squad-{self.produto}-release-manager",
        }
        return getattr(self.times, role) or defaults[role]

    def planned_targets(self) -> tuple[PlannedTarget, ...]:
        """Targets com caminho e ID (no single, o único fica na raiz: ID ``root``)."""
        if self.tipo == "single":
            alvo = self.alvos[0]
            return (PlannedTarget("", alvo.stack, alvo.banco, alvo.porta),)
        return tuple(
            PlannedTarget(
                target_path(a.categoria, a.nome, a.bc),
                a.stack,
                a.banco,
                a.porta,
                a.categoria,
                a.bc,
                a.nome,
            )
            for a in self.alvos
        )
