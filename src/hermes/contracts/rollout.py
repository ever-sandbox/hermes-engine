"""Bloco ``hermes`` do ``hermes-org.yml``: a saída em anéis do próprio engine (ADR 0036)."""

from typing import Annotated, Any, Self

from pydantic import Field, model_validator

from hermes.contracts.common import StrictModel
from hermes.domain.rings import DEFAULT_RING, DEFAULT_WAITS, HOLD_LABEL, MAX_RING, RingSchedule

__all__ = ["HermesRollout"]

Ring = Annotated[int, Field(ge=0, le=MAX_RING)]
_RING_KEYS: dict[str, Any] = {"propertyNames": {"pattern": "^[0-9]$"}}
RepoName = Annotated[str, Field(pattern=r"^[A-Za-z0-9._-]+$", max_length=100)]


class HermesRollout(StrictModel):
    """Em que ordem os repositórios recebem uma versão nova do engine (``hermes bump``)."""

    aneis: dict[Ring, tuple[RepoName, ...]] = Field(
        default_factory=dict,
        description=(
            "Anel -> repositórios (só o nome). Anel 0 recebe no dia da tag. Quem não está em "
            "nenhum anel fica no anel_padrao."
        ),
        json_schema_extra=_RING_KEYS,
    )
    anel_padrao: Ring = Field(default=DEFAULT_RING, description="Anel de quem não foi listado.")
    espera_dias_uteis: dict[Ring, Annotated[int, Field(ge=0, le=60)]] = Field(
        default_factory=lambda: dict(DEFAULT_WAITS),
        description=(
            "Anel -> dias úteis (seg-sex, sem feriados) de espera depois do anel anterior. "
            "Anel sem entrada não espera. Padrão: {1: 3, 2: 5}."
        ),
        json_schema_extra=_RING_KEYS,
    )
    automerge: bool = Field(
        default=False,
        description="Liga o auto-merge nos PRs de bump: entram sozinhos com o Hermes CI verde.",
    )
    segurar: bool = Field(
        default=False,
        description=(
            f"true segura a saída (nenhum PR de bump). Uma issue aberta com a etiqueta "
            f"{HOLD_LABEL} no .github ou no engine faz o mesmo."
        ),
    )

    @model_validator(mode="after")
    def _one_ring_per_repo(self) -> Self:
        seen: dict[str, int] = {}
        for ring, repos in sorted(self.aneis.items()):
            for repo in repos:
                before = seen.setdefault(repo.lower(), ring)
                if before != ring:
                    msg = f"hermes.aneis: {repo!r} está nos anéis {before} e {ring}; deixe em um."
                    raise ValueError(msg)
        if 0 in self.espera_dias_uteis:
            msg = "hermes.espera_dias_uteis: o anel 0 não espera (recebe no dia da tag)."
            raise ValueError(msg)
        return self

    def schedule(self) -> RingSchedule:
        """Anéis no formato do domínio."""
        rings = {repo.lower(): ring for ring, repos in self.aneis.items() for repo in repos}
        return RingSchedule(rings, self.anel_padrao, dict(self.espera_dias_uteis))
