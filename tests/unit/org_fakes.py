"""API da org em memória para os testes do ``hermes setup org``."""

from typing import Any

from hermes.adapters.github import GitHubClient
from hermes.domain.new_repo_request import LABELS
from hermes.domain.org_setup import GovernanceSpec, desired_org_ruleset, desired_tags_ruleset
from hermes.services.app_setup import GOVERNANCE, AppPlace


class FakeGitHub(GitHubClient):
    def __init__(self, state: dict[str, Any], token: str = "x") -> None:  # noqa: S107
        super().__init__(token=token)
        object.__setattr__(self, "state", state)
        object.__setattr__(self, "calls", [])
        object.__setattr__(self, "bodies", [])

    def get(self, path: str) -> Any:
        found = self.state.get(path)  # type: ignore[attr-defined]
        if found is None and "/git/commits/" in path:
            return {"tree": {"sha": "base"}}
        if isinstance(found, Exception):
            raise found
        return found

    def read_file(self, repo: str, path: str) -> tuple[str, str] | None:
        text = self.state.get(f"file:{repo}:{path}")  # type: ignore[attr-defined]
        return None if text is None else (text, "sha")

    def write_file(self, repo: str, path: str, content: str, message: str) -> None:
        self.calls.append(("WRITE", f"{repo}:{path}"))  # type: ignore[attr-defined]

    def call(self, method: str, path: str, body: Any = None) -> Any:
        self.calls.append((method, path))  # type: ignore[attr-defined]
        self.bodies.append(body)  # type: ignore[attr-defined]
        if method == "GET":
            return self.get(path)
        if "/git/" in path:
            return {"sha": f"{path.rsplit('/', 1)[1]}-novo"}
        return {"number": 9, "node_id": "n", "html_url": "https://example/9"}


def environment(branches: tuple[str, ...], path: str) -> dict[str, Any]:
    policies = [{"id": i, "name": b, "type": "branch"} for i, b in enumerate(branches, 1)]
    return {
        path: {
            "deployment_branch_policy": {
                "protected_branches": False,
                "custom_branch_policies": True,
            }
        },
        f"{path}/deployment-branch-policies?per_page=100": {"branch_policies": policies},
    }


def ready_app(repo: str, place: AppPlace, branches: tuple[str, ...] = ("main",)) -> dict[str, Any]:
    path = f"/repos/{repo}/environments/{place.environment}"
    return {
        **environment(branches, path),
        f"{path}/secrets/{place.secret}": {},
        f"{path}/variables/{place.client_id}": {},
        f"/repos/{repo}/actions/variables/{place.switch}": {"value": place.environment},
    }


def org_repo_ready() -> dict[str, Any]:
    spec = GovernanceSpec(0, True, False)
    return {
        "/repos/acme/.github": {"default_branch": "main"},
        "/repos/acme/.github/branches": [{"name": "main"}],
        "/repos/acme/.github/git/ref/heads/main": {"object": {"sha": "a" * 40}},
        "/repos/acme/.github/rulesets": [{"id": 2, "name": "hermes-org"}],
        "/repos/acme/.github/rulesets/2": desired_org_ruleset(spec),
        "/repos/acme/.github/labels?per_page=100&page=1": [{"name": name} for name in LABELS],
        "/repos/acme/hermes-engine": {"default_branch": "main"},
        "/repos/acme/hermes-engine/rulesets": [{"id": 3, "name": "hermes-tags"}],
        "/repos/acme/hermes-engine/rulesets/3": desired_tags_ruleset(),
        **ready_app("acme/.github", GOVERNANCE),
    }
