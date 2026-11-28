"""Contrato ``.hermes/waivers.yml``: exceções com dono, justificativa e validade.

Um waiver só vale depois de mergeado na branch base, num PR próprio. Limite de dias e gates
nunca dispensáveis vêm do ``hermes-org.yml`` e são aplicados pelo domínio.
"""

from datetime import date
from typing import Literal, Self

from pydantic import ConfigDict, Field, model_validator

from hermes.contracts.common import Approver, RelativePath, Slug, StrictModel

__all__ = ["Waiver", "WaiversFile"]


class Waiver(StrictModel):
    """Uma exceção a uma regra, restrita a um alvo ou ao repositório inteiro."""

    regra: Slug
    alvo: RelativePath | None = Field(default=None, description="Vazio vale para o repo todo.")
    dono: Approver
    justificativa: str = Field(min_length=20, max_length=500)
    criado: date
    expira: date

    @model_validator(mode="after")
    def _expires_after_creation(self) -> Self:
        if self.expira <= self.criado:
            msg = f"waiver {self.regra!r}: 'expira' deve ser depois de 'criado'."
            raise ValueError(msg)
        return self


class WaiversFile(StrictModel):
    """Raiz do ``.hermes/waivers.yml``."""

    model_config = ConfigDict(title="waivers.yml v1")

    version: Literal[1]
    waivers: tuple[Waiver, ...] = ()
