"""A branch padrão agora, para os comandos de entrega (ADR 0028)."""

import argparse
import os
from collections.abc import Callable

from hermes.adapters.git import GitError, GitRepo
from hermes.adapters.github import GitHubClient
from hermes.adapters.github_prs import PullRequests
from hermes.domain.ci_event import DELIVERED
from hermes.domain.org_setup import REQUIRED_CHECK
from hermes.services.main_state import MainState

__all__ = ["check_reader", "delivered_reader", "main_state"]


def main_state(args: argparse.Namespace, sha: str, branch: str) -> MainState:
    """Ponta da branch padrão. No Actions ela é buscada: o checkout pode ser antigo (execução lenta
    ou reexecutada), e sem ela nada é entregue. Fora dele, vale o HEAD local."""
    repo = GitRepo(args.repo)
    try:
        tip = repo.fetch_branch(branch)
    except GitError:
        if os.environ.get("GITHUB_ACTIONS") == "true":
            raise
        tip = repo.resolve(sha)
    return MainState(repo, repo.resolve(sha), tip)


def _status_reader(slug: str, fallback: PullRequests) -> PullRequests:
    """Com o ``GITHUB_TOKEN``: a App não lê status."""
    token = os.environ.get("GITHUB_TOKEN")
    return PullRequests(GitHubClient(token), slug) if token else fallback


def check_reader(slug: str, fallback: PullRequests) -> Callable[[str], str | None]:
    """Leitor do ``Hermes CI`` de um commit."""
    prs = _status_reader(slug, fallback)
    return lambda sha: prs.check_state(sha, REQUIRED_CHECK)


def delivered_reader(slug: str, fallback: PullRequests) -> Callable[[str], bool]:
    """A execução de entrega do commit terminou bem? Sem como saber, não."""
    prs = _status_reader(slug, fallback)
    return lambda sha: prs.check_description(sha, REQUIRED_CHECK) == DELIVERED
