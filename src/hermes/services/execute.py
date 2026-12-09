"""Execução do plano em contêiner: gates de repo, alvos por onda e imagens.

Alvos de uma mesma onda rodam em paralelo; a onda seguinte só começa quando a anterior
termina. Falha num gate ``block`` reprova; num gate ``observe`` vira aviso. Sem bloqueio até
aqui, o push confiável publica as imagens; os demais eventos só constroem (gate ``build``).
"""

import asyncio
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path

from hermes.adapters.containers import (
    ContainerInfraError,
    ContainerRunner,
    CosignAccess,
    RunResult,
    session,
)
from hermes.contracts.report import Artifact, GateResult, ImageKind
from hermes.domain.content_hash import cache_tag
from hermes.domain.database import MigrationBuild
from hermes.domain.findings import Finding, FindingClass, Severity
from hermes.domain.gate_jobs import GATE_LABEL
from hermes.domain.levels import Enforcement, Gate
from hermes.domain.logs import summarize_log
from hermes.domain.overlay_images import migration_image
from hermes.domain.recipes import GATE_RECIPES, image_name, recipe_for_target
from hermes.domain.scan_reports import ScanHit, read_report
from hermes.domain.signature import SignerIdentity
from hermes.domain.status import CheckStatus
from hermes.domain.targets import Target
from hermes.domain.waiving import GATE_RULE
from hermes.services.config_validation import validate_overlays
from hermes.services.image_build import MigrationJob, build_waves, judge_build, judge_migration
from hermes.services.image_cache import CacheProof, find_reusable, ignored_finding
from hermes.services.infra import infra_finding, infra_judged
from hermes.services.signature import SignatureJob, run_signature

__all__ = [
    "EXECUTED_GATES",
    "Evidence",
    "ExecOptions",
    "ExecOutcome",
    "execute_plan",
    "validate_config",
]

Judged = tuple[GateResult, Finding | None]
EXECUTED_GATES = frozenset({Gate.TEST, Gate.BUILD, Gate.SIGNATURE, *GATE_RECIPES})
_FIX = {
    Gate.TEST: "Reproduza localmente (o comando está no log do job), corrija e faça push.",
    Gate.SECRETS: (
        "Revogue o segredo onde ele foi criado (ele já vazou) e tire-o do código. Falso "
        "positivo: waiver da regra num PR só com `.hermes/waivers.yml`."
    ),
    Gate.SAST: (
        "Corrija o trecho apontado pela ferramenta de análise (veja o log do job). Falso "
        "positivo: waiver com validade num PR só com `.hermes/waivers.yml`."
    ),
    Gate.VULNERABILITY: (
        "Atualize a dependência para a versão corrigida indicada nos achados (veja o log do job)."
    ),
    Gate.SCA: (
        "Troque a dependência por uma de licença permitida. Sem alternativa: peça exceção ao "
        "time jurídico, conforme a política de licenças da org."
    ),
    Gate.SBOM: (
        "Em geral não é o seu código: rode o job de novo (Re-run). Se repetir, avise a "
        "plataforma; sem SBOM a imagem não é publicada."
    ),
}


