"""Simulação de um ``hermes-org.yml`` novo sobre os repositórios que usam o Hermes (ADR 0036, §5).

Puro: compara a política efetiva de cada repositório com a org de hoje e com a proposta, e diz
quem ficaria vermelho, quem muda de comportamento e quem fica igual. Afrouxar é a regra do GOV010
(``loosened``); apertar é a mesma regra lida ao contrário.
"""

from collections.abc import Collection, Iterator, Mapping, Sequence
from dataclasses import dataclass, field, replace
from enum import StrEnum
from typing import Any

from hermes.domain.database import database_loosened
from hermes.domain.levels import Enforcement, Gate, GateMode, SecurityLevel, resolve_security
from hermes.domain.loosening import CycleView, loosened
from hermes.domain.trunk import TrunkMode, TrunkPolicy, trunk_loosened

__all__ = [
    "RepoOutcome",
    "RepoPolicy",
    "Simulation",
    "TrunkEstimate",
    "Verdict",
    "flat_changes",
    "needs_trunk_estimate",
    "policy_changes",
    "repo_outcome",
    "sorted_outcomes",
]

_EMPTY = "(vazio)"


class Verdict(StrEnum):
    """O que acontece com o repositório no merge da config nova."""

    RED = "vermelho"
    CHANGES = "muda"
    SAME = "igual"


@dataclass(frozen=True)
class RepoPolicy:
    """O que vale num repositório com uma versão do ``hermes-org.yml``."""

    level: SecurityLevel = SecurityLevel.WOOD
    mode: GateMode = GateMode.OBSERVE
    gates: Mapping[Gate, Enforcement] = field(default_factory=dict)
    cycle: CycleView = field(default_factory=CycleView)
    ring: int = 0
    governed: bool = False
    break_glass: str | None = None
    """Time com bypass no ruleset da branch padrão (quebra-vidro); só em repositório governado."""
    problems: tuple[str, ...] = ()
    """Erros que reprovam toda execução (config inválida, política), já em texto."""


@dataclass(frozen=True)
class TrunkEstimate:
    """PRs que entraram na main na janela e quantos a política nova teria reprovado."""

    prs: int
    blocked: int
    rules: Mapping[str, int]
    days: int
    ages: bool = True
    """A idade das branches (TBD001) foi lida? Sem ela, só o tamanho do PR conta."""

    def text(self) -> str:
        """Frase curta para o PR."""
        rules = ", ".join(f"{r} {n}" for r, n in sorted(self.rules.items()) if n)
        found = f"{self.blocked} de {self.prs} PRs dos últimos {self.days} dias"
        found += f" teriam sido reprovados ({rules})" if self.blocked else " seriam reprovados"
        return found + ("" if self.ages else "; idade da branch não lida")


@dataclass(frozen=True)
class RepoOutcome:
    """Resultado de um repositório."""

    repo: str
    verdict: Verdict
    red: tuple[str, ...] = ()
    """Por que ficaria vermelho (certo ou estimado)."""
    risks: tuple[str, ...] = ()
    """Pode ficar vermelho, sem estimativa."""
    changes: tuple[str, ...] = ()
    loosens: tuple[str, ...] = ()
    tightens: tuple[str, ...] = ()
    already_red: tuple[str, ...] = ()
    notes: tuple[str, ...] = ()


@dataclass(frozen=True)
class Simulation:
    """A simulação inteira."""

    org: str
    outcomes: tuple[RepoOutcome, ...]
    org_changes: tuple[str, ...] = ()
    invalid: str | None = None
    """Erro do ``hermes-org.yml`` novo (todo repositório fica vermelho)."""
    skipped: tuple[str, ...] = ()
    """Chamam o engine mas não têm ``hermes.yml`` (ex.: o ``.github``): fora da conta."""

    def count(self, verdict: Verdict) -> int:
        """Quantos repositórios têm o resultado."""
        return sum(1 for o in self.outcomes if o.verdict is verdict)


def _people(found: frozenset[str]) -> str:
    return ", ".join(sorted(found)) or "qualquer revisor"


