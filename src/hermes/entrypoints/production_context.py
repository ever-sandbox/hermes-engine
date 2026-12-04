"""Render dos ambientes no evento de PR: o que ele muda no que a produção roda (ADR 0029)."""

import argparse
from collections.abc import Collection, Sequence
from functools import partial

from hermes.adapters.git import GitRepo, GitTree
from hermes.adapters.github_prs import PullRequests
from hermes.adapters.worktree import FileTree, Worktree
from hermes.adapters.yaml_loader import load_yaml, parse_contract
from hermes.contracts.org_config import HermesOrgConfig
from hermes.domain.ci_event import EventFacts
from hermes.domain.release import Acceptance, parse_acceptance_path
from hermes.entrypoints.event_context import eyes_mode, repo_config
from hermes.services.four_eyes import CodeHistory, Delivered, Eyes, delivered_digests
from hermes.services.freeze import paused_in
from hermes.services.production_render import (
    RenderOutcome,
    RenderRequest,
    kustomize_renderer,
    production_render,
)

__all__ = ["code_history", "compared_revisions", "delivery_eyes", "environment_changes"]


def compared_revisions(repo: GitRepo, facts: EventFacts) -> tuple[str, str]:
    """(antes, depois) do PR. No Actions o checkout é o merge do PR com a ponta da base: o pai
    dele é o "antes" exato, e o que outros PRs já mergearam não conta como mudança deste."""
    head = repo.resolve("HEAD")
    parents = repo.parents(head)
    if len(parents) == 2 and parents[1] == facts.head_sha:
        return parents[0], head
    return repo.merge_base(facts.base_sha or facts.head_sha, facts.head_sha), facts.head_sha


def _registry(args: argparse.Namespace, org: tuple[str | None, str]) -> str | None:
    if org[0]:
        return parse_contract(org[0], org[1], HermesOrgConfig).registry
    return getattr(args, "registry", None)


def environment_changes(
    args: argparse.Namespace, facts: EventFacts, org: tuple[str | None, str]
) -> RenderOutcome:
    """Ambientes (de produção ou congelados, pela base) cujo render o PR muda."""
    if facts.pr_number is None or facts.base_sha is None:
        return RenderOutcome()
    repo = GitRepo(args.repo)
    read_base = partial(repo.read_file, facts.base_sha)
    config = repo_config(args, *org, base_text=read_base("hermes.yml"))
    base, head = compared_revisions(repo, facts)
    request = RenderRequest(
        base,
        head,
        frozenset(e.nome for e in config.ciclo.ambientes if e.producao),
        paused_in(read_base),
        _registry(args, org),
    )
    execute = getattr(args, "execute", False)
    return production_render(repo, request, kustomize_renderer if execute else None)


def _candidate_requesters(
    prs: PullRequests, tree: FileTree, changed: Sequence[str]
) -> frozenset[str]:
    """Quem pediu as candidatas que este PR leva à produção."""
    found: frozenset[str] = frozenset()
    for path in changed:
        if parse_acceptance_path(path) is not None and tree.read(path) is not None:
            acceptance = Acceptance.from_doc(load_yaml(tree.read(path) or "", path) or {})
            found |= prs.participants(acceptance.pr).requesters
    return found


def code_history(args: argparse.Namespace, base: str, org: tuple[str | None, str]) -> CodeHistory:
    """Histórico do código entregue, para os quatro olhos (ADR 0030)."""
    return CodeHistory(GitRepo(args.repo), base, Worktree(args.repo), eyes_mode(*org))


def delivery_eyes(
    prs: PullRequests,
    history: CodeHistory,
    production: Collection[str],
    changed: Sequence[str],
    render: RenderOutcome,
) -> Eyes:
    """Regra para aprovar o que este PR leva à produção."""
    tree = history.head
    items = delivered_digests(GitTree(history.repo, history.base), tree, changed, production)
    items += [Delivered(r.target, r.env, r.digest) for r in render.refs]
    asked = partial(_candidate_requesters, prs, tree, tuple(changed))
    return history.eyes(prs, list(dict.fromkeys(items)), asked)
