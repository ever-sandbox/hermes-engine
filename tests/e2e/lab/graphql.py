"""GraphQL do "GitHub": as três consultas do Hermes, com as pessoas lidas do git."""

import re
from typing import Any

from tests.e2e.lab.hub import Hub, Json, RefusedError
from tests.e2e.lab.permissions import Token
from tests.e2e.lab.store import login_of

_COAUTHOR = re.compile(r"^Co-authored-by: .*<([^>]+)>$", re.M | re.I)
_OBJECT = re.compile(r'(c\d+): object\(oid: "([0-9a-f]{40})"\)')
_PAGE = {"hasNextPage": False, "endCursor": None}


def answer(hub: Hub, token: Token, body: Json) -> Json:
    """Resposta no formato do GraphQL (erro vem em ``errors``, com HTTP 200)."""
    query, variables = str(body.get("query", "")), body.get("variables") or {}
    if "enablePullRequestAutoMerge" in query:
        return _auto_merge(hub, token, str(variables["id"]))
    if not token.has("contents", "read"):
        raise RefusedError(403, "Resource not accessible by integration (contents: read)")
    found: Json = {}
    if "pullRequest(number" in query:
        if not token.has("pull-requests", "read"):
            raise RefusedError(403, "Resource not accessible by integration (pull-requests: read)")
        found["pullRequest"] = _pr_commits(hub, int(variables["number"]))
    for name, sha in _OBJECT.findall(query):
        found[name] = _commit(hub, sha)
    if not found:
        return {"errors": [{"message": "consulta não imitada"}]}
    return {"data": {"repository": found}}


def _auto_merge(hub: Hub, token: Token, node: str) -> Json:
    if not (token.has("pull-requests", "write") and token.has("contents", "write")):
        raise RefusedError(403, "Resource not accessible by integration")
    pr = hub.pull(int(node.removeprefix("PR_")))
    if pr["state"] != "open":
        return {"errors": [{"message": "Pull request is closed"}]}
    pr["auto_merge"] = True
    return {"data": {"enablePullRequestAutoMerge": {"pullRequest": {"number": pr["number"]}}}}


def _person(email: str) -> Json:
    login = login_of(email)
    return {"user": {"login": login} if login else None}


def _authors(hub: Hub, sha: str) -> Json:
    emails = [hub.repo.author(sha), *_COAUTHOR.findall(hub.repo.message(sha))]
    return {"nodes": [_person(e) for e in dict.fromkeys(emails)]}


def _pr_commits(hub: Hub, number: int) -> Json:
    pr = hub.pull(number)
    nodes: list[Any] = []
    for sha in hub.repo.commits(hub.base_of(pr), hub.head_sha(pr)):
        commit = {"message": hub.repo.message(sha), "authors": _authors(hub, sha)}
        committer = hub.repo.committer(sha)
        commit["committer"] = None if committer.startswith("web-flow@") else _person(committer)
        nodes.append({"commit": commit})
    return {"commits": {"pageInfo": _PAGE, "nodes": nodes}}


def _commit(hub: Hub, sha: str) -> Json | None:
    if hub.repo.rev(sha) is None:
        return None
    pulls = [
        {"author": {"login": p["user"]}, "mergeCommit": {"oid": p["merge_commit_sha"]}}
        for p in hub.state["pulls"]
        if p["merge_commit_sha"] == sha
    ]
    return {"authors": _authors(hub, sha), "associatedPullRequests": {"nodes": pulls}}
