"""Merge de uma liberação da quarentena: retoma o target no ambiente liberado (ADR 0028).

No primeiro ambiente, o plano do próprio push já inclui o target. Nos demais, o digest está no
ambiente de origem e a promoção (ou a candidata) é aberta aqui. Não libera nada por conta própria:
os digests vêm da branch padrão e a quarentena em vigor é conferida de novo.
"""

from collections.abc import Sequence
from dataclasses import replace

from hermes.adapters.github_prs import PullRequests
from hermes.adapters.worktree import FileTree
from hermes.adapters.yaml_loader import ContractError, parse_contract
from hermes.contracts.quarantine import QuarantineRelease
from hermes.domain.promotion import EnvSpec
from hermes.domain.quarantine import RELEASES_PREFIX
from hermes.services.candidate import ReleaseContext, Tagger, open_candidate
from hermes.services.overlays import digests_in, origins_in
from hermes.services.promotion_pr import Move, open_promotion

__all__ = ["resume_released"]


def _released(tree: FileTree, changed: Sequence[str]) -> dict[str, list[str]]:
    """Ambiente -> targets das liberações que o commit trouxe."""
    found: dict[str, list[str]] = {}
    for path in (p for p in changed if p.startswith(RELEASES_PREFIX)):
        try:
            item = parse_contract(tree.read(path) or "", path, QuarantineRelease)
        except ContractError:
            continue
        found.setdefault(item.ambiente, []).append(item.alvo)
    return found


def resume_released(
    prs: PullRequests,
    tree: FileTree,
    ctx: ReleaseContext,
    envs: Sequence[EnvSpec],
    changed: Sequence[str],
    tagger: Tagger | None = None,
) -> list[str]:
    """Abre a promoção dos targets liberados; vazio se o commit não liberou nada fora do primeiro
    ambiente."""
    lines: list[str] = []
    released = _released(tree, changed)
    for env in (e for e in envs if e.name in released):
        source = next((e for e in envs if e.name == env.promotes_from), None)
        if source is None:
            continue
        targets = tuple(sorted(released[env.name]))
        lines.append(f"liberação da quarentena em {env.name}: retomando {', '.join(targets)}")
        only = replace(ctx, targets=targets)
        if not env.production:
            lines += _promotion(prs, tree, only, source, env)
        elif env.name in ctx.paused:
            lines.append(f"ambiente {env.name} congelado (entrega.pausar): sem candidata")
        else:
            lines += open_candidate(prs, tree, only, source, env, tagger)
    return lines


def _promotion(
    prs: PullRequests, tree: FileTree, ctx: ReleaseContext, source: EnvSpec, env: EnvSpec
) -> list[str]:
    available = digests_in(tree, source.name)
    origins = origins_in(tree, source.name, available)
    move = Move(env, available, f"promoção de {source.name}", origins, source.name)
    return open_promotion(prs, tree, ctx, move)
