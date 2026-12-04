"""Etapas da entrega que uma execução anterior não terminou (ADR 0028).

O merge de uma promoção ou de uma candidata pede uma etapa (smoke e próxima promoção, produção,
tags). Se a execução dele falhou ou foi cancelada, a próxima execução a faz. Só o commit mais novo
de cada ambiente interessa: a etapa dele leva o estado inteiro do ambiente.

Falhou = o status ``Hermes CI`` do commit não é sucesso, ou não existe e o commit já é antigo.
Etapa cujo PR já existiu (aberto, mergeado ou fechado por alguém) não é refeita.
"""

import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace

from hermes.adapters.github_prs import PullRequests
from hermes.adapters.github_releases import Releases
from hermes.adapters.worktree import FileTree
from hermes.adapters.yaml_loader import ContractError
from hermes.domain.hotfix import parse_record_path
from hermes.domain.promotion import (
    OVERLAY_ROOT,
    EnvSpec,
    next_environment,
    parse_overlay_path,
    promotion_branch,
)
from hermes.domain.release import RELEASES_DIR, candidate_branch, parse_acceptance_path
from hermes.domain.rollback import is_rollback_commit, rollback_branch
from hermes.services.candidate import merged_candidate
from hermes.services.main_state import MainState
from hermes.services.promote import (
    PromoteHooks,
    PromoteInput,
    SmokeUnavailableError,
    delivery_step,
    env_specs,
)
from hermes.services.release import ReleaseItem, hotfix_release_items, release_items

__all__ = ["ABANDONED_AFTER", "CatchUp", "catch_up"]

ABANDONED_AFTER = 2 * 60 * 60
"""Sem status depois disto (segundos), a execução do commit não vai mais terminar."""


@dataclass(frozen=True)
class CatchUp:
    """Como saber se a execução de um commit terminou."""

    check_state: Callable[[str], str | None]
    """Estado do ``Hermes CI`` no commit (``None`` = sem status)."""
    now: Callable[[], float] = time.time


def catch_up(
    prs: PullRequests,
    tree: FileTree,
    data: PromoteInput,
    hooks: PromoteHooks | None,
    ask: CatchUp,
) -> list[str]:
    """Refaz, do commit mais antigo para o mais novo, as etapas que ficaram para trás."""
    state = data.state
    if state is None or not data.facts.trusted:
        return []
    lines: list[str] = []
    for commit in _candidates(state, env_specs(data.config)):
        missed = _for_commit(data, state, commit)
        if not _failed(state, ask, commit) or _done(prs, tree, missed, commit):
            continue
        try:
            step = delivery_step(prs, tree, missed, hooks)
        except SmokeUnavailableError as error:
            step = [f"⚠ smoke não pôde rodar: {error}"]
        if step:
            lines += [f"retomada de {commit[:7]} (a execução dele não terminou):", *step]
    return lines


def _candidates(state: MainState, envs: Sequence[EnvSpec]) -> list[str]:
    """Commits anteriores a este que podem ter deixado uma etapa: o último de cada ambiente e o
    último que adicionou uma candidata."""
    specs = [f":(glob){OVERLAY_ROOT}/*/overlays/{e.name}/**" for e in envs]
    specs.append(f":(glob){RELEASES_DIR}/candidata-*.yaml")
    found = {state.repo.last_change(state.sha, s) for s in specs}
    older = [c for c in found if c is not None and c != state.sha]
    return sorted(older, key=lambda c: (state.repo.commit_time(c), c))


def _for_commit(data: PromoteInput, state: MainState, commit: str) -> PromoteInput:
    parents = state.repo.parents(commit)
    return replace(
        data,
        facts=replace(data.facts, head_sha=commit, base_sha=parents[0] if parents else None),
        report=None,
        changed=state.repo.commit_files(commit),
        head_subject=state.repo.subject(commit),
        state=state.at(commit),
    )


def _failed(state: MainState, ask: CatchUp, commit: str) -> bool:
    found = ask.check_state(commit)
    if found is None:
        return ask.now() - state.repo.commit_time(commit) > ABANDONED_AFTER
    return found in {"failure", "error"}


def _done(prs: PullRequests, tree: FileTree, data: PromoteInput, commit: str) -> bool:
    """A etapa do commit já deixou marca (PR ou Release), ou ele não pede etapa retomável."""
    if is_rollback_commit(data.head_subject):
        return True  # refazer PRs abertos a cada execução derrubaria aprovações
    envs = env_specs(data.config)
    if merged_candidate(data.changed) is not None:
        branches = [promotion_branch(e.name, commit) for e in envs if e.production]
        return _any_pr(prs, branches)
    touched = {p[1] for p in map(parse_overlay_path, data.changed) if p is not None}
    if len(touched) != 1:
        return True
    env = touched.pop()
    nxt = next_environment(envs, env)
    if nxt is None:
        return _released(prs, tree, data, env)
    branch = candidate_branch if nxt.production else promotion_branch
    return _any_pr(prs, [branch(nxt.name, commit), rollback_branch(env, commit)])


def _any_pr(prs: PullRequests, branches: Sequence[str]) -> bool:
    return any(prs.pr_for_branch(b) is not None for b in branches)


def _released(prs: PullRequests, tree: FileTree, data: PromoteInput, env: str) -> bool:
    """Todas as versões que o commit liberou já têm Release? A tag Git é o primeiro passo da
    liberação e o Release, o último: só ele prova que ela terminou."""
    if data.state is None:
        return True
    try:
        items = [i for path in data.changed for i in _items(tree, env, path)]
    except (AttributeError, ContractError, KeyError, TypeError, ValueError):
        return True
    releases = Releases(prs.gh, prs.repo)
    return all(releases.has_release(i.tag) for i in items)


def _items(tree: FileTree, env: str, path: str) -> list[ReleaseItem]:
    number, hotfix = parse_acceptance_path(path), parse_record_path(path)
    if number is not None:
        return release_items(tree, env, number)[0]
    return hotfix_release_items(tree, env, hotfix)[0] if hotfix is not None else []
