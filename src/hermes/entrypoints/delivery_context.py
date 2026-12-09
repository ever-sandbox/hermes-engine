"""A branch padrão agora, para os comandos de entrega (ADR 0028)."""

import argparse
import os
from collections.abc import Callable
from dataclasses import replace
from functools import partial

from hermes.adapters.git import GitError, GitRepo
from hermes.adapters.github import GitHubClient
from hermes.adapters.github_deployments import Deployments
from hermes.adapters.github_prs import PullRequests
from hermes.domain.ci_event import DELIVERED
from hermes.domain.deployments import NotDeployed, cause_hint
from hermes.domain.org_setup import REQUIRED_CHECK
from hermes.domain.promotion import EnvSpec
from hermes.services.deploy_confirmation import (
    Confirm,
    Confirmation,
    DeployAsk,
    DeployWatch,
    MainLine,
    wait_deployment,
)
from hermes.services.main_state import MainState
from hermes.services.trail import promoted_prs

__all__ = ["check_reader", "delivered_reader", "deploy_confirmer", "main_state"]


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


def deploy_confirmer(
    slug: str,
    fallback: PullRequests,
    state: MainState,
    base: str,
    unconfirmed: list[NotDeployed],
) -> Confirm:
    """Espera do GitHub Deployment (ADR 0031) com o ``GITHUB_TOKEN`` (``deployments: read``): a
    App Hermes Entrega não precisa de permissão nova. O que não confirmou vai para
    ``unconfirmed`` (a execução falha e o caminho até produção mostra o bloqueio), com a dica de
    reverter o PR de código que a promoção levou."""
    reader = Deployments(_status_reader(slug, fallback).gh, slug)
    line = MainLine(state.repo, state.tip, partial(state.repo.fetch_branch, base))
    watch = DeployWatch(reader.recent, line.covers, lambda c: float(state.repo.commit_time(c)))

    def confirm(env: EnvSpec, commit: str, targets: tuple[str, ...]) -> Confirmation:
        found = wait_deployment(watch, DeployAsk(env.name, commit, targets, env.deploy.minutes))
        if found.ok:
            return found
        causes = promoted_prs(state.repo, commit)
        if causes:
            found = replace(found, line=f"{found.line}. {cause_hint(causes)}")
        unconfirmed.append(NotDeployed(env.name, commit, targets, found.failed, found.line))
        return found

    return confirm
