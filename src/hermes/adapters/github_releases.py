"""Tags Git e GitHub Releases da liberação (ADR 0013)."""

import re
from dataclasses import dataclass
from typing import Literal

from hermes.adapters.github import GitHubClient
from hermes.domain.release import version_taken

__all__ = ["Releases", "TagOutcome"]

TagOutcome = Literal["created", "exists", "conflict"]
_IMAGE = re.compile(r"@(sha256:[0-9a-f]{64})")
"""Digest no rodapé das notas que o Hermes escreve (``imagem `<nome>@sha256:...` ``)."""


@dataclass(frozen=True)
class Releases:
    """Tags e Releases de um repositório (``owner/nome``)."""

    gh: GitHubClient
    repo: str

    def tagged(self, tag: str) -> str | None:
        """Commit para onde a tag aponta (``None`` = a tag não existe)."""
        current = self.gh.get(f"/repos/{self.repo}/git/ref/tags/{tag}")
        if not isinstance(current, dict):
            return None
        return str((current.get("object") or {}).get("sha") or "")

    def tag_commit(self, tag: str, sha: str) -> TagOutcome:
        """Tag leve no commit. Já existente no mesmo commit é ``exists``; em outro, ``conflict``."""
        current = self.tagged(tag)
        if current is not None:
            return "conflict" if version_taken(current, sha) else "exists"
        self.gh.call(
            "POST", f"/repos/{self.repo}/git/refs", {"ref": f"refs/tags/{tag}", "sha": sha}
        )
        return "created"

    def has_release(self, tag: str) -> bool:
        """Existe Release desta tag? É o último passo da liberação."""
        return isinstance(self.gh.get(f"/repos/{self.repo}/releases/tags/{tag}"), dict)

    def released_digest(self, tag: str) -> str | None:
        """Digest da imagem do Release da tag (do rodapé das notas do Hermes; ``None`` = sem
        Release ou sem o rodapé)."""
        found = self.gh.get(f"/repos/{self.repo}/releases/tags/{tag}")
        if not isinstance(found, dict):
            return None
        match = _IMAGE.search(str(found.get("body") or ""))
        return match[1] if match else None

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
