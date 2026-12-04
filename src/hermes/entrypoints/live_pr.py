"""O PR como ele está agora, e não como estava no evento.

Uma reexecução ("Re-run") repete o payload e o commit de merge da época: título, autor, base e head
velhos não podem decidir nada sobre o PR de hoje.
"""

import argparse
import os
from dataclasses import replace

from hermes.adapters.git import GitRepo
from hermes.adapters.github import GitHubError, client_from_env
from hermes.adapters.yaml_loader import ContractError
from hermes.domain.ci_event import EventFacts, head_branch
from hermes.domain.governance import WAIVERS_FILE
from hermes.entrypoints.production_context import compared_revisions
from hermes.services.snapshot import CONFIG_FILE

__all__ = ["live_facts"]


def live_facts(args: argparse.Namespace, facts: EventFacts) -> EventFacts:
    """Fatos do PR relidos pela API. Evento de outro commit ou de outra base é recusado, e a
    reexecução também, se a governança da base mudou desde então.

    A base passa a ser a do merge avaliado (o checkout), não a do payload."""
    if facts.event != "pull_request" or facts.pr_number is None:
        return facts
    if not os.environ.get("GITHUB_TOKEN") and os.environ.get("GITHUB_ACTIONS") != "true":
        return facts
    slug = os.environ["GITHUB_REPOSITORY"]
    pr = client_from_env().get(f"/repos/{slug}/pulls/{facts.pr_number}")
    if not isinstance(pr, dict):
        msg = f"PR #{facts.pr_number} não encontrado em {slug}"
        raise GitHubError(msg)
    _refuse_other_target(facts, pr["head"]["sha"], pr["base"]["ref"])
    base = _merge_base_of_checkout(args, facts)
    if int(os.environ.get("GITHUB_RUN_ATTEMPT") or 1) > 1 and base:
        _refuse_old_governance(args, base, str(facts.target_branch))
    return replace(
        facts,
        base_sha=base,
        pr_title=pr.get("title"),
        pr_branch=head_branch(pr),
        pr_author=(pr.get("user") or {}).get("login"),
        pr_body=pr.get("body"),
    )


def _refuse_other_target(facts: EventFacts, head: str, base: str) -> None:
    if head != facts.head_sha:
        msg = (
            f"este evento é do commit {facts.head_sha[:7]}, mas o PR está em {head[:7]}: vale a "
            "execução do commit novo (reexecutar esta não avalia o PR atual)"
        )
        raise ContractError(msg)
    if base != facts.target_branch:
        msg = (
            f"este evento é de um PR para {facts.target_branch}, mas ele agora vai para {base}: "
            "vale a execução disparada pela troca de base"
        )
        raise ContractError(msg)


def _merge_base_of_checkout(args: argparse.Namespace, facts: EventFacts) -> str | None:
    """Ponta da base no merge que o CI testa, se for mais nova que a do payload."""
    if facts.base_sha is None:
        return None
    repo = GitRepo(args.repo)
    before, _ = compared_revisions(repo, facts)
    return before if repo.is_ancestor(facts.base_sha, before) else facts.base_sha


def _refuse_old_governance(args: argparse.Namespace, base: str, branch: str) -> None:
    repo = GitRepo(args.repo)
    tip = repo.resolve(f"refs/remotes/origin/{branch}")
    files = (CONFIG_FILE, WAIVERS_FILE)
    if repo.tree_entries(base, files) != repo.tree_entries(tip, files):
        msg = (
            f"a governança de {branch} ({', '.join(files)}) mudou depois deste evento: atualize a "
            "branch do PR ou feche e reabra o PR, em vez de reexecutar"
        )
        raise ContractError(msg)
