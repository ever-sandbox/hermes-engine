"""Quem participou de um PR ou de um commit, segundo o GitHub (ADR 0030).

Quem **empurrou** vem da atividade do repositório, autenticada pelo GitHub: o autor gravado no
commit é escolha de quem o cria. Autores e coautores vêm do GraphQL, que liga o e-mail ao login.
Resposta incompleta é erro (falha fechada), nunca "ninguém".
"""

from collections.abc import Mapping, Sequence
from typing import Any
from urllib.parse import quote

from hermes.adapters.github import GitHubClient, GitHubError
from hermes.domain.four_eyes import PrPeople, Push, requesters_in
from hermes.domain.rollback import ROLLBACK_BRANCHES

__all__ = ["commit_people", "pr_people"]

_PAGE = 100
_CHUNK = 50
_PR_COMMITS = """
query($owner: String!, $name: String!, $number: Int!, $after: String) {
  repository(owner: $owner, name: $name) { pullRequest(number: $number) {
    commits(first: 100, after: $after) {
      pageInfo { hasNextPage endCursor }
      nodes { commit { message
        authors(first: 50) { nodes { user { login } } } committer { user { login } } } }
    } } }
}
"""
_COMMIT = """
    c%d: object(oid: "%s") { ... on Commit {
      authors(first: 50) { nodes { user { login } } }
      associatedPullRequests(first: 10) { nodes { author { login } mergeCommit { oid } } }
    } }
"""


def _graphql(gh: GitHubClient, query: str, variables: Mapping[str, Any]) -> dict[str, Any]:
    answer = gh.call("POST", "/graphql", {"query": query, "variables": dict(variables)})
    errors = answer.get("errors") if isinstance(answer, dict) else None
    found = ((answer or {}).get("data") or {}).get("repository")
    if errors or not isinstance(found, dict):
        msg = f"GitHub GraphQL: {errors or 'resposta sem o repositório'}"
        raise GitHubError(msg)
    return found


def _login(node: Any) -> str:
    return str(((node or {}).get("user") or {}).get("login") or "")


def _authors(commit: Mapping[str, Any]) -> set[str]:
    nodes = (commit.get("authors") or {}).get("nodes") or []
    return {login for n in nodes if (login := _login(n))}


def _names(repo: str) -> dict[str, Any]:
    owner, _, name = repo.partition("/")
    return {"owner": owner, "name": name}


def _pr_commits(gh: GitHubClient, repo: str, number: int) -> list[dict[str, Any]]:
    commits: list[dict[str, Any]] = []
    after: str | None = None
    while True:
        variables = {**_names(repo), "number": number, "after": after}
        found = (_graphql(gh, _PR_COMMITS, variables).get("pullRequest") or {}).get("commits")
        if not found:
            msg = f"GitHub GraphQL: commits do PR #{number} não vieram"
            raise GitHubError(msg)
        commits += [n["commit"] for n in found["nodes"]]
        if not found["pageInfo"]["hasNextPage"]:
            return commits
        after = found["pageInfo"]["endCursor"]


def _pushes(gh: GitHubClient, repo: str, branch: str) -> list[Push]:
    ref = quote(f"refs/heads/{branch}", safe="")
    found = gh.get(f"/repos/{repo}/activity?ref={ref}&per_page={_PAGE}")
    if not isinstance(found, list) or len(found) >= _PAGE:
        msg = f"atividade da branch {branch} indisponível ou longa demais (refaça o PR)"
        raise GitHubError(msg)
    return [
        Push(str((e.get("actor") or {}).get("login") or ""), str(e.get("after", "")))
        for e in found
        if e.get("activity_type") != "branch_deletion"
    ]


def _pushers(gh: GitHubClient, repo: str, pr: Mapping[str, Any]) -> frozenset[str]:
    """Quem empurrou na branch. Em fork, a atividade não é nossa: valem os autores dos commits."""
    head = pr.get("head") or {}
    own = str((head.get("repo") or {}).get("full_name", "")).lower() == repo.lower()
    if not own:
        return frozenset()
    pushes = _pushes(gh, repo, str(head.get("ref", "")))
    if str(head.get("sha", "")) not in {p.after for p in pushes}:
        msg = "o GitHub ainda não registrou o último push do PR: reexecute o job"
        raise GitHubError(msg)
    return frozenset(p.actor for p in pushes if p.actor)


def pr_people(gh: GitHubClient, repo: str, number: int) -> PrPeople:
    """Pushers, autores (e coautores) dos commits e quem pediu."""
    pr = gh.get(f"/repos/{repo}/pulls/{number}") or {}
    commits = _pr_commits(gh, repo, number)
    committers = {a for c in commits for a in (*_authors(c), _login(c.get("committer"))) if a}
    requesters = {r for c in commits for r in requesters_in(str(c.get("message", "")))}
    ref = str((pr.get("head") or {}).get("ref", ""))
    asked = "o rollback" if ref.startswith(ROLLBACK_BRANCHES) else "a promoção"
    return PrPeople(_pushers(gh, repo, pr), frozenset(committers), frozenset(requesters), asked)


def commit_people(gh: GitHubClient, repo: str, shas: Sequence[str]) -> dict[str, frozenset[str]]:
    """Commit -> autores, coautores e o autor do PR que o gerou."""
    people: dict[str, frozenset[str]] = {}
    for start in range(0, len(shas), _CHUNK):
        chunk = shas[start : start + _CHUNK]
        fields = "".join(_COMMIT % (i, sha) for i, sha in enumerate(chunk))
        query = (
            "query($owner: String!, $name: String!) "
            "{ repository(owner: $owner, name: $name) {" + fields + "} }"
        )
        found = _graphql(gh, query, _names(repo))
        for i, sha in enumerate(chunk):
            people[sha] = _commit_people(found.get(f"c{i}"), sha)
    return people


def _commit_people(commit: Any, sha: str) -> frozenset[str]:
    if not commit:
        msg = f"GitHub GraphQL: commit {sha[:7]} não encontrado"
        raise GitHubError(msg)
    pulls = (commit.get("associatedPullRequests") or {}).get("nodes") or []
    openers = {
        str((p.get("author") or {}).get("login") or "")
        for p in pulls
        if (p.get("mergeCommit") or {}).get("oid") == sha
    }
    return frozenset({*_authors(commit), *openers} - {""})