@dataclass(frozen=True)
class ExecOptions:
    """Parâmetros de execução. Publicar imagem só em evento confiável (push na main)."""

    product: str
    head_sha: str
    registry: str | None = None
    publish: bool = False
    username: str = "hermes"
    token: str | None = None
    signer: SignerIdentity | None = None
    verify: tuple[tuple[str, str], ...] = ()
    """(alvo, imagem@digest) dos overlays alterados, cuja assinatura é verificada."""
    overlays: tuple[str, ...] = ()
    """Diretórios de overlay a validar com kustomize + kubeconform (config-validacao)."""
    versions: Mapping[str, str] = field(default_factory=dict)
    """Alvo -> versão SemVer do build (vai no relatório e na origem; a imagem é o digest)."""
    hashes: Mapping[str, str] = field(default_factory=dict)
    """Alvo -> hash de conteúdo; imagem do mesmo hash, com prova, é reaproveitada (ADR 0029)."""
    signature: Enforcement = Enforcement.OFF
    """Gate ``signature``: ligado, a prova do cache é a assinatura; senão, o git da main."""
    recorded: Mapping[str, tuple[str, ...]] = field(default_factory=dict)
    """Alvo -> digests que o git da main registra para o hash atual (``hermes-origem.yaml``)."""
    publish_only: frozenset[str] | None = None
    """Alvos que podem ser publicados (``None`` = todos); numa linha, só o dela (ADR 0026)."""
    scan_paths: tuple[str, ...] = ()
    """Pastas de build versionadas, que o scan de segredos também lê."""
    line_digests: Mapping[str, str] = field(default_factory=dict)
    """Digest -> linha que o construiu, pelos registros de hotfix."""
    only: Gate | None = None
    """Um job por gate (ADR 0032): roda só este gate; ``None`` = todos, em sequência."""
    migrations: Mapping[str, MigrationBuild] = field(default_factory=dict)
    """Alvo -> imagem de migração a construir junto com a da aplicação (ADR 0037)."""
    repo: str = ""
    """Repositório (``dono/nome`` ou ``nome``): as imagens são ``<registry>/<nome>/<alvo>``
    (ADR 0039). Vazio não publica: sem ele o nome da imagem colidiria entre repositórios."""

    def migration_job(self) -> MigrationJob:
        """Imagens de migração deste evento, com a versão de cada target."""
        auth = (self.username, self.token) if self.token else None
        fallback = f"sha-{self.head_sha[:12]}"
        return MigrationJob(self.migrations, self.versions, fallback, auth, self.registry)

    def cache_proof(self) -> CacheProof:
        """O que prova que uma imagem do cache é da main."""
        auth = (self.username, self.token) if self.token else None
        return CacheProof(self.signer, CosignAccess(auth), self.signature, self.recorded)

    def signature_job(self, enforcement: Enforcement) -> SignatureJob:
        """Verificação das assinaturas. Assinar é do ``hermes assinar``, em outro job (ADR 0027)."""
        auth = (self.username, self.token) if self.token else None
        return SignatureJob(
            self.signer,
            CosignAccess(auth),
            enforcement,
            verify=self.verify,
            registry=self.registry,
            lines=self.line_digests,
        )


@dataclass(frozen=True)
class Evidence:
    """Saída inteira de uma receita, para o log do job (sem o corte do comentário do PR)."""

    title: str
    log: str
    hits: tuple[ScanHit, ...] = ()
    failed: bool = False


@dataclass(frozen=True)
class ExecOutcome:
    """Resultados dos gates executados, achados e imagens publicadas."""

    gates: tuple[GateResult, ...]
    findings: tuple[Finding, ...]
    artifacts: tuple[Artifact, ...]
    reused: frozenset[str] = frozenset()
    """Alvos cuja imagem veio do cache (mesmo hash de conteúdo já publicado)."""
    evidence: tuple[Evidence, ...] = ()


def _judge(
    gate: Gate, enforcement: Enforcement, result: RunResult, target: str | None
) -> tuple[GateResult, Finding | None]:
    label = GATE_LABEL[gate]
    where = f"em `{target}`" if target else "no repositório"
    if result.infra:
        return infra_judged(gate, enforcement, f"o gate {label} {where}", result.log, target)
    scan = read_report(gate, result.report) if result.report is not None else None
    if result.report is not None and scan is None:
        what = f"o gate {label} {where} (relatório do scanner ilegível)"
        return infra_judged(gate, enforcement, what, result.log, target)
    if scan is not None and scan.lines:
        result = replace(result, ok=False)
    status = CheckStatus.PASSED if result.ok else CheckStatus.FAILED
    gate_result = GateResult(
        gate=gate,
        target=target,
        enforcement=enforcement,
        status=status,
        seconds=round(result.seconds, 1),
    )
    if result.ok:
        return gate_result, None
    severity = enforcement.severity
    if scan is not None:
        message = f"{label}: {len(scan.lines)} achado(s) {where}:\n{scan.summary()}"
    else:
        message = f"{label}: o comando terminou com erro {where}:\n{summarize_log(result.log)}"
    finding = Finding(
        GATE_RULE[gate][0], severity, FindingClass.VALIDATION, message, _FIX[gate], target
    )
    # CRITICAL nunca é dispensável, qualquer que seja o waiver (``domain/waiving``).
    return gate_result, replace(finding, waivable=scan is None or not scan.critical)


