"""Tags Git e GitHub Releases da liberação (ADR 0013)."""

from dataclasses import dataclass
from typing import Literal

from hermes.adapters.github import GitHubClient

__all__ = ["Releases", "TagOutcome"]

TagOutcome = Literal["created", "exists", "conflict"]


@dataclass(frozen=True)
class Releases:
    """Tags e Releases de um repositório (``owner/nome``)."""

    gh: GitHubClient
    repo: str

    def tag_commit(self, tag: str, sha: str) -> TagOutcome:
        """Tag leve no commit. Já existente no mesmo commit é ``exists``; em outro, ``conflict``."""
        current = self.gh.get(f"/repos/{self.repo}/git/ref/tags/{tag}")
        if isinstance(current, dict):
            same = (current.get("object") or {}).get("sha") == sha
            return "exists" if same else "conflict"
        self.gh.call(
            "POST", f"/repos/{self.repo}/git/refs", {"ref": f"refs/tags/{tag}", "sha": sha}
        )
        return "created"

    def has_release(self, tag: str) -> bool:
        """Existe Release desta tag? É o último passo da liberação."""
        return isinstance(self.gh.get(f"/repos/{self.repo}/releases/tags/{tag}"), dict)

    def create_release(self, tag: str, name: str, body: str) -> str:
        """Release da tag (idempotente); devolve a URL."""
        found = self.gh.get(f"/repos/{self.repo}/releases/tags/{tag}")
        if isinstance(found, dict):
            return str(found.get("html_url", ""))
        created = self.gh.call(
            "POST",
            f"/repos/{self.repo}/releases",
            {"tag_name": tag, "name": name, "body": body, "make_latest": "false"},
        )
        return str(created.get("html_url", ""))
