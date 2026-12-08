"""Cache por conteúdo da main: só reaproveita imagem que ela comprovadamente construiu (ADR 0029).

A etiqueta ``hash-<40>`` é previsível e quem escreve no registry pode gravá-la: ela só sugere um
digest, nunca prova nada.

- Assinatura ligada: o digest precisa de uma assinatura da main (identidade estrita, ADR 0027)
  que diga o target e o hash de conteúdo.
- Assinatura desligada: só vale digest que o git da main registra (overlay e
  ``hermes-origem.yaml`` de algum ambiente) para o mesmo target, imagem e hash. A etiqueta nem é
  consultada.
- Assinatura que não bloqueia (``warn``/``observe``): vale também o registro do git. Sem isso, um
  repositório que não consegue assinar reconstruiria (e promoveria) a cada push.

Sem prova, a imagem é reconstruída.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace

from hermes.adapters.containers import ContainerRunner, CosignAccess, RunResult
from hermes.adapters.worktree import FileTree
from hermes.adapters.yaml_loader import ContractError
from hermes.domain.findings import Finding, FindingClass, Severity
from hermes.domain.levels import Enforcement
from hermes.domain.promotion import ORIGIN_FILE, Origin, parse_overlay_path
from hermes.domain.registry import TagState, is_registry_failure, tag_status
from hermes.domain.signature import ImageBinding, SignerIdentity, verify_args
from hermes.services.overlays import digests_in, origins_in

__all__ = ["CacheHit", "CacheProof", "find_reusable", "ignored_finding", "recorded_digests"]


@dataclass(frozen=True)
class CacheProof:
    """Quem pode ter assinado, com que credencial conferir e o que o git da main registra."""

    identity: SignerIdentity | None
    access: CosignAccess
    enforcement: Enforcement
    recorded: Mapping[str, tuple[str, ...]] = field(default_factory=dict)

    @property
    def signed(self) -> bool:
        """A prova é a assinatura."""
        return self.enforcement is not Enforcement.OFF

    def in_git(self, target: str) -> tuple[str, ...]:
        """Digests que o git prova sozinho (nenhum, se a assinatura é exigida)."""
        strict = self.enforcement is Enforcement.BLOCK
        return () if strict else self.recorded.get(target, ())


@dataclass(frozen=True)
class CacheHit:
    """Digest com prova (vazio: reconstruir), o que foi ignorado e a falha de infraestrutura."""

    digest: str = ""
    ignored: str = ""
    error: RunResult | None = None


def _env_order(envs: set[str]) -> list[str]:
    """Ambientes em ordem estável; ``dev`` primeiro, para não gerar promoção à toa."""
    return sorted(envs, key=lambda e: (e != "dev", e))


def recorded_digests(tree: FileTree, hashes: Mapping[str, str]) -> dict[str, tuple[str, ...]]:
    """Alvo -> digests dos ambientes cuja origem registra o hash de conteúdo atual do alvo.

    O registro só conta inteiro: a origem bate com a imagem e o digest do overlay ao lado."""
    files = tree.list_files()
    envs = {p[1] for f in files if f.endswith("/" + ORIGIN_FILE) and (p := parse_overlay_path(f))}
    found: dict[str, list[str]] = {}
    for env in _env_order(envs):
        for target, origin in _origins(tree, env).items():
            wanted = hashes.get(target)
            if wanted and origin.content_hash == wanted:
                found.setdefault(target, []).append(origin.digest)
    return {t: tuple(dict.fromkeys(d)) for t, d in found.items()}


def _origins(tree: FileTree, env: str) -> dict[str, Origin]:
    try:
        digests = digests_in(tree, env)
        origins = origins_in(tree, env, digests)
    except (ContractError, AttributeError, KeyError, TypeError, ValueError):
        return {}  # arquivo ilegível não prova nada
    return {
        t: o for t, o in origins.items() if o.target == t and digests[t][:2] == (o.image, o.digest)
    }


def ignored_finding(target: str, digest: str) -> Finding:
    """CAC001: havia imagem publicada para o hash, mas sem prova; foi reconstruída."""
    return Finding(
        "CAC001",
        Severity.INFO,
        FindingClass.VALIDATION,
        f"{target}: a imagem {digest[:19]}… publicada para este conteúdo não tem prova de que a "
        "main a construiu; foi reconstruída.",
        "Esperado uma vez por target ao atualizar o engine. Se repetir em outro conteúdo, "
        "confira quem publicou a etiqueta hash- no registry.",
        target,
        waivable=False,
    )


async def _signed(
    runner: ContainerRunner, ref: str, binding: ImageBinding, proof: CacheProof
) -> RunResult:
    if proof.identity is None:
        return RunResult(False, -1, "sem identidade de assinatura", 0)
    args = verify_args(ref, proof.identity, binding=binding)
    result = await runner.cosign(args, ref, proof.access)
    if not result.ok and is_registry_failure(result.log):
        return replace(result, infra=True)
    return result


async def _published(
    runner: ContainerRunner, address: str, proof: CacheProof
) -> tuple[str, RunResult | None]:
    """Digest do endereço (vazio se não existe) ou a falha do registry."""
    result = await runner.crane(["digest", address], address, proof.access.auth)
    found = tag_status(result.ok, result.log)
    return found.digest, result if found.state is TagState.ERROR else None


async def find_reusable(
    runner: ContainerRunner, target: str, address: str, content_hash: str, proof: CacheProof
) -> CacheHit:
    """Imagem reaproveitável para o conteúdo: ``address`` é ``<imagem>:hash-<40>``."""
    image = address.rsplit(":", 1)[0]
    ignored = ""
    if proof.signed:
        tagged, error = await _published(runner, address, proof)
        if error is not None:
            return CacheHit(error=error)
        binding = ImageBinding(target, content_hash)
        candidates = [tagged, *proof.recorded.get(target, ())]
        hit = await _first_signed(runner, image, candidates, binding, proof)
        if hit.digest or hit.error is not None:
            return hit
        ignored = tagged
    for digest in proof.in_git(target):
        existing, error = await _published(runner, f"{image}@{digest}", proof)
        if error is not None:
            return CacheHit(error=error)
        if existing == digest:
            return CacheHit(digest)
    return CacheHit(ignored=ignored)


async def _first_signed(
    runner: ContainerRunner,
    image: str,
    digests: Sequence[str],
    binding: ImageBinding,
    proof: CacheProof,
) -> CacheHit:
    for digest in dict.fromkeys(d for d in digests if d):
        result = await _signed(runner, f"{image}@{digest}", binding, proof)
        if result.infra:
            return CacheHit(error=result)
        if result.ok:
            return CacheHit(digest)
    return CacheHit()
