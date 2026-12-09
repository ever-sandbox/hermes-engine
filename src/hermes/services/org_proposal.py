"""Mudança no repo ``.github`` sempre por PR (ADR 0027), sem reescrever trabalho de ninguém.

A branch ``hermes/governanca`` só recebe commits normais (nunca é forçada). Se o PR aberto
nela tem commit de outra pessoa, ou se ela sobrou de um PR já fechado, o Hermes abre outro PR
numa branch nova (``hermes/governanca-<sha7>``).
"""

from collections.abc import Mapping
from dataclasses import dataclass
from functools import partial
from urllib.parse import quote

from hermes.adapters.github import GitHubClient, GitHubError
from hermes.adapters.github_commits import commit_files
from hermes.adapters.github_prs import PullRequests
from hermes.domain.hermes_branches import in_family
from hermes.services.setup_step import Step

__all__ = ["BRANCH", "proposal_step", "propose"]

BRANCH = "hermes/governanca"
_TITLE = "chore: governança via hermes setup org"
_BODY = (
    "Arquivos gerados pelo `hermes setup org`. Revise e faça o merge: a governança só vale "
    "depois dele."
)


def _default_branch(gh: GitHubClient, repo: str) -> str:
    return str((gh.get(f"/repos/{repo}") or {}).get("default_branch") or "main")


def _ours(branch: str) -> bool:
    return branch == BRANCH or in_family(branch, f"{BRANCH}-")


def _only_hermes(gh: GitHubClient, repo: str, base: str, branch: str) -> bool:
    """Todos os commits da branch (além da base) são do Hermes (pela mensagem)?"""
    found = gh.get(f"/repos/{repo}/compare/{quote(base, safe='')}...{quote(branch, safe='')}")
    commits = (found or {}).get("commits") or []
    return all(str((c.get("commit") or {}).get("message", "")).startswith(_TITLE) for c in commits)


@dataclass(frozen=True)
class _Target:
    """Onde a proposta vai: PR aberto a atualizar (``number``) ou branch nova."""

    branch: str
    number: int | None
    foreign: tuple[int, ...] = ()
    """PRs abertos do Hermes com commits de outra pessoa (não são tocados)."""


def _target(gh: GitHubClient, repo: str, base: str) -> _Target | str:
    """PR aberto só com commits do Hermes; senão, a branch nova. ``str``: não há onde propor."""
    prs = PullRequests(gh, repo)
    pulls = [(n, b) for n, b in prs.open_prs_with_prefix(BRANCH) if _ours(b)]
    pulls += [(n, b) for n, b in prs.open_prs_with_prefix(f"{BRANCH}-") if _ours(b)]
    foreign: list[int] = []
    for number, branch in sorted(set(pulls)):
        if _only_hermes(gh, repo, base, branch):
            return _Target(branch, number, tuple(foreign))
        foreign.append(number)
    found = gh.get(f"/repos/{repo}/git/ref/heads/{base}") or {}
    spare = f"{BRANCH}-{str((found.get('object') or {}).get('sha', ''))[:7]}"
    for branch in (BRANCH, spare):
        if _ours(branch) and not prs.branch_exists(branch):
            return _Target(branch, None, tuple(foreign))
    return (
        f"as branches {BRANCH} e {spare} já existem sem PR aberto: apague-as "
        "(o Hermes não reescreve branch) e rode de novo"
    )


def propose(gh: GitHubClient, repo: str, files: Mapping[str, str]) -> None:
    """Um commit normal no PR aberto do Hermes, ou branch nova + PR. Nunca força a branch."""
    prs, base = PullRequests(gh, repo), _default_branch(gh, repo)
    target = _target(gh, repo, base)
    if isinstance(target, str):
        raise GitHubError(target)
    if target.number is None:
        head = str(gh.call("GET", f"/repos/{repo}/git/ref/heads/{base}")["object"]["sha"])
        prs.open_branch_with_files(target.branch, head, dict(files), _TITLE)
        prs.create(target.branch, base, _TITLE, _BODY)
        return
    ref = f"/repos/{repo}/git/refs/heads/{target.branch}"
    tip = str(gh.call("GET", f"/repos/{repo}/git/ref/heads/{target.branch}")["object"]["sha"])
    commit = commit_files(gh, repo, tip, dict(files), _TITLE, only_changed=True)
    if commit is not None:
        gh.call("PATCH", ref, {"sha": commit, "force": False})


def proposal_step(gh: GitHubClient, repo: str, files: Mapping[str, str]) -> Step:
    """Abre ou atualiza o PR; com o conteúdo já proposto, só lembra do merge."""
    target = _target(gh, repo, _default_branch(gh, repo))
    if isinstance(target, str):
        return Step("pendente", f"{repo} PR", target)
    prs = PullRequests(gh, repo)
    number = target.number
    note = ""
    if target.foreign:
        listed = ", ".join(f"#{n}" for n in target.foreign)
        note = f"; {listed} tem commits de outra pessoa: não é tocado"
    proposed = prs.files_at(number, target.branch) if number is not None else {}
    if number is not None and all(proposed.get(p) == t for p, t in files.items()):
        return Step("pendente", f"{repo} PR", f"#{number} aberto: revise e faça o merge{note}")
    where = f"novo PR em {target.branch}" if number is None else f"commit no PR #{number}"
    detail = f"{where}: {', '.join(files)}{note}"
    status = "criar" if number is None else "atualizar"
    return Step(status, f"{repo} PR", detail, partial(propose, gh, repo, files))
