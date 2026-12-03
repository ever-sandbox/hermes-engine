"""Ambiente congelado (``ciclo.entrega.pausar``) barra o PR que muda o ambiente (ENV001).

O Hermes já não abre promoção nem candidata para ambiente congelado. Esta regra fecha o caso do
PR aberto antes do congelamento: no CI do PR, quem decide é o ``pausar`` da branch base
(ADR 0003), e qualquer mudança de overlay, candidata ou aceite do ambiente congelado reprova.

Exceção: o PR de rollback do próprio Hermes (título ``hermes: rollback`` e branch
``hermes/rollback-``), se ele só devolve overlays a digests que o ambiente **já usou** (conferido
no histórico da base). Título e branch são escolha de quem abre o PR: sozinhos não bastam. Em
produção, o rollback continua exigindo a aprovação (PRD001).
"""

from collections.abc import Collection, Iterable
from dataclasses import dataclass

from hermes.domain.findings import Finding, FindingClass, Severity
from hermes.domain.rollback import ROLLBACK_PREFIX

__all__ = ["FREEZE_RULE_ID", "ROLLBACK_BRANCH_PREFIX", "PrIdentity", "freeze_findings"]

FREEZE_RULE_ID = "ENV001"
ROLLBACK_BRANCH_PREFIX = "hermes/rollback-"


@dataclass(frozen=True)
class PrIdentity:
    """Número, título e branch do PR avaliado."""

    number: int
    title: str | None = None
    branch: str | None = None

    @property
    def is_hermes_rollback(self) -> bool:
        """PR que se apresenta como rollback do Hermes (título e branch). Não prova nada sozinho:
        a isenção ainda exige ``proven_rollback`` (``services/rollback_proof``)."""
        title, branch = (self.title or "").strip(), self.branch or ""
        return title.startswith(ROLLBACK_PREFIX) and branch.startswith(ROLLBACK_BRANCH_PREFIX)


def freeze_findings(
    touched: Iterable[tuple[str, str]], paused: Collection[str], rollback: bool = False
) -> list[Finding]:
    """ENV001 por ambiente congelado que o PR altera.

    ``touched`` são pares (caminho alterado, ambiente que ele muda); ``paused`` vem da base.
    ``rollback``: PR de rollback do Hermes, com os digests já usados no ambiente.
    """
    if rollback:
        return []
    frozen: dict[str, list[str]] = {}
    for path, env in touched:
        if env in paused:
            frozen.setdefault(env, []).append(path)
    return [
        Finding(
            FREEZE_RULE_ID,
            Severity.BLOCK,
            FindingClass.POLICY,
            f"{env} está congelado em ciclo.entrega.pausar; descongele num PR próprio antes.",
            f"Tire {env} de ciclo.entrega.pausar num PR só com essa mudança; depois do merge, "
            "atualize a branch deste PR para o CI reavaliar. Rollback pelo Hermes passa.",
            location=sorted(paths)[0],
            waivable=False,
        )
        for env, paths in sorted(frozen.items())
    ]
