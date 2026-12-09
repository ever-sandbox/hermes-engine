"""O que um PR afrouxa no ``ciclo`` e no modo dev do ``hermes.yml`` (GOV010, ADR 0030).

Puro: compara a visão da base com a do head. Endurecer nunca aparece aqui.
"""

from collections.abc import Collection, Iterator, Mapping
from dataclasses import dataclass, field
from datetime import date

from hermes.domain.database import DatabasePolicy, database_loosened
from hermes.domain.findings import Finding, FindingClass, Severity
from hermes.domain.trunk import TrunkPolicy, trunk_loosened

__all__ = ["CycleView", "EnvView", "HotfixView", "loosened", "loosening_finding"]

People = frozenset[str]
"""Lista efetiva (com o padrão da org). Vazia = qualquer revisor."""


@dataclass(frozen=True)
class EnvView:
    """Um ambiente: só o que protege a produção."""

    production: bool = False
    smoke: bool = False
    approvers: People = frozenset()
    acceptors: People = frozenset()
    promotes_from: str | None = None
    deploy: bool = False
    """Espera a confirmação da implantação (ADR 0031)."""


@dataclass(frozen=True)
class HotfixView:
    """Política de hotfix ligada (bloco e canal)."""

    declarants: People
    approvers: People
    posmortem_hours: int
    incident: bool


@dataclass(frozen=True)
class CycleView:
    """O ciclo de um ``hermes.yml``."""

    envs: Mapping[str, EnvView] = field(default_factory=dict)
    hotfix: HotfixView | None = None
    paused: frozenset[str] = frozenset()
    lines: bool = False
    smoke_checks: Mapping[str, bool] = field(default_factory=dict)
    """Target -> o check confere o conteúdo da resposta (``contem``)?"""
    dev_until: date | None = None
    trunk: TrunkPolicy = field(default_factory=TrunkPolicy)
    """Garantias trunk-based efetivas (org + repo, ADR 0035)."""
    database: DatabasePolicy = field(default_factory=DatabasePolicy)
    """Migrações de banco efetivas (org + repo, ADR 0037)."""


def _wider(before: People, after: People) -> bool:
    """Alguém novo passa a valer? (vazio = qualquer revisor)"""
    if not before:
        return False
    return not after or not after <= before


def _chain(envs: Mapping[str, EnvView], name: str) -> frozenset[str]:
    """Ambientes por onde o digest passa antes de ``name``."""
    found: set[str] = set()
    current = envs[name].promotes_from
    while current is not None and current in envs and current not in found:
        found.add(current)
        current = envs[current].promotes_from
    return frozenset(found)


def _environments(base: CycleView, head: CycleView) -> Iterator[str]:
    for name, before in base.envs.items():
        after = head.envs.get(name)
        if after is None:
            yield f"remove o ambiente {name}"
            continue
        if before.smoke and not after.smoke:
            yield f"desliga o smoke de {name}"
        if before.deploy and not after.deploy:
            yield f"desliga a confirmação da implantação de {name}"
        if not before.production:
            continue
        if not after.production:
            yield f"{name} deixa de ser produção"
        elif _wider(before.approvers, after.approvers):
            yield f"amplia os aprovadores de {name}"
        if after.production and _wider(before.acceptors, after.acceptors):
            yield f"amplia quem aceita a candidata de {name}"
        if not _chain(base.envs, name) <= _chain(head.envs, name):
            yield f"tira um ambiente do caminho até {name}"


def _hotfix(before: HotfixView | None, after: HotfixView | None) -> Iterator[str]:
    if after is None:
        return
    if before is None:
        yield "liga o hotfix"
        return
    if _wider(before.declarants, after.declarants):
        yield "amplia os declarantes de hotfix"
    if _wider(before.approvers, after.approvers):
        yield "amplia os aprovadores de hotfix"
    if after.posmortem_hours > before.posmortem_hours:
        yield "aumenta o prazo do pós-mortem"
    if before.incident and not after.incident:
        yield "deixa de exigir incidente no hotfix"


def _smoke_checks(base: CycleView, head: CycleView, targets: Collection[str]) -> Iterator[str]:
    """Check tirado de um target que ainda existe, ou que deixa de conferir a resposta."""
    if not any(e.smoke for e in base.envs.values()):
        return
    for target, content in base.smoke_checks.items():
        if target in targets and target not in head.smoke_checks:
            yield f"remove o smoke de {target}"
        elif content and not head.smoke_checks.get(target, True):
            yield f"o smoke de {target} deixa de conferir a resposta"


def _dev_mode(before: date | None, after: date | None) -> Iterator[str]:
    if after is None:
        return
    if before is None:
        yield f"liga o modo dev até {after}"
    elif after > before:
        yield f"renova o modo dev de {before} para {after}"


def loosened(base: CycleView, head: CycleView, targets: Collection[str]) -> list[str]:
    """O que o head afrouxa, em frases curtas. ``targets``: os que existem no head."""
    found = [*_environments(base, head), *_hotfix(base.hotfix, head.hotfix)]
    thawed = sorted((base.paused - head.paused) & set(head.envs))
    found += [f"descongela {name}" for name in thawed]
    if head.lines and not base.lines:
        found.append("liga as linhas de manutenção")
    found += _smoke_checks(base, head, targets)
    return [
        *found,
        *_dev_mode(base.dev_until, head.dev_until),
        *trunk_loosened(base.trunk, head.trunk),
        *database_loosened(base.database, head.database),
    ]


def loosening_finding(
    changes: Collection[str], who: str, number: int, note: str, hint: str
) -> Finding:
    """GOV010: afrouxar espera a aprovação de um aprovador da org no próprio PR."""
    return Finding(
        "GOV010",
        Severity.BLOCK,
        FindingClass.POLICY,
        f"o PR afrouxa o ciclo de entrega: {'; '.join(changes)}. Aguarda a aprovação de um "
        f"aprovador da org ({who}), exceto quem abriu o PR.{note}",
        f"Peça a revisão de um aprovador da org{hint} ou desfaça a mudança. O modo dev do próprio "
        "repositório não vale aqui.",
        location=f"PR #{number}",
        waivable=False,
    )
