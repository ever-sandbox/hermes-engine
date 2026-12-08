"""Histórico da main pela API do GitHub (sem clone): commits, tamanho de cada um e idade do PR."""

from datetime import UTC, datetime
from urllib.parse import quote

from hermes.adapters.github import GitHubClient, GitHubError

__all__ = ["commit_numstat", "main_commits", "pr_started"]


def _stamp(text: str) -> int:
    return int(datetime.fromisoformat(text.replace("Z", "+00:00")).astimezone(UTC).timestamp())


def main_commits(
    gh: GitHubClient, slug: str, branch: str, since: int
) -> list[tuple[str, int, str]]:
    """(sha, data do commit, assunto) da branch desde ``since``, do mais antigo ao mais novo."""
    iso = datetime.fromtimestamp(since, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    found = gh.get_all(f"/repos/{slug}/commits?sha={quote(branch, safe='')}&since={iso}") or []
    commits = [
        (
            str(c["sha"]),
            _stamp(str(c["commit"]["committer"]["date"])),
            str(c["commit"]["message"]).split("\n", 1)[0],
        )
        for c in found
    ]
    return sorted(commits, key=lambda c: c[1])


def commit_numstat(gh: GitHubClient, slug: str, sha: str) -> list[tuple[str, int | None]]:
    """(arquivo, linhas acrescentadas + removidas) do commit, como o ``git diff --numstat``."""
    found = gh.get(f"/repos/{slug}/commits/{sha}") or {}
    return [
        (str(f["filename"]), int(f.get("additions", 0)) + int(f.get("deletions", 0)))
        for f in found.get("files") or []
    ]


def pr_started(gh: GitHubClient, slug: str, number: int) -> int | None:
    """Data de autoria do commit mais antigo do PR; ``None`` se não deu para ler."""
    try:
        commits = gh.get_all(f"/repos/{slug}/pulls/{number}/commits") or []
    except GitHubError:
        return None
    dates = [
        _stamp(str(c["commit"]["author"]["date"]))
        for c in commits
        if (c.get("commit") or {}).get("author", {}).get("date")
    ]
    return min(dates) if dates else None
