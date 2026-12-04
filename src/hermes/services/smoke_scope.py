"""Quais targets o smoke testa depois de uma promoção (ADR 0010).

São os que o commit mudou no ambiente e os de promoções anteriores que esta execução levaria adiante
sem que o smoke deles tenha terminado (execução que falhou, foi cancelada ou ainda roda). Os demais
targets do ambiente ficam de fora: se estiverem instáveis, não são revertidos nem param ninguém.

Dependentes não entram: o grafo é de código, e o dependente que tem imagem é reconstruído e
promovido junto.
"""

from collections.abc import Callable, Collection
from dataclasses import dataclass

from hermes.adapters.github_prs import PullRequests
from hermes.adapters.worktree import FileTree
from hermes.domain.hotfix import is_hotfix_commit
from hermes.domain.promotion import OVERLAY_ROOT, EnvSpec, overlay_path
from hermes.domain.rollback import is_promotion_commit, is_rollback_commit, rollback_branch
from hermes.services.main_state import MainState
from hermes.services.open_prs import open_family
from hermes.services.overlays import digests_in

__all__ = ["SmokeScope", "held_targets", "smoke_scope"]

_LOOKBACK = 20
Delivered = Callable[[str], bool]
"""A execução de entrega do commit terminou bem?"""


@dataclass(frozen=True)
class SmokeScope:
    """``tested``: se falhar, volta. ``restored``: um rollback já os trouxe de volta; se falharem,
    só não seguem (nada de rollback em cascata)."""

    tested: frozenset[str]
    restored: frozenset[str] = frozenset()


def smoke_scope(
    tree: FileTree,
    state: MainState | None,
    env: EnvSpec,
    nxt: EnvSpec | None,
    touched: Collection[str],
    delivered: Delivered | None,
) -> SmokeScope:
    """Targets a testar no ambiente depois do commit avaliado."""
    changed = frozenset(touched)
    if state is None or nxt is None or delivered is None:
        return SmokeScope(changed)
    there = digests_in(tree, nxt.name)
    carried = {t for t, d in digests_in(tree, env.name).items() if there.get(t) != d} - changed
    unproven = {t for t in carried if not _proven(state, env.name, t, delivered)}
    restored = {t for t in unproven if is_rollback_commit(_subject(state, env.name, t))}
    return SmokeScope(changed | (unproven - restored), frozenset(restored))


def _entered(state: MainState, env: str, target: str) -> str | None:
    """Commit, até o desta execução, que pôs o estado atual do target no ambiente."""
    return state.repo.last_change(state.sha, overlay_path(target, env))


def _subject(state: MainState, env: str, target: str) -> str:
    commit = _entered(state, env, target)
    return state.repo.subject(commit) if commit is not None else ""


def _proven(state: MainState, env: str, target: str, delivered: Delivered) -> bool:
    """Alguma promoção do ambiente, desde que o target entrou, terminou a entrega? Ela testou o que
    entrou com ela e o que tinha ficado para trás."""
    entered = _entered(state, env, target)
    if entered is None:
        return False
    spec = f":(glob){OVERLAY_ROOT}/*/overlays/{env}/**"
    commits = [entered, *reversed(state.repo.changes(f"{entered}..{state.sha}", spec))]
    return any(_is_promotion(state.repo.subject(c)) and delivered(c) for c in commits[:_LOOKBACK])


def _is_promotion(subject: str) -> bool:
    return is_promotion_commit(subject) or is_hotfix_commit(subject)


def held_targets(prs: PullRequests, env: str) -> dict[str, str]:
    """Targets com rollback aberto no ambiente: não seguem para o próximo até alguém decidir."""
    found = open_family(prs, rollback_branch(env, ""))
    return {t: f"rollback aberto em {env} (PR #{p.number})" for p in found for t in p.targets}
