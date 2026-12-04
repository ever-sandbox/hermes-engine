"""GitHub Deployments do repositório: o que o CD diz ter implantado (ADR 0031). Só leitura."""

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote

from hermes.adapters.github import GitHubClient
from hermes.domain.deployments import Deployment, latest_state

__all__ = ["RECENT", "Deployments"]

RECENT = 30
"""Deployments mais novos de cada ambiente lidos a cada consulta (o do commit é um dos últimos)."""


def _deployment(raw: Any, statuses: list[Any]) -> Deployment:
    states = [str(s.get("state", "")) for s in statuses if isinstance(s, dict)]
    state = latest_state(states)
    shown = next((s for s in statuses if isinstance(s, dict) and s.get("state") == state), {})
    url = shown.get("log_url") or shown.get("target_url") or shown.get("environment_url") or ""
    return Deployment(
        int(raw["id"]),
        str(raw.get("sha", "")),
        str(raw.get("environment", "")),
        state,
        str(shown.get("description") or "")[:200],
        str(url),
    )


@dataclass(frozen=True)
class Deployments:
    """Leitura dos Deployments e dos estados deles (precisa de ``deployments: read``)."""

    gh: GitHubClient
    repo: str

    def recent(self, names: Iterable[str], wanted: Callable[[str], bool]) -> list[Deployment]:
        """Deployments mais novos dos ambientes ``names`` cujo commit interessa (``wanted``).

        Só os que interessam têm os estados lidos: uma chamada a mais por deployment."""
        found: list[Deployment] = []
        for name in names:
            path = f"/repos/{self.repo}/deployments?environment={quote(name, safe='')}"
            listed = self.gh.get(f"{path}&per_page={RECENT}") or []
            for raw in listed:
                if not isinstance(raw, dict) or not wanted(str(raw.get("sha", ""))):
                    continue
                route = f"/repos/{self.repo}/deployments/{raw['id']}/statuses?per_page={RECENT}"
                found.append(_deployment(raw, self.gh.get(route) or []))
        return found
