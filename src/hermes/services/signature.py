"""Gate ``signature``: assina as imagens publicadas e verifica as que entram num ambiente.

- Push confiável: cada imagem publicada é assinada (cosign keyless) pelo ``hermes assinar``, num
  job só para isso. Sem assinatura, com o gate bloqueante, a imagem não vira artefato e não é
  promovida.
- PR que muda overlay: cada digest novo precisa de assinatura do workflow do engine para
  este repositório. Com o gate bloqueante, falta de assinatura reprova o PR.
"""

import asyncio
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field

from hermes.adapters.containers import ContainerRunner, CosignAccess, RunResult
from hermes.adapters.yaml_loader import load_yaml
from hermes.contracts.report import Artifact, GateResult, ImageKind
from hermes.domain.findings import Finding, FindingClass
from hermes.domain.levels import Enforcement, Gate
from hermes.domain.logs import summarize_log
from hermes.domain.overlay_images import entry_image
from hermes.domain.promotion import parse_overlay_path
from hermes.domain.signature import ImageBinding, SignerIdentity, sign_args, verify_args
from hermes.domain.status import CheckStatus
from hermes.services.infra import infra_judged

__all__ = ["SignatureJob", "promoted_refs", "run_signature"]

Judged = tuple[GateResult, Finding | None]

_NO_OIDC = (
    "Sem OIDC: o caller precisa de `permissions: id-token: write` (rode hermes init de novo "
    "ou copie o caller atualizado)."
)

_NO_IDENTITY = (
    "identidade de assinatura desconhecida: falta engine.repo do hermes-org.yml (ou, sem org, a "
    "variable HERMES_ENGINE_REPO)"
)

_REUSED = (
    "Imagem reaproveitada nunca é assinada de novo: sem a assinatura da main com o hash de "
    "conteúdo, reconstrua (reexecute o job do plano)."
)

_UNSIGNED = (
    "Só imagem construída e assinada pelo Hermes (push na main) pode ser promovida; "
    "promova a partir de um build novo."
)


@dataclass(frozen=True)
class SignatureJob:
    """O que assinar (artefatos recém-publicados) e o que verificar (overlays alterados)."""

    identity: SignerIdentity | None
    access: CosignAccess
    enforcement: Enforcement
    artifacts: tuple[Artifact, ...] = ()
    verify: tuple[tuple[str, str], ...] = ()  # (alvo, imagem@digest)
    lines: Mapping[str, str] = field(default_factory=dict)
    """Digest -> linha de manutenção que o registro de hotfix diz que o construiu (ADR 0026)."""
    registry: str | None = None
    """Registry da org: a credencial só vai para ele (a imagem de um PR pode ser de qualquer um)."""
    reused: frozenset[str] = frozenset()
    """Alvos que vieram do cache: a assinatura da main é conferida, nunca refeita."""


def promoted_refs(
    changed: Sequence[str], read: Callable[[str], str | None]
) -> list[tuple[str, str]]:
    """(alvo, imagem@digest) de cada overlay alterado que aponta para um digest."""
    refs: list[tuple[str, str]] = []
    for path in sorted(changed):
        parsed = parse_overlay_path(path)
        if parsed is None or not path.endswith("kustomization.yaml"):
            continue
        doc = load_yaml(read(path) or "", path) or {}
        refs += [
            (parsed[0], f"{entry_image(image)}@{image['digest']}")
            for image in doc.get("images", [])
            if image.get("digest")
        ]
    return sorted(set(refs))


def _judge(job: SignatureJob, target: str, result: RunResult, rule: str, what: str) -> Judged:
    ok = result.ok
    if result.infra:
        doing = f"{what} do target {target}"
        return infra_judged(Gate.SIGNATURE, job.enforcement, doing, result.log, target)
    gate = GateResult(
        gate=Gate.SIGNATURE,
        target=target,
        enforcement=job.enforcement,
        status=CheckStatus.PASSED if ok else CheckStatus.FAILED,
    )
    if ok:
        return gate, None
    severity = job.enforcement.severity
    hint = _NO_OIDC if job.access.oidc is None and rule == "SIG001" else _UNSIGNED
    if rule == "SIG001" and target in job.reused:
        hint = _REUSED
    message = f"{what} do target {target} falhou (o comando terminou com erro):\n"
    detail = message + summarize_log(result.log)
    finding = Finding(rule, severity, FindingClass.VALIDATION, detail, hint, target, waivable=False)
    return gate, finding


