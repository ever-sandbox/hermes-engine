"""Contexto do ``hermes novo``: o que vem da org e do engine, e os times do pedido."""

from dataclasses import dataclass

from hermes.contracts.new_repo import NewRepoSpec
from hermes.domain.new_repo import Owners

__all__ = ["NewRepoContext", "owners_of"]


@dataclass(frozen=True)
class NewRepoContext:
    """O que vem da org (``hermes-org.yml``) e do engine que gera o repositório."""

    org: str
    engine_repo: str
    engine_version: str
    """Versão do engine sem o ``v`` (``0.43.0``): fixa o ``engine.ref`` e a ``hermes-liquibase``."""
    registry: str
    docs_url: str = ""
    liquibase_base: str = ""
    """``banco.imagem_base`` do ``hermes-org.yml`` (espelho da org); vazio = a do engine."""

    @property
    def engine_ref(self) -> str:
        """Ref fixa do engine no ``hermes.yml`` e nos callers."""
        return f"hermes/v{self.engine_version}"

    @property
    def liquibase_image(self) -> str:
        """``banco.imagem_base``: a da org, se o ``hermes-org.yml`` define; senão a
        ``hermes-liquibase`` publicada com esta versão do engine, no GHCR do dono do engine."""
        if self.liquibase_base:
            return self.liquibase_base
        owner = self.engine_repo.split("/", 1)[0].lower()
        return f"ghcr.io/{owner}/hermes-liquibase:{self.engine_version}"

    @property
    def docs(self) -> str:
        """Documentação do Hermes para o README."""
        return self.docs_url or f"https://github.com/{self.engine_repo}/tree/{self.engine_ref}/docs"


def owners_of(spec: NewRepoSpec, ctx: NewRepoContext) -> Owners:
    """Times do pedido, qualificados pela org."""
    return Owners(ctx.org, spec.team("squad"), spec.team("lead"), spec.team("release_manager"))
