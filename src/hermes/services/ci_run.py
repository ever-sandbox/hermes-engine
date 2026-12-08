"""Caso de uso ``hermes ci``: avaliação de um evento de CI e o ``hermes-report.json``.

Sempre roda o gate ``compliance`` (contratos, governança, waivers). Com execução ligada,
roda também ``test`` (por alvo, em ondas), ``secrets`` e ``sast`` em contêiner. Gates do
nível que o engine ainda não executa aparecem como ``skipped:not-applicable`` com motivo.
"""

from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime

from hermes import __version__
from hermes.adapters.git import GitRepo
from hermes.adapters.worktree import Worktree
from hermes.contracts.org_config import SecurityFloor, WaiverPolicy
from hermes.contracts.report import (
    Artifact,
    EngineInfo,
    FindingModel,
    GateResult,
    HermesReport,
    Plan,
    RunInfo,
    SbomInfo,
    SecurityInfo,
    VersionInfo,
)
from hermes.domain.ci_event import EventFacts
from hermes.domain.config_check import (
    missing_base_finding,
    overlays_to_validate,
    targets_without_base,
)
from hermes.domain.database_rules import DATABASE_WAIVERS
from hermes.domain.findings import Finding, FindingClass, Severity, exit_code_for
from hermes.domain.gate_jobs import JOB_GATES, POLICY_JOB
from hermes.domain.kustomize import overlay_names_findings
from hermes.domain.levels import Enforcement, Gate, ResolvedSecurity
from hermes.domain.recipes import SBOM_FILE
from hermes.domain.source_scope import versioned_outputs
from hermes.domain.status import CacheStatus, CheckStatus
from hermes.domain.targets import Target, discover_targets
from hermes.domain.trunk import TRUNK_WAIVERS
from hermes.domain.waiving import waive, waive_named
from hermes.services.config_validation import overlay_image_findings
from hermes.services.execute import (
    EXECUTED_GATES,
    Evidence,
    ExecOptions,
    ExecOutcome,
    execute_plan,
    validate_config,
)
from hermes.services.image_cache import recorded_digests
from hermes.services.line_signers import line_digests
from hermes.services.planning import PlanOutcome, PlanPolicy, make_plan
from hermes.services.signature import promoted_refs
from hermes.services.validation import validate_worktree
from hermes.services.versioning import PrPreview, target_versions

__all__ = ["SBOM_ARTIFACT", "CiContext", "LineRun", "run_ci"]

SBOM_ARTIFACT = "hermes-sbom"  # nome do artefato no workflow ci.yml
_NAMED_WAIVERS = {**TRUNK_WAIVERS, **DATABASE_WAIVERS}
"""Waivers por nome das regras de PR (TBD, ADR 0035; DB, ADR 0037)."""


@dataclass(frozen=True)
class LineRun:
    """Evento de uma linha: quem governa (main), a versão da linha e o que pode ser publicado."""

    governing_rev: str
    versions: tuple[VersionInfo, ...] = ()


@dataclass(frozen=True)
class CiContext:
    """Parâmetros da execução vindos do ambiente do CI."""

    repo_slug: str
    facts: EventFacts
    engine_ref: str
    run_url: str | None
    floor: SecurityFloor
    waiver_policy: WaiverPolicy
    exec_options: ExecOptions | None = None
    extra_findings: tuple[Finding, ...] = ()
    line: LineRun | None = None
    """Evento de linha de manutenção (ADR 0026)."""
    lines: bool = False
    """Linhas ligadas: a versão da main ignora as tags delas."""
    rendered_refs: tuple[tuple[str, str], ...] = ()
    """(alvo, imagem@digest) que o PR põe no render da produção (ADR 0029)."""
    gate: str | None = None
    """Um job por gate (ADR 0032): ``politica`` ou o nome de um gate; ``None`` = tudo junto."""
    on_evidence: Callable[[Sequence[Evidence], Enforcement], None] | None = None
    """Recebe a saída inteira do gate, para o log do job."""