def _evidence(gate: Gate, result: RunResult, target: str | None) -> Evidence:
    scan = read_report(gate, result.report) if result.report is not None else None
    title = f"{GATE_LABEL[gate]} · {target}" if target else GATE_LABEL[gate]
    hits = scan.hits() if scan is not None else ()
    return Evidence(title, result.log, hits, not result.ok or bool(hits))


async def _repo_gates(
    runner: ContainerRunner,
    enforcement: Mapping[Gate, Enforcement],
    seen: list[Evidence] | None = None,
) -> list[tuple[GateResult, Finding | None]]:
    gates = [g for g in GATE_RECIPES if enforcement.get(g, Enforcement.OFF) is not Enforcement.OFF]
    results = await asyncio.gather(*(runner.run(GATE_RECIPES[g]) for g in gates))
    if seen is not None:
        seen += [_evidence(g, r, None) for g, r in zip(gates, results, strict=True)]
    return [_judge(g, enforcement[g], r, None) for g, r in zip(gates, results, strict=True)]


async def _waves(
    runner: ContainerRunner,
    waves: Sequence[Sequence[Target]],
    enforcement: Enforcement,
    seen: list[Evidence] | None = None,
) -> list[tuple[GateResult, Finding | None]]:
    judged: list[tuple[GateResult, Finding | None]] = []
    for wave in waves:
        results = await asyncio.gather(*(runner.run(recipe_for_target(t)) for t in wave))
        if seen is not None:
            seen += [_evidence(Gate.TEST, r, t.id) for t, r in zip(wave, results, strict=True)]
        judged += [
            _judge(Gate.TEST, enforcement, r, t.id) for t, r in zip(wave, results, strict=True)
        ]
    return judged


async def _images(
    runner: ContainerRunner, root: Path, targets: Sequence[Target], opts: ExecOptions
) -> tuple[list[Artifact], frozenset[str], list[Judged]]:
    """Publica a imagem de cada alvo com Dockerfile; reaproveita a do mesmo hash de conteúdo,
    se houver prova de que foi a main que a construiu.

    Para na primeira falha: o que já foi publicado segue no relatório e a reexecução reaproveita.
    """
    if not (opts.publish and opts.registry and opts.token and opts.repo):
        return [], frozenset(), []
    artifacts: list[Artifact] = []
    reused: set[str] = set()
    notes: list[Judged] = []
    for target in targets:
        if opts.publish_only is not None and target.id not in opts.publish_only:
            continue
        if not (root / target.dockerfile).is_file():
            continue
        image = image_name(opts.registry, opts.repo, target)
        found, cached, ignored = await _image_digest(runner, target, image, opts)
        judged, _ = judge = judge_build(target, Enforcement.BLOCK, found)
        if not found.ok:
            return artifacts, frozenset(reused), [*notes, judge]
        digest = found.log
        if cached:
            reused.add(target.id)
        if ignored:
            notes.append((judged, ignored_finding(target.id, ignored)))
        ref = f"{image}@{digest}"
        sha_tag = f"sha-{opts.head_sha[:12]}"
        tags = await _tags(runner, opts, ref, [sha_tag])
        artifacts.append(
            Artifact(
                target=target.id,
                image=image,
                digest=digest,
                tags=tags,
                version=opts.versions.get(target.id),
                content_hash=opts.hashes.get(target.id),
            )
        )
        migration = await _migration_artifact(runner, target.id, image, opts)
        if isinstance(migration, tuple):
            return artifacts, frozenset(reused), [*notes, migration]
        artifacts += [migration] if migration is not None else []
    return artifacts, frozenset(reused), notes


