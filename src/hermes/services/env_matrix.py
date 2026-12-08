"""``hermes ambientes``: o que roda em cada ambiente e o que espera alguém (Fase C).

Lê só a branch padrão (overlays e ``hermes-origem.yaml``) e, se houver token, os PRs abertos do
Hermes. É a mesma conta do comentário de caminho e da matriz do portal.
"""

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from hermes.adapters.worktree import FileTree
from hermes.domain.branding import cell, table
from hermes.domain.promotion import EnvSpec, promotion_branch
from hermes.domain.release import candidate_branch
from hermes.domain.trail import StageKind, stages, waiting_text
from hermes.services.overlays import digests_in, origins_in

__all__ = ["EnvMatrix", "env_matrix", "matrix_doc", "matrix_text"]

OpenFamilies = Callable[[str], int | None]
"""Número do PR aberto de uma família de branch (``None`` = nenhum)."""


@dataclass(frozen=True)
class Slot:
    """Um target num ambiente: versão (se há origem) e digest."""

    digest: str
    version: str | None


@dataclass(frozen=True)
class EnvMatrix:
    envs: tuple[str, ...]
    """Ambientes na ordem do ciclo."""
    slots: Mapping[str, Mapping[str, Slot]]
    """Target -> ambiente -> o que roda lá."""
    waiting: tuple[tuple[str, int, str], ...]
    """(etapa, PR, o que espera) de cada etapa com PR aberto."""


def env_matrix(
    tree: FileTree, envs: Sequence[EnvSpec], families: OpenFamilies | None = None
) -> EnvMatrix:
    """A matriz de targets por ambiente; ``families`` (PRs abertos) é opcional."""
    path = stages(envs)
    order = tuple(s.env.name for s in path if s.kind is StageKind.ENV and s.env is not None)
    slots: dict[str, dict[str, Slot]] = {}
    for env in order:
        digests = digests_in(tree, env)
        origins = origins_in(tree, env, digests)
        for target, ref in digests.items():
            origin = origins.get(target)
            version = origin.version if origin else None
            slots.setdefault(target, {})[env] = Slot(ref.digest, version)
    waiting: list[tuple[str, int, str]] = []
    for stage in path:
        if stage.env is None or families is None:
            continue
        family = (
            candidate_branch(stage.env.name, "")
            if stage.kind is StageKind.CANDIDATE
            else promotion_branch(stage.env.name, "")
        )
        number = families(family)
        if number is not None:
            label = (
                f"candidata para {stage.env.name}"
                if stage.kind is StageKind.CANDIDATE
                else stage.env.name
            )
            waiting.append((label, number, waiting_text(stage, number)))
    return EnvMatrix(order, {t: slots[t] for t in sorted(slots)}, tuple(waiting))


def _slot(slot: Slot | None) -> str:
    if slot is None:
        return "—"
    short = slot.digest.removeprefix("sha256:")[:12]
    return f"{cell(slot.version)} · `{short}`" if slot.version else f"`{short}`"


def matrix_text(matrix: EnvMatrix) -> str:
    """Tabela para o terminal (Markdown) e o que espera alguém."""
    if not matrix.envs:
        return "nenhum ambiente no ciclo (ciclo.ambientes do hermes.yml)\n"
    rows = [
        [f"`{t}`", *(_slot(by_env.get(e)) for e in matrix.envs)]
        for t, by_env in matrix.slots.items()
    ]
    parts = [table(["Target", *matrix.envs], rows) if rows else "nenhuma imagem nos ambientes"]
    if matrix.waiting:
        lines = "\n".join(f"- **{label}**: {text}" for label, _, text in matrix.waiting)
        parts.append(f"Esperando alguém:\n\n{lines}")
    else:
        parts.append("Nada esperando aprovação ou merge.")
    return "\n\n".join(parts) + "\n"


def matrix_doc(matrix: EnvMatrix) -> dict[str, Any]:
    """A mesma matriz em JSON (para scripts e para o portal)."""
    return {
        "ambientes": list(matrix.envs),
        "alvos": {
            t: {e: {"versao": s.version, "digest": s.digest} for e, s in by_env.items()}
            for t, by_env in matrix.slots.items()
        },
        "esperando": [
            {"etapa": label, "pr": number, "o_que": text} for label, number, text in matrix.waiting
        ],
    }
