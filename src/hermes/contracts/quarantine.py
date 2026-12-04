"""Contrato ``.hermes/quarentena/<nome>.yml``: liberação de um digest rejeitado (ADR 0028).

Só vale depois de mergeada na branch base, num PR próprio e aprovado. Cada arquivo libera uma
rejeição: uma nova rejeição do mesmo digest pede outra liberação.
"""

from typing import Annotated

from pydantic import ConfigDict, Field, StringConstraints

from hermes.contracts.common import Slug, StrictModel

__all__ = ["QuarantineRelease"]

Digest = Annotated[str, StringConstraints(pattern=r"^sha256:[0-9a-f]{64}$")]
Commit = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{40}$")]


class QuarantineRelease(StrictModel):
    """Libera um digest rejeitado num ambiente."""

    model_config = ConfigDict(title="quarentena v1")

    ambiente: Slug
    alvo: str = Field(min_length=1, max_length=200)
    digest: Digest
    rollback: Commit = Field(description="Commit da main em que o rollback entrou.")
    motivo: str = Field(min_length=20, max_length=500)
