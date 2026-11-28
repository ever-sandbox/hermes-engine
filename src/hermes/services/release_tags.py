"""Etiquetas no registry no mesmo digest (``crane tag``): candidata e liberação.

Só rótulo: o deploy segue por digest. Falha ao etiquetar não desfaz a candidata nem a
liberação; vira linha nas ações do relatório.
"""

import asyncio
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from hermes.adapters.containers import RunResult, session
from hermes.domain.release import Candidate, rc_tag_args, rc_tags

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


async def _tag(root: Path, items: Sequence[ImageTag], auth: tuple[str, str] | None) -> list[str]:
    async with session(root) as runner:
        results = await asyncio.gather(
            *(runner.crane(rc_tag_args(i.image, i.digest, i.tag), i.image, auth) for i in items)
        )
    return [_line(i, r) for i, r in zip(items, results, strict=True)]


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