def _to_model(f: Finding) -> FindingModel:
    return FindingModel(
        rule_id=f.rule_id,
        severity=f.severity,
        finding_class=f.finding_class,
        message=f.message,
        fix=f.fix,
        location=f.location,
        waivable=f.waivable,
    )


def _pending(enforcement: dict[Gate, Enforcement], done: frozenset[Gate]) -> list[GateResult]:
    return [
        GateResult(gate=g, enforcement=e, status=CheckStatus.SKIPPED_NOT_APPLICABLE)
        for g, e in enforcement.items()
        if g is not Gate.COMPLIANCE and g not in done and e is not Enforcement.OFF
    ]


def _pending_finding(pending: list[GateResult]) -> Finding:
    names = ", ".join(g.gate for g in pending)
    return Finding(
        "ENG001",
        Severity.INFO,
        FindingClass.VALIDATION,
        f"gates ainda não executados pelo engine nesta versão: {names}",
        "Nada a fazer: chegam numa próxima versão do engine.",
    )


def _waves(tree: Worktree, plan: Plan) -> list[list[Target]]:
    by_id = {t.id: t for t in discover_targets(tree.list_files())}
    return [[by_id[i] for i in wave if i in by_id] for wave in plan.waves]


_PR_EVENTS = frozenset({"pull_request", "merge_group"})


def _pr_preview(facts: EventFacts) -> PrPreview | None:
    """Em PR e na fila de merge, a versão vem do título do PR (vira o commit do squash)."""
    if facts.event not in _PR_EVENTS or not facts.pr_title or not facts.base_sha:
        return None
    return PrPreview(facts.base_sha, facts.pr_title)


def _versions(repo: GitRepo, tree: Worktree, plan: Plan, ctx: CiContext) -> tuple[VersionInfo, ...]:
    """SemVer dos targets selecionados no plano (numa linha, só o alvo dela)."""
    if ctx.line is not None:
        return ctx.line.versions
    facts = ctx.facts
    every = discover_targets(tree.list_files())
    selected = {t.id for t in plan.targets if t.selected}
    chosen = [t for t in every if t.id in selected]
    ids = [t.id for t in every]
    return target_versions(repo, facts.head_sha, chosen, ids, _pr_preview(facts), ctx.lines)


def _paths(plan: Plan) -> dict[str, str]:
    """ID do target -> caminho (o ``alvo`` dos waivers é um caminho)."""
    return {t.id: t.path for t in plan.targets}


def _mark_waived(
    gates: Sequence[GateResult], waived: set[tuple[Gate, str | None]]
) -> tuple[GateResult, ...]:
    """Gate que falhou e teve todos os achados dispensados fica ``waived``."""
    return tuple(
        g.model_copy(update={"status": CheckStatus.WAIVED})
        if g.status is CheckStatus.FAILED and (g.gate, g.target) in waived
        else g
        for g in gates
    )


def _with_cache(plan: Plan, artifacts: Sequence[Artifact], reused: frozenset[str]) -> Plan:
    """Marca no plano se a imagem de cada alvo veio do cache ou foi construída agora."""
    built = {a.target for a in artifacts}
    targets = tuple(
        t.model_copy(
            update={"cache": CacheStatus.REUSED if t.id in reused else CacheStatus.EXECUTED}
        )
        if t.id in built
        else t
        for t in plan.targets
    )
    return plan.model_copy(update={"targets": targets})


def _missing_bases(tree: Worktree, plan: Plan, files: Sequence[str]) -> list[Finding]:
    """CFG012 dos targets do plano que publicam imagem sem base do Kustomize."""
    present = set(files)
    deployable = [t.id for wave in _waves(tree, plan) for t in wave if t.dockerfile in present]
    return [missing_base_finding(t) for t in targets_without_base(deployable, files)]


def _changed(repo: GitRepo, ctx: CiContext) -> tuple[str, ...] | None:
    """Arquivos alterados; ``None`` sem base (execução completa: valida todos os overlays)."""
    facts = ctx.facts
    return repo.changed_files(facts.base_sha, facts.head_sha) if facts.base_sha else None


