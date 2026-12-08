"""Etiquetas no registry no mesmo digest (``crane tag``): candidata e liberação.

Só rótulo: o deploy segue por digest. Falha ao etiquetar não desfaz a candidata nem a
liberação; vira linha nas ações do relatório. Etiqueta já existente em outro digest não é
movida: vira aviso (``vX.Y.Z`` aponta sempre para a mesma imagem). A exceção é ``rc.<N>`` de uma
candidata que ainda não entrou na main: a que substitui a anterior leva a etiqueta. Registry que
não responde não é etiqueta inexistente: nada é gravado.
"""

import asyncio
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

from hermes.adapters.containers import ContainerInfraError, ContainerRunner, RunResult, session
from hermes.domain.overlay_images import ImageRef
from hermes.domain.registry import TagState, tag_status
from hermes.domain.release import Candidate, candidate_path, rc_tag_args, rc_tags

__all__ = ["ImageTag", "tag_candidate", "tag_images"]


@dataclass(frozen=True)
class ImageTag:
    """Etiqueta a gravar: alvo, imagem, digest e a etiqueta."""

    target: str
    image: str
    digest: str
    tag: str
    movable: bool = False
    """Candidata ainda não aceita: a etiqueta pode acompanhar a que a substitui."""


def _line(item: ImageTag, result: RunResult) -> str:
    if result.ok:
        return f"{item.tag} gravada em {item.target}"
    last = (result.log.strip().splitlines() or ["sem log"])[-1]
    return f"✗ {item.tag} não gravada em {item.target}: {last}"


def _moved(item: ImageTag, existing: str) -> str:
    return (
        f"⚠ {item.tag} não regravada em {item.target}: já aponta para {existing[:19]}…, "
        f"não para {item.digest[:19]}…. Etiquetas não são movidas; gere uma versão nova."
    )


async def _tag_one(runner: ContainerRunner, item: ImageTag, auth: tuple[str, str] | None) -> str:
    address = f"{item.image}:{item.tag}"
    result = await runner.crane(["digest", address], address, auth)
    found = tag_status(result.ok, result.log)
    if found.state in (TagState.ERROR, TagState.DENIED):
        last = (result.log.strip().splitlines() or ["sem log"])[-1]
        return f"✗ {item.tag} não gravada em {item.target}: o registry não respondeu ({last})"
    if found.digest == item.digest:
        return f"{item.tag} já estava em {item.target}"
    if found.state is TagState.FOUND and not item.movable:
        return _moved(item, found.digest)
    return _line(
        item, await runner.crane(rc_tag_args(item.image, item.digest, item.tag), item.image, auth)
    )


async def _tag(root: Path, items: Sequence[ImageTag], auth: tuple[str, str] | None) -> list[str]:
    async with session(root) as runner:
        return list(await asyncio.gather(*(_tag_one(runner, i, auth) for i in items)))


def tag_images(root: Path, items: Sequence[ImageTag], auth: tuple[str, str] | None) -> list[str]:
    """Grava cada etiqueta no digest; uma linha por etiqueta."""
    if not items:
        return []
    try:
        return asyncio.run(_tag(root, items, auth))
    except ContainerInfraError as exc:
        names = ", ".join(dict.fromkeys(i.tag for i in items))
        return [f"✗ {names} não gravada: {str(exc).splitlines()[0]}"]


def _images(ref: ImageRef) -> list[tuple[str, str]]:
    """A imagem da aplicação e, se houver, a de migração (ADR 0037): as duas ganham a etiqueta."""
    return [(ref.image, ref.digest), *([ref.migration] if ref.migration else [])]


def tag_candidate(
    root: Path,
    candidate: Candidate,
    auth: tuple[str, str] | None,
    on_main: Callable[[str], bool],
) -> list[str]:
    """``rc.<N>`` e ``vX.Y.Z-rc.<N>`` no digest de cada alvo da candidata.

    ``on_main``: o arquivo está na branch padrão agora? Manifesto na main = candidata aceita, e
    a etiqueta dela não se move mais.
    """
    movable = not on_main(candidate_path(candidate.number))
    items = [
        ImageTag(target, image, digest, tag, movable)
        for target, ref in sorted(candidate.digests.items())
        for image, digest in _images(ref)
        for tag in rc_tags(candidate.number, candidate.versions.get(target))
    ]
    return tag_images(root, items, auth)
