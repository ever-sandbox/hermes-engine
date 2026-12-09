"""Caso de uso ``hermes plan``: o que roda neste PR/push, e por quê.

Config, waivers e política vêm da **base** (ADR 0003). O head só fornece o diff e é comparado
contra a base para detectar afrouxamento.
"""

from collections.abc import Collection
from dataclasses import dataclass, field
from datetime import date

from hermes.adapters.git import GitRepo
from hermes.contracts.org_config import SecurityFloor, WaiverPolicy
from hermes.contracts.repo_config import HermesRepoConfig
from hermes.contracts.report import Plan, TargetPlan
from hermes.domain.findings import Finding, FindingClass, Severity
from hermes.domain.governance import WaiverEntry, compare_head, evaluate_waivers
from hermes.domain.impact import select_targets
from hermes.domain.levels import ResolvedSecurity, resolve_security
from hermes.domain.plan import build_waves, plan_hash
from hermes.domain.promotion import OVERLAY_ROOT
from hermes.services.content import target_hashes
from hermes.services.main_state import undelivered
from hermes.services.quarantine import load_quarantine
from hermes.services.snapshot import Snapshot, security_of, take_snapshot, union_graph

__all__ = ["PlanOutcome", "PlanPolicy", "make_plan"]


@dataclass(frozen=True)
class PlanPolicy:
    """Pisos da org e se o evento é confiável (push no branch padrão governa por si)."""

    floor: SecurityFloor = field(default_factory=SecurityFloor)
    waivers: WaiverPolicy = field(default_factory=WaiverPolicy)
    trusted: bool = False
    governing_rev: str | None = None
    """Revisão que governa no lugar da base: a main, num evento de linha (ADR 0026)."""
    resume: bool = False
    """Push que publica: inclui os targets que ainda não chegaram ao 1º ambiente (ADR 0028)."""


@dataclass(frozen=True)
class PlanOutcome:
    """Plano, segurança efetiva e todos os achados da avaliação."""

    plan: Plan
    security: ResolvedSecurity
    findings: tuple[Finding, ...]
    waivers: tuple[WaiverEntry, ...] = ()
    """Waivers ativos (da branch base, validados): aplicados aos achados dos gates."""


def _governing_config(
    base: Snapshot, head: Snapshot, trusted: bool
) -> tuple[HermesRepoConfig, list[Finding]]:
    # Push confiável no branch padrão: o commit já foi revisado e mergeado; ele governa.
    if trusted and head.config is not None:
        return head.config, []
    if base.config is not None:
        return base.config, []
    if head.config is None:
        msg = "hermes.yml não existe na base nem no head. Rode: hermes init"
        raise FileNotFoundError(msg)
    adoption = Finding(
        "GOV001",
        Severity.INFO,
        FindingClass.POLICY,
        "Primeiro hermes.yml do repositório: este PR usa a versão dele mesmo.",
        "Nada a fazer. Depois do merge, vale a versão da main.",
        location="hermes.yml",
    )
    return head.config, [adoption]


_UNCHANGED = "nenhum arquivo do target nem das dependências dele mudou"
_DEPLOY_ONLY = (
    "só mudaram os manifestos de implantação do target (infra/): "
    "eles são conferidos à parte e não pedem build"
)


def _not_selected(target_id: str, changed: Collection[str]) -> tuple[str, ...]:
    """Motivo, em português simples, de o target ficar fora do plano."""
    prefix = f"{OVERLAY_ROOT}/{target_id}/"
    return (_DEPLOY_ONLY if any(p.startswith(prefix) for p in changed) else _UNCHANGED,)


def _target_plans(
    head: Snapshot,
    reasons: dict[str, tuple[str, ...]],
    hashes: dict[str, str],
    resumed: Collection[str] = (),
    changed: Collection[str] = (),
) -> tuple[TargetPlan, ...]:
    return tuple(
        TargetPlan(
            id=t.id,
            path=t.path or ".",
            stack=t.stack.value,
            selected=t.id in reasons,
            reasons=reasons.get(t.id) or _not_selected(t.id, changed),
            content_hash=hashes.get(t.id),
            resumed=t.id in resumed,
        )
        for t in head.targets
    )


def _full_run(head: Snapshot) -> dict[str, tuple[str, ...]]:
    why = ("sem commit anterior para comparar: entram todos os targets",)
    return {t.id: why for t in head.targets}


def _resumed(repo: GitRepo, head: str, config: HermesRepoConfig) -> dict[str, tuple[str, ...]]:
    """Targets de pushes anteriores que não chegaram ao primeiro ambiente (congelado = nenhum)."""
    first = next(e.nome for e in config.ciclo.ambientes if e.promove_de is None)
    if first in config.ciclo.entrega.pausar:
        return {}
    found = undelivered(repo, head, first, load_quarantine(repo, head))
    return {t: (why,) for t, why in found.items()}


def make_plan(
    repo: GitRepo,
    base_rev: str | None,
    head_rev: str,
    today: date,
    policy: PlanPolicy | None = None,
) -> PlanOutcome:
    """Monta o plano determinístico e reúne os achados de governança."""
    policy = policy or PlanPolicy()
    floor, waiver_policy, trusted = policy.floor, policy.waivers, policy.trusted
    repo.ensure_full_history()
    head = take_snapshot(repo, head_rev)
    base = head if base_rev is None else take_snapshot(repo, base_rev)
    line = policy.governing_rev is not None
    governing = take_snapshot(repo, policy.governing_rev) if policy.governing_rev else base
    config, findings = _governing_config(governing, head, trusted)
    security = resolve_security(
        floor.nivel_minimo, floor.modo_minimo, config.seguranca.nivel, config.seguranca.modo
    )
    findings.extend(security.findings)
    active_waivers, waiver_findings = evaluate_waivers(
        governing.waivers, today, waiver_policy.max_dias, waiver_policy.nunca_dispensaveis
    )
    findings.extend(waiver_findings)
    changed = () if base_rev is None else repo.changed_files(base.sha, head.sha)
    # Na linha, a governança é comparada byte a byte com a da main (LIN006).
    if not line and head.config is not None and base.config is not None:
        findings.extend(
            compare_head(
                security_of(base.config),
                security_of(head.config),
                base.waivers,
                head.waivers,
                changed,
            )
        )
    graph = union_graph(base, head)
    reasons = (
        _full_run(head)
        if base_rev is None
        else dict(select_targets(changed, head.targets, graph).reasons)
    )
    resumed = _resumed(repo, head.sha, config) if policy.resume and base_rev is not None else {}
    resumed = {t: why for t, why in resumed.items() if t not in reasons}
    reasons |= resumed
    waves = build_waves(frozenset(reasons), graph)
    payload = {"waves": waves, "level": security.level, "mode": security.mode}
    hashes = target_hashes(repo, head.sha, head.targets, head.graph)
    targets = _target_plans(head, reasons, hashes, resumed, changed)
    plan = Plan(hash=plan_hash(payload), targets=targets, waves=waves)
    return PlanOutcome(
        plan=plan, security=security, findings=tuple(findings), waivers=active_waivers
    )