def _with_overlays(
    repo: GitRepo,
    tree: Worktree,
    ctx: CiContext,
    changed: tuple[str, ...] | None,
    overlays: tuple[str, ...],
) -> ExecOptions | None:
    """Opções de execução com os digests a verificar (signature), os overlays a validar e o que
    o scan de segredos lê além do código."""
    opts = ctx.exec_options
    if opts is None:
        return None
    promoted = promoted_refs(changed, tree.read) if changed is not None else []
    verify = tuple(sorted({*promoted, *ctx.rendered_refs}))
    scan = versioned_outputs(repo.list_files(ctx.facts.head_sha))
    lines = line_digests(repo, ctx.facts.base_sha, tree if ctx.lines else None) if verify else {}
    return replace(opts, verify=verify, overlays=overlays, scan_paths=scan, line_digests=lines)


def _enriched(
    tree: Worktree,
    ctx: CiContext,
    plan: Plan,
    opts: ExecOptions,
    versions: Sequence[VersionInfo],
    enforcement: dict[Gate, Enforcement],
) -> ExecOptions:
    """Versões, hashes e provas do cache para a execução."""
    # A linha não lê nem grava o cache por conteúdo: imagem dela nunca vira imagem da main.
    cached = plan.targets if ctx.line is None else ()
    hashes = {t.id: t.content_hash for t in cached if t.content_hash}
    opts = replace(
        opts,
        versions={v.target: v.version for v in versions},
        hashes=hashes,
        signature=enforcement.get(Gate.SIGNATURE, Enforcement.OFF),
        recorded=recorded_digests(tree, hashes),
    )
    if ctx.line is not None:
        opts = replace(opts, publish_only=frozenset(v.target for v in versions))
    return opts


def run_ci(repo: GitRepo, tree: Worktree, ctx: CiContext, today: date) -> HermesReport:
    """Valida, planeja, executa (se pedido) e monta o relatório."""
    started, facts = datetime.now(UTC), ctx.facts
    policy = PlanPolicy(
        ctx.floor,
        ctx.waiver_policy,
        facts.trusted,
        ctx.line.governing_rev if ctx.line else None,
        facts.trusted and ctx.exec_options is not None and ctx.exec_options.publish,
    )
    outcome = make_plan(repo, facts.base_sha, facts.head_sha, today, policy)
    extra = waive_named(ctx.extra_findings, outcome.waivers, _NAMED_WAIVERS)
    findings = [*validate_worktree(tree, None, today), *outcome.findings, *extra]
    enforcement = dict(outcome.security.effective_gates())
    executed: tuple[GateResult, ...] = ()
    artifacts: tuple[Artifact, ...] = ()
    changed = _changed(repo, ctx)
    files = tree.list_files()
    overlays = overlays_to_validate(files if changed is None else changed, files)
    findings += overlay_image_findings(tree, overlays)
    findings += overlay_names_findings(changed or (), files)
    findings += _missing_bases(tree, outcome.plan, files)
    versions = _versions(repo, tree, outcome.plan, ctx)
    opts = _with_overlays(repo, tree, ctx, changed, overlays)
    plan = outcome.plan
    if opts is not None:
        opts = _enriched(tree, ctx, plan, opts, versions, enforcement)
    if ctx.gate is not None and ctx.gate != POLICY_JOB:
        return _gate_report(ctx, tree, outcome, versions, opts, started)
    if ctx.gate == POLICY_JOB:
        if opts is not None:
            findings += validate_config(tree.root, overlays, opts.scan_paths)
        opts = None
    if opts is not None:
        result = execute_plan(tree.root, _waves(tree, plan), enforcement, opts)
        artifacts = result.artifacts
        waived_findings, waived = waive(result.findings, outcome.waivers, _paths(plan))
        findings += waived_findings
        executed = _mark_waived(result.gates, waived)
        plan = _with_cache(plan, artifacts, result.reused)
    done = EXECUTED_GATES if ctx.exec_options or ctx.gate == POLICY_JOB else frozenset()
    pending = _pending(enforcement, done)
    if pending:
        findings.append(_pending_finding(pending))
    unique = tuple(dict.fromkeys(findings))
    blocking = any(
        f.severity is Severity.BLOCK and f.finding_class is not FindingClass.VALIDATION
        for f in unique
    )
    compliance = GateResult(
        gate=Gate.COMPLIANCE,
        enforcement=Enforcement.BLOCK,
        status=CheckStatus.FAILED if blocking else CheckStatus.PASSED,
    )
    parts = _Parts(
        plan,
        (compliance, *executed, *pending),
        unique,
        outcome.security,
        versions,
        artifacts,
        _sbom(executed),
    )
    return _report(ctx, started, parts)