async def _migration_artifact(
    runner: ContainerRunner, target: str, image: str, opts: ExecOptions
) -> Artifact | Judged | None:
    """Publica a imagem de migração do target (ADR 0037), sempre construída nesta execução e
    assinada como a da aplicação. Falhou: o julgamento do gate ``build`` (nada é promovido)."""
    build = opts.migrations.get(target)
    if build is None:
        return None
    job = opts.migration_job()
    version = job.version(target)
    name = migration_image(image)
    sha_tag = f"sha-{opts.head_sha[:12]}"
    auth = (opts.username, opts.token or "")
    pushed = await runner.publish_migration(build, version, f"{name}:{sha_tag}", auth)
    if not pushed.ok:
        return judge_migration(target, Enforcement.BLOCK, pushed, build.dockerfile(version))
    return Artifact(
        target=target,
        image=name,
        digest=pushed.log.split("@", 1)[1],
        tags=(sha_tag,),
        version=opts.versions.get(target),
        content_hash=opts.hashes.get(target),
        kind=ImageKind.MIGRATION,
    )


async def _image_digest(
    runner: ContainerRunner, target: Target, image: str, opts: ExecOptions
) -> tuple[RunResult, bool, str]:
    """Digest (no log) da imagem reaproveitada com prova; senão, build e push. O terceiro valor
    é o digest publicado para o hash que ficou de fora por falta de prova.

    Registry que não responde não é imagem ausente. Acesso negado segue para o build: o GHCR
    responde assim para um pacote que ainda não existe, e o push dirá se falta permissão.
    """
    auth = (opts.username, opts.token or "")
    content = opts.hashes.get(target.id)
    ignored = ""
    address = f"{image}:{cache_tag(content)}" if content else f"{image}:sha-{opts.head_sha[:12]}"
    if content:
        found = await find_reusable(runner, target.id, address, content, opts.cache_proof())
        if found.error is not None:
            return replace(found.error, ok=False, infra=True), False, ""
        if found.digest:
            return RunResult(True, 0, found.digest, 0), True, ""
        ignored = found.ignored
    pushed = await runner.publish_image(target.dockerfile, address, auth[0], auth[1])
    built = replace(pushed, log=pushed.log.split("@", 1)[1]) if pushed.ok else pushed
    # Build idêntico ao que já estava lá: nada ficou de fora.
    return built, False, "" if built.log == ignored else ignored


async def _tags(
    runner: ContainerRunner, opts: ExecOptions, ref: str, tags: Sequence[str]
) -> tuple[str, ...]:
    """Etiquetas extras no mesmo digest; as que falham ficam de fora."""
    auth = (opts.username, opts.token or "")
    done: list[str] = []
    for tag in tags:
        if (await runner.crane(["tag", ref, tag], ref, auth)).ok:
            done.append(tag)
    return tuple(done)


async def _images_or_build(
    runner: ContainerRunner,
    root: Path,
    waves: Sequence[Sequence[Target]],
    enforcement: Mapping[Gate, Enforcement],
    opts: ExecOptions,
) -> tuple[list[Artifact], frozenset[str], list[tuple[GateResult, Finding | None]]]:
    """Push confiável: publica (build + push). Demais eventos: só build, sem publicar."""
    if opts.publish:
        return await _images(runner, root, [t for w in waves for t in w], opts)
    build = enforcement.get(Gate.BUILD, Enforcement.OFF)
    return [], frozenset(), await build_waves(runner, root, waves, build, opts.migration_job())


def _idle(gate: Gate, root: Path, waves: Sequence[Sequence[Target]], opts: ExecOptions) -> bool:
    """Gate sem nada a fazer neste evento: o job termina sem subir o Dagger."""
    if gate is Gate.SIGNATURE:
        return not opts.verify
    if gate is Gate.TEST:
        return not any(waves)
    if gate is Gate.BUILD:
        return not any((root / t.dockerfile).is_file() for wave in waves for t in wave)
    return False


