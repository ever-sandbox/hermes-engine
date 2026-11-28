"""Etiqueta ``rc.<N>`` no registry para as imagens da candidata (ADR 0012).

Só rótulo: o deploy segue por digest. Falha ao etiquetar não desfaz a candidata; vira linha no
relatório para quem acompanha.
"""

import asyncio
from pathlib import Path

from hermes.adapters.containers import RunResult, session
from hermes.domain.release import Candidate, rc_tag, rc_tag_args

__all__ = ["tag_candidate"]


def _line(candidate: Candidate, target: str, result: RunResult) -> str:
    tag = rc_tag(candidate.number)
    if result.ok:
        return f"{tag} gravada em {target}"
    last = (result.log.strip().splitlines() or ["sem log"])[-1]
    return f"✗ {tag} não gravada em {target}: {last}"


async def _tag(root: Path, candidate: Candidate, auth: tuple[str, str] | None) -> list[str]:
    targets = sorted(candidate.digests)
    async with session(root) as runner:
        results = await asyncio.gather(
            *(
                runner.crane(
                    rc_tag_args(*candidate.digests[t], candidate.number),
                    candidate.digests[t][0],
                    auth,
                )
                for t in targets
            )
        )
    return [_line(candidate, t, r) for t, r in zip(targets, results, strict=True)]


def tag_candidate(root: Path, candidate: Candidate, auth: tuple[str, str] | None) -> list[str]:
    """Grava ``rc.<N>`` no digest de cada alvo da candidata; uma linha por alvo."""
    if not candidate.digests:
        return []
    return asyncio.run(_tag(root, candidate, auth))
