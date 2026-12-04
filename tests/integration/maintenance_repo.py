"""Repositório git real com uma linha ``release/api/1.2`` e a API do GitHub em memória.

main:  v1.2.0 (tag api/v1.2.0) ── feat não liberado ── fix (upstream)
linha:    └── fix (cherry-pick)  = PR #7
"""

import base64
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from hermes import __version__
from hermes.adapters.git import GitRepo
from hermes.adapters.github import GitHubClient
from hermes.adapters.github_prs import PullRequests
from hermes.adapters.yaml_loader import dump_yaml, load_yaml
from hermes.contracts.repo_config import HermesRepoConfig
from hermes.domain.branch_protection import desired_lines_ruleset
from hermes.domain.org_setup import GovernanceSpec, desired_ruleset
from hermes.domain.promotion import Origin, origin_path, overlay_path
from hermes.services.maintenance import Line, open_line
from tests.integration.test_cli import commit, git, write

BRANCH = "release/api/1.2"
D1, D2, D3 = ("sha256:" + c * 64 for c in "123")
IMAGE = "ghcr.io/acme/api"
TITLE = "fix(api): corrige login [INC-1]"
SPEC = GovernanceSpec(1, True, False)
HERMES_YML = f"""version: 2
produto: loja
ciclo:
  canais: [pull_request, merge_main, hotfix_pr]
  ambientes:
    - {{nome: dev}}
    - {{nome: prod, promove_de: dev, producao: true, aprovadores: [ana]}}
  hotfix: {{declarantes: [dora], aprovadores: [lia], exigir_incidente: true}}
  linhas_de_manutencao: true
seguranca: {{nivel: silver, modo: block}}
engine: {{ref: hermes/v{__version__}}}
"""


class FakeGitHub(GitHubClient):
    """API em memória: PRs, regras de branch, revisões e conteúdo gravado."""

    def __init__(self) -> None:
        super().__init__(token="x")
        for name, value in {
            "pulls": {},
            "by_commit": {},
            "rules": {
                "main": desired_ruleset(SPEC)["rules"],
                BRANCH: desired_lines_ruleset(SPEC)["rules"],
            },
            "reviews": {},
            "created": [],
            "written": {},
            "statuses": [],
            "main_yml": HERMES_YML,
        }.items():
            object.__setattr__(self, name, value)

    def add_pr(self, number: int, sha: str, author: str = "dora", **over: Any) -> None:
        pr = {
            "number": number,
            "title": TITLE,
            "user": {"login": author},
            "head": {"ref": "fix/login-1.2"},
            "base": {"ref": BRANCH},
            "merged": True,
            "merged_at": "2026-11-20T10:00:00Z",
            "merge_commit_sha": sha,
            **over,
        }
        self.pulls[number] = pr  # type: ignore[attr-defined]
        self.by_commit[sha] = [pr]  # type: ignore[attr-defined]

    def _graphql(self, body: Any) -> Any:
        """Autores: o do PR que gerou cada commit; o PR aberto só tem commit da automação."""
        bot = {"nodes": [{"user": {"login": "hermes-pat"}}]}
        commit = {"message": "x", "authors": bot, "committer": None}
        page = {"hasNextPage": False, "endCursor": None}
        commits = {"pageInfo": page, "nodes": [{"commit": commit}]}
        found: dict[str, Any] = {"pullRequest": {"commits": commits}}
        for name, sha in re.findall(r'(c\d+): object\(oid: "(\w+)"', body["query"]):
            people = [p["user"]["login"] for p in self.by_commit.get(sha, [])]  # type: ignore[attr-defined]
            found[name] = {"authors": {"nodes": [{"user": {"login": p}} for p in people]}}
        return {"data": {"repository": found}}

    def get(self, path: str) -> Any:
        if "/activity" in path:
            head = self.pulls[9]["head"]["sha"]  # type: ignore[attr-defined]
            return [{"actor": {"login": "hermes-pat"}, "after": head}]
        path = path.split("?", 1)[0].removeprefix("/repos/acme/loja")
        parts = path.strip("/").split("/")
        if parts[:2] == ["git", "commits"]:
            return {"tree": {"sha": "base"}}
        if parts[:2] == ["rules", "branches"]:
            return self.rules.get("/".join(parts[2:]))  # type: ignore[attr-defined]
        if parts[0] == "commits":
            return self.by_commit.get(parts[1], [])  # type: ignore[attr-defined]
        return self._pulls(path, parts)

    def _pulls(self, path: str, parts: list[str]) -> Any:
        if parts == ["pulls"]:
            return []
        if parts[0] == "pulls" and parts[-1] == "reviews":
            return self.reviews.get(int(parts[1]), [])  # type: ignore[attr-defined]
        if parts[0] == "pulls":
            return self.pulls.get(int(parts[1]))  # type: ignore[attr-defined]
        if path == "/contents/hermes.yml":
            text = self.main_yml  # type: ignore[attr-defined]
            return {"content": base64.b64encode(text.encode()).decode(), "sha": "s"}
        return None

    def call(self, method: str, path: str, body: Any = None) -> Any:
        if path == "/graphql":
            return self._graphql(body)
        if method == "POST" and path.endswith("/pulls"):
            self.created.append(body)  # type: ignore[attr-defined]
            return {"number": 50, "node_id": "n", "html_url": "https://example/pr/50"}
        if path.endswith("/git/trees"):
            files = {e["path"]: e.get("content") for e in body["tree"]}
            self.written.update(files)  # type: ignore[attr-defined]
            return {"sha": "arvore"}
        if path.endswith("/git/commits"):
            self.written["parents"] = body["parents"]  # type: ignore[attr-defined]
            return {"sha": "c" * 40}
        if "/statuses/" in path:
            self.statuses.append((body["context"], body["state"]))  # type: ignore[attr-defined]
        if method == "POST" and path.endswith("/git/refs"):
            self.written["ref"] = body  # type: ignore[attr-defined]
        return {}