def _binding(artifact: Artifact) -> ImageBinding | None:
    """Target e hash de conteúdo que a assinatura carrega (ADR 0029)."""
    content = artifact.content_hash
    return ImageBinding(artifact.target, content) if content else None


def _what(artifact: Artifact) -> str:
    if artifact.kind is ImageKind.MIGRATION:
        return "assinatura da imagem de migração"
    return "assinatura da imagem"


async def _sign(
    runner: ContainerRunner, job: SignatureJob, identity: SignerIdentity
) -> tuple[list[Artifact], list[Judged]]:
    async def sign(artifact: Artifact) -> RunResult:
        ref, binding = f"{artifact.image}@{artifact.digest}", _binding(artifact)
        # A imagem de migração é sempre construída nesta execução (ADR 0037): assina sempre.
        if artifact.kind is ImageKind.MIGRATION or artifact.target not in job.reused:
            return await runner.cosign(sign_args(ref, identity, binding), ref, job.access)
        if binding is None:
            return RunResult(False, -1, "imagem reaproveitada sem hash de conteúdo", 0)
        args = verify_args(ref, identity, binding=binding)
        return await runner.cosign(args, ref, job.access)

    results = await asyncio.gather(*(sign(a) for a in job.artifacts))
    judged = [
        _judge(job, a.target, r, "SIG001", _what(a))
        for a, r in zip(job.artifacts, results, strict=True)
    ]
    kept = [
        a.model_copy(update={"signed": r.ok})
        for a, r in zip(job.artifacts, results, strict=True)
        if r.ok or job.enforcement is not Enforcement.BLOCK
    ]
    return kept, judged


async def _verify(
    runner: ContainerRunner, job: SignatureJob, identity: SignerIdentity
) -> list[Judged]:

    async def check(ref: str) -> RunResult:
        ours = job.registry is None or ref.startswith(job.registry.rstrip("/") + "/")
        access = job.access if ours else CosignAccess()
        found = await runner.cosign(verify_args(ref, identity), ref, access)
        line = job.lines.get(ref.partition("@")[2])
        if found.ok or line is None:
            return found
        return await runner.cosign(verify_args(ref, identity, line), ref, access)

    results = await asyncio.gather(*(check(ref) for _, ref in job.verify))
    return [
        _judge(job, target, r, "SIG002", f"verificação da assinatura de {ref.split('@')[0]}")
        for (target, ref), r in zip(job.verify, results, strict=True)
    ]


def _skipped(job: SignatureJob) -> list[Judged]:
    status = CheckStatus.SKIPPED_NOT_APPLICABLE
    return [(GateResult(gate=Gate.SIGNATURE, enforcement=job.enforcement, status=status), None)]


def _no_identity(job: SignatureJob) -> list[Judged]:
    """Assinatura exigida sem saber quem assina não é "não aplicável": falha cada alvo."""
    result = RunResult(False, -1, _NO_IDENTITY, 0)
    signing = [_judge(job, a.target, result, "SIG001", "assinatura") for a in job.artifacts]
    checking = [
        _judge(job, target, result, "SIG002", f"verificação de {ref.split('@')[0]}")
        for target, ref in job.verify
    ]
    return signing + checking


async def run_signature(
    runner: ContainerRunner, job: SignatureJob
) -> tuple[list[Artifact], list[Judged]]:
    """Assina e verifica; retorna os artefatos que seguem (marcados ``signed``) e os gates."""
    if job.enforcement is Enforcement.OFF:
        return list(job.artifacts), []
    identity = job.identity
    if not (job.artifacts or job.verify):
        return list(job.artifacts), _skipped(job)
    if identity is None:
        kept = [] if job.enforcement is Enforcement.BLOCK else list(job.artifacts)
        return kept, _no_identity(job)
    kept, judged = await _sign(runner, job, identity) if job.artifacts else ([], [])
    judged += await _verify(runner, job, identity) if job.verify else []
    return kept, judged