@dataclass(frozen=True)
class _Parts:
    """O que vai no relatório de um job (ou de todos juntos)."""

    plan: Plan
    gates: Sequence[GateResult]
    findings: Sequence[Finding]
    security: ResolvedSecurity
    versions: Sequence[VersionInfo]
    artifacts: Sequence[Artifact] = ()
    sbom: SbomInfo | None = None


def _report(ctx: CiContext, started: datetime, parts: _Parts) -> HermesReport:
    plan, unique, security = parts.plan, parts.findings, parts.security
    gates, artifacts, versions, sbom = parts.gates, parts.artifacts, parts.versions, parts.sbom
    facts = ctx.facts
    code = exit_code_for(unique)
    return HermesReport(
        schema_version="hermes-report/v1",
        engine=EngineInfo(version=__version__, ref=ctx.engine_ref),
        run=RunInfo(
            repo=ctx.repo_slug,
            sha=facts.head_sha,
            base_sha=facts.base_sha,
            event=facts.event,
            url=ctx.run_url,
            started_at=started,
            finished_at=datetime.now(UTC),
        ),
        verdict=CheckStatus.PASSED if code == 0 else CheckStatus.FAILED,
        exit_code=code,
        plan=plan,
        gates=tuple(gates),
        findings=tuple(_to_model(f) for f in unique),
        artifacts=tuple(artifacts),
        security=SecurityInfo(level=security.level, mode=security.mode),
        sbom=sbom,
        versions=tuple(versions),
    )


def _gate_report(
    ctx: CiContext,
    tree: Worktree,
    outcome: PlanOutcome,
    versions: Sequence[VersionInfo],
    opts: ExecOptions | None,
    started: datetime,
) -> HermesReport:
    """Parte do relatório de um job de gate: só os achados dele, com os waivers aplicados.
    Regras, governança e aprovações são do job ``politica``."""
    gate = Gate(str(ctx.gate))
    if gate not in JOB_GATES:
        msg = f"gate sem job próprio: {gate}"
        raise ValueError(msg)
    if opts is None:
        msg = "--gate de execução pede --execute"
        raise ValueError(msg)
    plan = outcome.plan
    enforcement = dict(outcome.security.effective_gates())
    result: ExecOutcome = execute_plan(
        tree.root, _waves(tree, plan), enforcement, replace(opts, only=gate)
    )
    if ctx.on_evidence is not None:
        ctx.on_evidence(result.evidence, enforcement.get(gate, Enforcement.OFF))
    findings, waived = waive(result.findings, outcome.waivers, _paths(plan))
    executed = _mark_waived(result.gates, waived)
    if gate is Gate.BUILD:
        plan = _with_cache(plan, result.artifacts, result.reused)
    unique = tuple(dict.fromkeys(findings))
    parts = _Parts(
        plan, executed, unique, outcome.security, versions, result.artifacts, _sbom(executed)
    )
    return _report(ctx, started, parts)


def _sbom(executed: tuple[GateResult, ...]) -> SbomInfo | None:
    produced = any(g.gate is Gate.SBOM and g.status is CheckStatus.PASSED for g in executed)
    return SbomInfo(artifact=SBOM_ARTIFACT, path=SBOM_FILE) if produced else None
