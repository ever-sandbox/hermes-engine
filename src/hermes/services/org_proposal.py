"""Mudança no repo ``.github`` por PR, quando a branch padrão dele está protegida (ADR 0027)."""

from collections.abc import Mapping
from functools import partial

from hermes.adapters.github import GitHubClient
from hermes.adapters.github_prs import PullRequests
from hermes.services.setup_step import Step

__all__ = ["BRANCH", "needs_pr", "proposal_step", "propose"]

BRANCH = "hermes/governanca"
_TITLE = "chore: governança via hermes setup org"
_BODY = (
    "Arquivos gerados pelo `hermes setup org`. Revise e faça o merge: a governança só vale "
    "depois dele."
)


def _default_branch(gh: GitHubClient, repo: str) -> str:
    return str((gh.get(f"/repos/{repo}") or {}).get("default_branch") or "main")


def needs_pr(gh: GitHubClient, repo: str) -> bool:
    """A branch padrão exige PR (ruleset) ou tem a proteção clássica?"""
    branch = _default_branch(gh, repo)
    rules = gh.get(f"/repos/{repo}/rules/branches/{branch}?per_page=100") or []
    classic = (gh.get(f"/repos/{repo}/branches/{branch}") or {}).get("protected")
    return bool(classic) or any(r.get("type") == "pull_request" for r in rules)


def _open_number(prs: PullRequests) -> int | None:
    found = prs.open_prs_with_prefix(BRANCH)
    return next((number for number, branch in found if branch == BRANCH), None)


def propose(gh: GitHubClient, repo: str, files: Mapping[str, str]) -> None:
    """Branch a partir da padrão com os arquivos e o PR (um só; o aberto é atualizado)."""
    prs, base = PullRequests(gh, repo), _default_branch(gh, repo)
    head = str(gh.call("GET", f"/repos/{repo}/git/ref/heads/{base}")["object"]["sha"])
    write = (
        prs.rebase_branch_with_files if prs.branch_exists(BRANCH) else prs.open_branch_with_files
    )
    write(BRANCH, head, dict(files), _TITLE)
    if _open_number(prs) is None:
        prs.create(BRANCH, base, _TITLE, _BODY)


def proposal_step(gh: GitHubClient, repo: str, files: Mapping[str, str]) -> Step:
    """Abre ou atualiza o PR; com o conteúdo já proposto, só lembra do merge."""
    prs = PullRequests(gh, repo)
    number = _open_number(prs)
    if number is not None and prs.files_at(number, BRANCH) == dict(files):
        return Step("pendente", f"{repo} PR", f"#{number} aberto: revise e faça o merge")
    status = "criar" if number is None else "atualizar"
    detail = f"branch padrão protegida: {', '.join(files)}"
    return Step(status, f"{repo} PR", detail, partial(propose, gh, repo, files))