@dataclass
class Repo:
    root: Path
    gh: FakeGitHub = field(default_factory=FakeGitHub)
    born: str = ""
    upstream: str = ""
    main: str = ""
    fixed: str = ""

    @property
    def git(self) -> GitRepo:
        return GitRepo(self.root)

    @property
    def prs(self) -> PullRequests:
        return PullRequests(self.gh, "acme/loja")

    def sync(self) -> None:
        """Como o checkout com ``fetch-depth: 0``: as branches viram ``origin/...``."""
        for branch in git(
            self.root, "for-each-ref", "--format=%(refname:short)", "refs/heads"
        ).splitlines():
            git(self.root, "update-ref", f"refs/remotes/origin/{branch}", branch)

    def line(self, head: str | None = None, main: str | None = None) -> Line:
        found, problems = open_line(
            self.git, BRANCH, main or self.git.resolve("main"), head or self.fixed, True
        )
        assert found is not None, problems
        return found

    def config(self) -> HermesRepoConfig:
        return HermesRepoConfig.model_validate(load_yaml(HERMES_YML, "hermes.yml"))

    def on_main(self, message: str, **files: str) -> str:
        return self.on("main", message, files)

    def on(self, branch: str, message: str, files: dict[str, str]) -> str:
        git(self.root, "checkout", "-q", branch)
        for path, text in files.items():
            write(self.root, path.replace("__", "/"), text)
        sha = commit(self.root, message)
        self.sync()
        return sha

    def production(self, version: str, commit_sha: str, digest: str = D1) -> str:
        """Overlay e origem de prod na main, como o Hermes grava."""
        origin = Origin("api", IMAGE, digest, commit_sha, None, True, version=version)
        overlay = {"images": [{"name": IMAGE, "digest": digest}]}
        return self.on(
            "main",
            "hermes: promover prod",
            {
                overlay_path("api", "prod"): dump_yaml(overlay),
                origin_path("api", "prod"): dump_yaml(origin.to_doc()),
            },
        )

    def pick(self, message: str, files: dict[str, str], number: int = 7) -> str:
        """Commit na linha com o PR correspondente já mergeado."""
        sha = self.on(BRANCH, message, files)
        self.gh.add_pr(number, sha)
        return sha


def message(upstream: str, title: str = TITLE) -> str:
    return f"{title} (#7)\n\n(cherry picked from commit {upstream})"


def build(root: Path) -> Repo:
    """Cenário do topo do módulo, com a produção em 1.2.0 (o nascimento da linha)."""
    git(root, "init", "-q", "-b", "main")
    git(root, "config", "user.email", "dev@example.com")
    git(root, "config", "user.name", "dev")
    repo = Repo(root)
    files = {
        "hermes.yml": HERMES_YML,
        ".github/workflows/hermes.yml": "on: {push: {branches: [main, 'release/**']}}\n",
        "shared/libraries/core/Core.csproj": "<Project/>\n",
        "apps/backend/api/Api.csproj": '<Project><ProjectReference Include="../../../shared/'
        'libraries/core/Core.csproj"/></Project>\n',
        "apps/backend/api/Login.cs": "login v1\n",
        "apps/backend/web/Web.csproj": "<Project/>\n",
    }
    write(root, "README.md")
    commit(root, "chore: inicio")
    repo.born = repo.on("main", "feat(api): primeira", files)
    git(root, "tag", "api/v1.2.0")
    git(root, "branch", BRANCH)
    repo.on_main("feat(api): ainda nao liberado", apps__backend__api__Novo="novo\n")
    repo.upstream = repo.on_main(TITLE, **{"apps__backend__api__Login.cs": "login v2\n"})
    repo.production("1.2.0", repo.born)
    repo.fixed = repo.pick(message(repo.upstream), {"apps/backend/api/Login.cs": "login v2\n"})
    repo.main = repo.git.resolve("main")
    return repo
