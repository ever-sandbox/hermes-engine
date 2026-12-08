"""Issues de um repositório: achar a que já existe (por marcador) e abrir uma nova."""

from collections.abc import Sequence
from dataclasses import dataclass
from urllib.parse import quote

from hermes.adapters.github import GitHubClient, GitHubError

__all__ = ["Issues"]

_UNPROCESSABLE = 422
"""Etiqueta que já existe, ou pessoa que não pode receber a issue."""


@dataclass(frozen=True)
class Issues:
    """Issues de ``repo`` (``owner/nome``)."""

    gh: GitHubClient
    repo: str

    def find(self, label: str, marker: str) -> str | None:
        """URL da issue (aberta ou fechada) com ``label`` cujo corpo tem ``marker``."""
        path = f"/repos/{self.repo}/issues?state=all&labels={quote(label, safe='')}"
        for issue in self.gh.get_all(path) or []:
            if marker in str(issue.get("body") or ""):
                return str(issue.get("html_url", ""))
        return None

    def ensure_label(self, label: str, color: str, description: str) -> None:
        """Cria a etiqueta; se ela já existe, nada muda."""
        body = {"name": label, "color": color, "description": description}
        try:
            self.gh.call("POST", f"/repos/{self.repo}/labels", body)
        except GitHubError as exc:
            if exc.status != _UNPROCESSABLE:
                raise

    def create(self, title: str, body: str, labels: Sequence[str], assignees: Sequence[str]) -> str:
        """Abre a issue e devolve a URL. Quem não pode receber a issue (bot, sem acesso) fica
        de fora: a issue abre sem responsável, e o corpo já cita a pessoa."""
        data = {"title": title, "body": body, "labels": list(labels)}
        try:
            found = self.gh.call(
                "POST", f"/repos/{self.repo}/issues", {**data, "assignees": list(assignees)}
            )
        except GitHubError as exc:
            if exc.status != _UNPROCESSABLE or not assignees:
                raise
            found = self.gh.call("POST", f"/repos/{self.repo}/issues", data)
        return str((found or {}).get("html_url", ""))
