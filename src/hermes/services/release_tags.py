"""Etiquetas no registry no mesmo digest (``crane tag``): candidata e liberação.

Só rótulo: o deploy segue por digest. Falha ao etiquetar não desfaz a candidata nem a
liberação; vira linha nas ações do relatório. Etiqueta já existente em outro digest não é
movida: vira aviso (``vX.Y.Z`` aponta sempre para a mesma imagem).
"""

import asyncio
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from hermes.adapters.containers import ContainerRunner, RunResult, session
from hermes.domain.release import (
    Candidate,
    existing_tag_digest,
    rc_tag_args,
    rc_tags,
    tag_conflict,
)

__all__ = ["ImageTag", "tag_candidate", "tag_images"]


@dataclass(frozen=True)
class ImageTag:
    """Etiqueta a gravar: alvo, imagem, digest e a etiqueta."""

    target: str
    image: str
    digest: str
    tag: str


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
    found = await runner.crane(["digest", address], address, auth)
    existing = existing_tag_digest(found.log) if found.ok else ""
    if tag_conflict(existing, item.digest):
        return _moved(item, existing)
    if existing:
        return f"{item.tag} já estava em {item.target}"
    return _line(
        item, await runner.crane(rc_tag_args(item.image, item.digest, item.tag), item.image, auth)
    )


async def _tag(root: Path, items: Sequence[ImageTag], auth: tuple[str, str] | None) -> list[str]:
    async with session(root) as runner:
        return list(await asyncio.gather(*(_tag_one(runner, i, auth) for i in items)))


def tag_images(root: Path, items: Sequence[ImageTag], auth: tuple[str, str] | None) -> list[str]:
    """Grava cada etiqueta no digest; uma linha por etiqueta."""
    return asyncio.run(_tag(root, items, auth)) if items else []


def tag_candidate(root: Path, candidate: Candidate, auth: tuple[str, str] | None) -> list[str]:
    """``rc.<N>`` e ``vX.Y.Z-rc.<N>`` no digest de cada alvo da candidata."""
    items = [
        ImageTag(target, image, digest, tag)
        for target, (image, digest) in sorted(candidate.digests.items())
        for tag in rc_tags(candidate.number, candidate.versions.get(target))
    ]
    return tag_images(root, items, auth)