def _text(value: Any) -> str:
    if value is None or value in ((), [], {}, ""):
        return _EMPTY
    if isinstance(value, list | tuple):
        return ", ".join(_text(v) for v in value)
    if isinstance(value, bool):
        return "sim" if value else "não"
    return str(value)


def _line(label: str, before: Any, after: Any) -> Iterator[str]:
    if before != after:
        yield f"{label}: {_text(before)} → {_text(after)}"


def _security(before: RepoPolicy, after: RepoPolicy) -> Iterator[str]:
    yield from _line("seguranca", f"{before.level}/{before.mode}", f"{after.level}/{after.mode}")
    for gate in Gate:
        old, new = before.gates.get(gate), after.gates.get(gate)
        if old is not None and new is not None:
            yield from _line(f"gate {gate}", old.value, new.value)


def _trunk(before: TrunkPolicy, after: TrunkPolicy) -> Iterator[str]:
    yield from _line("trunk.modo", before.mode.value, after.mode.value)
    yield from _line("trunk.main_vermelha", before.red_main.value, after.red_main.value)
    yield from _line("trunk.branch_idade_max_dias", before.max_days, after.max_days)
    yield from _line("trunk.pr_linhas_max", before.max_lines, after.max_lines)
    yield from _line("trunk.ignorar", before.ignore, after.ignore)


def _database(before: CycleView, after: CycleView) -> Iterator[str]:
    old, new = before.database, after.database
    yield from _line("banco.modo", old.mode.value, new.mode.value)
    yield from _line("banco.regras", old.rules.value, new.rules.value)
    yield from _line("banco.prazo_minutos", old.timeout_min, new.timeout_min)
    contexts = (dict(old.contexts), dict(new.contexts))
    yield from _line(
        "banco.contextos", *(sorted(f"{k}={v}" for k, v in c.items()) for c in contexts)
    )


def _envs(before: CycleView, after: CycleView) -> Iterator[str]:
    for name, old in before.envs.items():
        new = after.envs.get(name)
        if new is None:
            continue
        if old.approvers != new.approvers:
            yield f"aprovadores de {name}: {_people(old.approvers)} → {_people(new.approvers)}"
        if old.acceptors != new.acceptors:
            yield f"aceite de {name}: {_people(old.acceptors)} → {_people(new.acceptors)}"
        yield from _line(f"confirmação da implantação em {name}", old.deploy, new.deploy)


def policy_changes(before: RepoPolicy, after: RepoPolicy) -> dict[str, list[str]]:
    """O que muda na política efetiva, por assunto, em linhas ``campo: antes → depois``."""
    found = {
        "seguranca": list(_security(before, after)),
        "trunk": list(_trunk(before.cycle.trunk, after.cycle.trunk)),
        "banco": list(_database(before.cycle, after.cycle)),
        "ambientes": list(_envs(before.cycle, after.cycle)),
        "linhas": list(_line("linhas de manutenção", before.cycle.lines, after.cycle.lines)),
        "anel": list(_line("anel do engine", before.ring, after.ring)),
        "governanca": [
            *_line("governado (rulesets)", before.governed, after.governed),
            *_line("quebra-vidro (bypass do ruleset)", before.break_glass, after.break_glass),
        ],
    }
    return {topic: lines for topic, lines in found.items() if lines}


def _weaker(stronger: RepoPolicy, weaker: RepoPolicy) -> bool:
    """``weaker`` tem nível ou modo abaixo de ``stronger`` (a regra do "só endurece")."""
    return bool(resolve_security(stronger.level, stronger.mode, weaker.level, weaker.mode).findings)


def _loosens(before: RepoPolicy, after: RepoPolicy, targets: Collection[str]) -> list[str]:
    found = loosened(before.cycle, after.cycle, targets)
    if _weaker(before, after):
        found.insert(
            0, f"seguranca de {before.level}/{before.mode} para {after.level}/{after.mode}"
        )
    return found