async def _one_gate(
    runner: ContainerRunner,
    root: Path,
    waves: Sequence[Sequence[Target]],
    enforcement: Mapping[Gate, Enforcement],
    opts: ExecOptions,
) -> ExecOutcome:
    """Só o gate ``opts.only``. Quem decide se ele roda é o workflow (ADR 0032): o ``build`` que
    publica só começa depois de os outros gates passarem."""
    gate, seen = opts.only, list[Evidence]()
    level = enforcement.get(gate, Enforcement.OFF) if gate is not None else Enforcement.OFF
    judged: list[Judged] = []
    artifacts: list[Artifact] = []
    reused = frozenset[str]()
    started = time.monotonic()
    if gate is not None and gate in GATE_RECIPES:
        judged = await _repo_gates(runner, {gate: level}, seen)
    elif gate is Gate.TEST:
        judged = await _waves(runner, waves, level, seen) if level is not Enforcement.OFF else []
    elif gate is Gate.BUILD:
        artifacts, reused, judged = await _images_or_build(runner, root, waves, enforcement, opts)
    elif gate is Gate.SIGNATURE:
        judged = (await run_signature(runner, opts.signature_job(level)))[1]
    elapsed = round(time.monotonic() - started, 1)
    gates = tuple(
        g if g.seconds is not None else g.model_copy(update={"seconds": elapsed}) for g, _ in judged
    )
    findings = tuple(f for _, f in judged if f is not None)
    return ExecOutcome(gates, findings, tuple(artifacts), reused, tuple(seen))


async def _run(
    root: Path,
    waves: Sequence[Sequence[Target]],
    enforcement: Mapping[Gate, Enforcement],
    opts: ExecOptions,
) -> ExecOutcome:
    if opts.only is not None:
        if _idle(opts.only, root, waves, opts):
            level = enforcement.get(opts.only, Enforcement.OFF)
            skipped = CheckStatus.SKIPPED_NOT_APPLICABLE
            idle = GateResult(gate=opts.only, enforcement=level, status=skipped)
            return ExecOutcome((idle,) if opts.only is Gate.SIGNATURE else (), (), ())
        async with session(root, opts.scan_paths) as runner:
            return await _one_gate(runner, root, waves, enforcement, opts)
    async with session(root, opts.scan_paths) as runner:
        judged = await _repo_gates(runner, enforcement)
        config = await validate_overlays(runner, opts.overlays)
        test_enforcement = enforcement.get(Gate.TEST, Enforcement.OFF)
        if test_enforcement is not Enforcement.OFF:
            judged += await _waves(runner, waves, test_enforcement)
        failed = bool(config) or any(
            f is not None and f.severity is Severity.BLOCK for _, f in judged
        )
        artifacts, reused, built = (
            ([], frozenset[str](), [])
            if failed
            else await _images_or_build(runner, root, waves, enforcement, opts)
        )
        judged += built
        job = opts.signature_job(enforcement.get(Gate.SIGNATURE, Enforcement.OFF))
        judged += (await run_signature(runner, job))[1]
    findings = (*config, *(f for _, f in judged if f is not None))
    return ExecOutcome(tuple(g for g, _ in judged), findings, tuple(artifacts), reused)


async def _config(root: Path, overlays: Sequence[str], scan: Sequence[str]) -> list[Finding]:
    async with session(root, scan) as runner:
        return await validate_overlays(runner, overlays)


def validate_config(root: Path, overlays: Sequence[str], scan: Sequence[str]) -> list[Finding]:
    """CFG010 dos overlays, no job ``politica`` (ADR 0032). Sem overlay, nem abre o Dagger."""
    if not overlays:
        return []
    try:
        return asyncio.run(_config(root, overlays, scan))
    except ContainerInfraError as exc:
        return [infra_finding("validação dos overlays", str(exc))]


def execute_plan(
    root: Path,
    waves: Sequence[Sequence[Target]],
    enforcement: Mapping[Gate, Enforcement],
    opts: ExecOptions,
) -> ExecOutcome:
    """Executa gates e alvos selecionados em contêiner; publica imagens se pedido.

    Dagger fora do ar vira INF001: o relatório sai mesmo assim, com código 4.
    """
    try:
        return asyncio.run(_run(root, waves, enforcement, opts))
    except ContainerInfraError as exc:
        return ExecOutcome((), (infra_finding("execução em contêiner", str(exc)),), ())
