"""Leituras do ``hermes bump`` no GitHub: repositórios da org, versões do engine e trava."""

from collections.abc import Iterable
from contextlib import suppress
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any
from urllib.parse import quote

from hermes.adapters.github import GitHubClient, GitHubError
from hermes.adapters.github_commits import content_of
from hermes.domain.rings import BUMP_PREFIX, HOLD_LABEL

__all__ = [
    "OrgRepo",
    "branch_sha",
    "close_superseded",
    "engine_tags",
    "file_at",
    "hold_issues",
    "org_repos",
    "pr_body",
    "release_url",
    "tag_day",
    "workflow_texts",
]

_WORKFLOWS = ".github/workflows"


@dataclass(frozen=True)
class OrgRepo:
    """Repositório ativo da org."""

    name: str
    slug: str
    default_branch: str


def org_repos(gh: GitHubClient, org: str) -> list[OrgRepo]:
    """Repositórios da org, sem os arquivados, desativados e vazios, em ordem de nome."""
    listed = gh.get_all(f"/orgs/{org}/repos?type=all") or []
    found = [
        OrgRepo(str(r["name"]), str(r["full_name"]), str(r.get("default_branch") or "main"))
        for r in listed
        if not r.get("archived") and not r.get("disabled") and r.get("size", 1) != 0
    ]
    return sorted(found, key=lambda r: r.name.lower())


def file_at(gh: GitHubClient, slug: str, path: str, ref: str) -> str | None:
    """Texto do arquivo na ref, ou ``None`` se não existe."""
    return content_of(gh.get(f"/repos/{slug}/contents/{path}?ref={quote(ref, safe='')}"))


def workflow_texts(gh: GitHubClient, slug: str, ref: str) -> dict[str, str]:
    """Caminho -> texto de cada ``.yml``/``.yaml`` em ``.github/workflows`` na ref."""
    listing = gh.get(f"/repos/{slug}/contents/{_WORKFLOWS}?ref={quote(ref, safe='')}")
    entries = listing if isinstance(listing, list) else []
    paths = sorted(
        str(e["path"])
        for e in entries
        if e.get("type") == "file" and str(e.get("path", "")).endswith((".yml", ".yaml"))
    )
    texts = {path: file_at(gh, slug, path, ref) for path in paths}
    return {path: text for path, text in texts.items() if text is not None}


def engine_tags(gh: GitHubClient, engine: str) -> list[str]:
    """Tags ``hermes/v*`` do engine."""
    refs = gh.get_all(f"/repos/{engine}/git/matching-refs/tags/hermes/v") or []
    return [str(r["ref"]).removeprefix("refs/tags/") for r in refs]


def _day(stamp: Any) -> date | None:
    if not isinstance(stamp, str) or not stamp:
        return None
    return datetime.fromisoformat(stamp.replace("Z", "+00:00")).date()


def tag_day(gh: GitHubClient, engine: str, tag: str) -> date | None:
    """Dia da versão: a publicação da Release; sem ela, a data da tag (anotada) ou do commit.
    ``None`` se a tag não existe."""
    release = gh.get(f"/repos/{engine}/releases/tags/{tag}")
    if isinstance(release, dict) and _day(release.get("published_at")):
        return _day(release.get("published_at"))
    ref = gh.get(f"/repos/{engine}/git/ref/tags/{tag}")
    target = (ref or {}).get("object") if isinstance(ref, dict) else None
    if not isinstance(target, dict):
        return None
    if target.get("type") == "tag":
        found = gh.get(f"/repos/{engine}/git/tags/{target['sha']}") or {}
        return _day((found.get("tagger") or {}).get("date"))
    found = gh.get(f"/repos/{engine}/git/commits/{target['sha']}") or {}
    return _day((found.get("committer") or {}).get("date"))


def release_url(gh: GitHubClient, engine: str, tag: str) -> str | None:
    """URL da Release da versão, se houver."""
    found = gh.get(f"/repos/{engine}/releases/tags/{tag}")
    if not isinstance(found, dict) or not found.get("html_url"):
        return None
    return str(found["html_url"])


def hold_issues(gh: GitHubClient, slugs: Iterable[str]) -> list[str]:
    """URLs das issues abertas com a etiqueta que segura a saída."""
    found: list[str] = []
    for slug in slugs:
        issues = gh.get(f"/repos/{slug}/issues?state=open&labels={HOLD_LABEL}&per_page=10") or []
        found += [str(i.get("html_url", "")) for i in issues if isinstance(i, dict)]
    return found


def branch_sha(gh: GitHubClient, slug: str, branch: str) -> str:
    """Commit atual da branch."""
    found = gh.call("GET", f"/repos/{slug}/git/ref/heads/{quote(branch, safe='/')}")
    return str(found["object"]["sha"])


def pr_body(gh: GitHubClient, slug: str, number: int) -> str:
    """Corpo do PR (vazio se não houver)."""
    return str((gh.get(f"/repos/{slug}/pulls/{number}") or {}).get("body") or "")


def close_superseded(gh: GitHubClient, slug: str, keep: str, comment: str) -> list[int]:
    """Fecha os PRs de bump abertos de outra versão (o novo substitui) e apaga a branch deles."""
    pulls = gh.get_all(f"/repos/{slug}/pulls?state=open") or []
    closed: list[int] = []
    for pr in pulls:
        head = pr.get("head") or {}
        branch = str(head.get("ref", ""))
        own = str((head.get("repo") or {}).get("full_name", "")).lower() == slug.lower()
        if not own or not branch.startswith(BUMP_PREFIX) or branch == keep:
            continue
        number = int(pr["number"])
        gh.call("POST", f"/repos/{slug}/issues/{number}/comments", {"body": comment})
        gh.call("PATCH", f"/repos/{slug}/pulls/{number}", {"state": "closed"})
        with suppress(GitHubError):  # já apagada ou sem permissão: o PR fechado já basta
            gh.call("DELETE", f"/repos/{slug}/git/refs/heads/{branch}")
        closed.append(number)
    return closed