def _tightens(
    before: RepoPolicy, after: RepoPolicy, targets: Collection[str], topics: Collection[str]
) -> list[str]:
    """Assuntos que apertam: o GOV010 de depois para antes acharia afrouxamento."""
    old, new = before.cycle, after.cycle
    same = replace(new, trunk=old.trunk, database=old.database)
    checks = {
        "seguranca": _weaker(after, before),
        "trunk": bool(trunk_loosened(new.trunk, old.trunk)),
        "banco": bool(database_loosened(new.database, old.database)),
        "ambientes": bool(loosened(same, old, targets)),
        "linhas": old.lines and not new.lines,
    }
    return [topic for topic, tight in checks.items() if tight and topic in topics]


def _now_block(before: TrunkMode, after: TrunkMode) -> bool:
    return after is TrunkMode.BLOCK and before is not TrunkMode.BLOCK


def needs_trunk_estimate(before: RepoPolicy, after: RepoPolicy) -> bool:
    """TBD001/TBD002 passam a reprovar algo que antes passava?"""
    old, new = before.cycle.trunk, after.cycle.trunk
    if new.mode is not TrunkMode.BLOCK:
        return False
    stricter = new.max_days < old.max_days or new.max_lines < old.max_lines
    return old.mode is not TrunkMode.BLOCK or stricter or new.ignore != old.ignore


def _risks(before: RepoPolicy, after: RepoPolicy) -> Iterator[str]:
    gates = [
        g.value
        for g in Gate
        if after.gates.get(g) is Enforcement.BLOCK and before.gates.get(g) is not Enforcement.BLOCK
    ]
    if gates:
        yield f"gates passam a bloquear: {', '.join(gates)} (não estimado)"
    if _now_block(before.cycle.trunk.red_main, after.cycle.trunk.red_main):
        yield "TBD003 (main vermelha) passa a bloquear (não estimado)"
    if _now_block(before.cycle.database.rules, after.cycle.database.rules):
        yield "DB001 a DB005 passam a bloquear (não estimado)"


def repo_outcome(
    repo: str,
    before: RepoPolicy,
    after: RepoPolicy,
    targets: Collection[str],
    estimate: TrunkEstimate | None = None,
) -> RepoOutcome:
    """Compara as duas políticas do repositório. ``estimate``: PRs recentes contra o trunk novo
    (``None`` = não estimado)."""
    red = [p for p in after.problems if p not in before.problems]
    risks, notes = list(_risks(before, after)), []
    if needs_trunk_estimate(before, after):
        if estimate is None:
            risks.insert(0, "TBD001/TBD002 passam a bloquear (não estimado)")
        elif estimate.blocked:
            red.append(estimate.text())
        else:
            notes.append(estimate.text())
    topics = policy_changes(before, after)
    changes = tuple(line for lines in topics.values() for line in lines)
    verdict = Verdict.CHANGES if changes or risks else Verdict.SAME
    return RepoOutcome(
        repo,
        Verdict.RED if red else verdict,
        tuple(red),
        tuple(risks),
        changes,
        tuple(_loosens(before, after, targets)),
        tuple(_tightens(before, after, targets, topics)),
        tuple(p for p in after.problems if p in before.problems),
        tuple(notes),
    )


def _flat(data: Any, path: str = "") -> Iterator[tuple[str, Any]]:
    if isinstance(data, Mapping) and data:
        for key, value in data.items():
            yield from _flat(value, f"{path}.{key}" if path else str(key))
    else:
        yield path, data


def flat_changes(before: Mapping[str, Any], after: Mapping[str, Any]) -> list[str]:
    """Campos da org que mudam (com os padrões preenchidos), ``campo: antes → depois``."""
    old, new = dict(_flat(before)), dict(_flat(after))
    pairs = ((key, _text(old.get(key)), _text(new.get(key))) for key in old.keys() | new.keys())
    # Um mapa vazio que passa a ter campos some do achatado: "(vazio) → (vazio)" não diz nada.
    return sorted(f"{key}: {a} → {b}" for key, a, b in pairs if a != b)


def sorted_outcomes(outcomes: Sequence[RepoOutcome]) -> list[RepoOutcome]:
    """Vermelhos primeiro, depois os que mudam, depois os iguais; por nome dentro de cada um."""
    rank = {Verdict.RED: 0, Verdict.CHANGES: 1, Verdict.SAME: 2}
    return sorted(outcomes, key=lambda o: (rank[o.verdict], o.repo.lower()))
