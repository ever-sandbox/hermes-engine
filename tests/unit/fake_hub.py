"""GitHub em memória: branches, conteúdo, PRs e queda na enésima escrita."""

import base64
from collections.abc import Mapping
from typing import Any
from urllib.parse import parse_qs, unquote, urlsplit

from hermes.adapters.github import GitHubClient, GitHubError

REPO = "acme/servico"


class FakeHub(GitHubClient):
    """Só o que o Hermes usa para abrir PRs."""

    def __init__(self, main: Mapping[str, str] | None = None) -> None:
        super().__init__("t")
        self.__dict__.update(
            main=dict(main or {}),
            branches={},
            bases={},
            final={},
            pulls=[],
            writes=[],
            fail_at=0,
            commits={},
            objects={},
            states={},
            messages={},
            pushers={},
            before_write=None,
            heads={},
            descriptions={},
            commit_pulls={},
            issues=[],
            labels=set(),
        )

    def call(self, method: str, path: str, body: Mapping[str, Any] | None = None) -> Any:  # noqa: C901, PLR0911, PLR0912
        if method == "GET":
            return self.get(path)
        if self.before_write is not None:
            self.before_write(method, path)
        self.writes.append((method, path))
        if len(self.writes) == self.fail_at:
            msg = "queda simulada"
            raise GitHubError(msg)
        route = urlsplit(path).path.removeprefix(f"/repos/{REPO}")
        data = dict(body or {})
        if route == "/graphql" and "commits(first" in data.get("query", ""):
            return self._graphql_commits(data["variables"]["number"])
        if route == "/graphql":
            return {"data": {}}
        if method == "POST" and route in ("/issues", "/labels"):
            return self._issue_write(route, data)
        if method == "POST" and route == "/git/refs":
            return self._new_ref(data["ref"].removeprefix("refs/heads/"), data["sha"])
        if "/git/refs/heads/" in route:
            return self._ref(method, route.split("/git/refs/heads/", 1)[1], data)
        if route in ("/git/trees", "/git/commits"):
            return self._object(route, data)
        if method == "POST" and route == "/pulls":
            return self._open(data)
        if method == "PATCH" and route.startswith("/pulls/"):
            pr = self._pull(int(route.rsplit("/", 1)[1]))
            pr.update({k: v for k, v in data.items() if k in {"title", "body", "state"}})
            return pr
        return {}

    def _new_ref(self, branch: str, sha: str) -> Any:
        if branch in self.branches:
            msg = "HTTP 422 Reference already exists"
            raise GitHubError(msg, 422)
        self._point(branch, sha)
        return {}

    def _files_of(self, sha: str) -> dict[str, str]:
        """Arquivos de um commit: criado pela API ou a main (os demais)."""
        return dict(self.objects.get(sha, self.main))

    def _point(self, branch: str, sha: str) -> None:
        self.heads[branch] = sha
        self.branches[branch] = self._files_of(sha)
        self.bases[branch] = dict(self.main)
        self.messages[branch] = list(self.messages.get(sha, []))
        self.commits[branch] = len(self.messages[branch])

    def _object(self, route: str, data: dict[str, Any]) -> Any:
        sha = f"o{len(self.objects)}"
        if route == "/git/trees":
            files = self._files_of(data["base_tree"].removeprefix("tree-"))
            for entry in data["tree"]:
                if "content" in entry:
                    files[entry["path"]] = entry["content"]
                else:
                    files.pop(entry["path"])
            self.objects[sha] = files
            return {"sha": f"tree-{sha}"}
        assert set(data) == {"message", "tree", "parents"}  # autoria e assinatura são do token
        self.objects[sha] = self._files_of(data["tree"].removeprefix("tree-"))
        self.messages[sha] = [*self.messages.get(data["parents"][0], []), data["message"]]
        return {"sha": sha}

    def _ref(self, method: str, branch: str, data: dict[str, Any]) -> Any:
        if method == "DELETE":
            self.branches.pop(branch, None)
            return {}
        old, new = self.heads.get(branch), data["sha"]
        if not data["force"] and len(self.messages[new]) != len(self.messages[branch]) + 1:
            msg = f"HTTP 422 Update is not a fast forward ({old})"
            raise GitHubError(msg, 422)
        bases = self.bases.get(branch)
        self._point(branch, new)
        if not data["force"] and bases is not None:
            self.bases[branch] = bases
        return {}

    def merge(self, number: int) -> dict[str, str | None]:
        """Squash do PR: arquivos que ele muda (conflito com a main falha, como no GitHub)."""
        pr = self._pull(number)
        branch = pr["head"]["ref"]
        files, base = self.branches.pop(branch), self.bases[branch]
        self.final[branch] = files
        changed = {p: files.get(p) for p in {*files, *base} if files.get(p) != base.get(p)}
        for path, text in changed.items():
            assert self.main.get(path) in (base.get(path), text), f"conflito em {path}"
        pr.update(state="closed", merged_at="2026-12-01T00:00:00Z", merged=True)
        return changed

    def _open(self, data: dict[str, Any]) -> Any:
        own = [p for p in self.pulls if p["head"]["repo"] == {"full_name": REPO}]
        if any(p["head"]["ref"] == data["head"] and p["state"] == "open" for p in own):
            msg = "HTTP 422 A pull request already exists"
            raise GitHubError(msg, 422)
        return self.add_pull(data["head"], title=data["title"], body=data["body"])

    def add_pull(self, branch: str, repo: str | None = REPO, **extra: Any) -> dict[str, Any]:
        number = len(self.pulls) + 1
        pr: dict[str, Any] = {
            "number": number,
            "node_id": f"n{number}",
            "html_url": f"https://example/pr/{number}",
            "state": "open",
            "head": {"ref": branch, "repo": {"full_name": repo} if repo else None},
            **extra,
        }
        self.pulls.append(pr)
        return pr

    def _pull(self, number: int) -> dict[str, Any]:
        return next(p for p in self.pulls if p["number"] == number)

    def open_branches(self) -> list[str]:
        return [p["head"]["ref"] for p in self.pulls if p["state"] == "open"]

    def get(self, path: str) -> Any:  # noqa: C901, PLR0911, PLR0912
        url = urlsplit(path)
        route, query = url.path.removeprefix(f"/repos/{REPO}"), parse_qs(url.query)
        if route == "/pulls":
            return self._list(query)
        if route.startswith("/git/ref/heads/"):
            branch = route.removeprefix("/git/ref/heads/")
            return {"object": {"sha": self._head(branch)}} if branch in self.branches else None
        if route.startswith("/git/matching-refs/heads/"):
            prefix = route.removeprefix("/git/matching-refs/heads/")
            return [{"ref": f"refs/heads/{b}"} for b in self.branches if b.startswith(prefix)]
        if route.startswith("/contents/"):
            ref = query["ref"][0]
            files = self.branches.get(ref) if ref in self.branches else self._files_of(ref)
            text = files.get(route.removeprefix("/contents/"))
            if text is None:
                return None
            return {"sha": "s", "content": base64.b64encode(text.encode()).decode()}
        if route.startswith("/compare/"):
            return self._compare(unquote(route.split("...", 1)[1]))
        if route == "/activity":
            return self._activity(unquote(query["ref"][0]).removeprefix("refs/heads/"))
        if route.startswith("/pulls/") and route.endswith("/commits"):
            return [
                {"commit": {"message": m}} for m in self.commit_messages(int(route.split("/")[2]))
            ]
        if route.startswith("/git/commits/"):
            return {"tree": {"sha": "tree-" + route.removeprefix("/git/commits/")}}
        if route.startswith("/commits/") and route.endswith("/status"):
            state = self.states.get(route.split("/")[2])
            text = self.descriptions.get(route.split("/")[2])
            found = {"context": "Hermes CI", "state": state, "description": text}
            return {"statuses": [found] if state else []}
        if route.startswith("/commits/") and route.endswith("/pulls"):
            return self.commit_pulls.get(route.split("/")[2], [])
        if route == "/issues":
            label = unquote(query["labels"][0])
            return [i for i in self.issues if label in i["labels"]]
        if route.endswith("/files"):
            return self._files(int(route.split("/")[2]))
        if not route.startswith("/pulls/"):
            return None
        pr = self._pull(int(route.split("/")[2]))
        return {"user": {"login": "bot"}, **pr, "head": {"sha": "h", **pr["head"]}}

    def _issue_write(self, route: str, data: dict[str, Any]) -> Any:
        """Issue nova (quem não é colaborador não recebe: 422) e etiqueta (repetida: 422)."""
        if route == "/labels":
            if data["name"] in self.labels:
                raise GitHubError("HTTP 422 already_exists", 422)
            self.labels.add(data["name"])
            return data
        if any(a.endswith("[bot]") or a == "estranho" for a in data.get("assignees", [])):
            raise GitHubError("HTTP 422 cannot assign", 422)
        url = f"https://example/issues/{len(self.issues) + 1}"
        self.issues.append({**data, "html_url": url})
        return {"html_url": url}

    def _head(self, branch: str) -> str:
        """Head da branch; o teste pode ter mudado os arquivos dela à mão (push de alguém)."""
        sha = self.heads[branch]
        if self._files_of(sha) != self.branches[branch] and sha in self.objects:
            pushed = f"{sha}+"
            self.objects[pushed] = dict(self.branches[branch])
            self.messages[pushed] = list(self.messages[branch])
            self.heads[branch] = sha = pushed
        return str(sha)

    def commit_messages(self, number: int) -> list[str]:
        return list(self.messages.get(self._pull(number)["head"]["ref"], []))

    def _graphql_commits(self, number: int) -> Any:
        nodes = [
            {"commit": {"message": m, "authors": {"nodes": []}, "committer": None}}
            for m in self.commit_messages(number)
        ]
        page = {"hasNextPage": False, "endCursor": None}
        found = {"commits": {"pageInfo": page, "nodes": nodes}}
        return {"data": {"repository": {"pullRequest": found}}}

    def _activity(self, branch: str) -> Any:
        people = ["bot", *self.pushers.get(branch, [])]
        heads = (p["head"] for p in self.pulls if p["head"]["ref"] == branch)
        sha = next((h["sha"] for h in heads if "sha" in h), "h")
        return [{"actor": {"login": p}, "after": sha, "activity_type": "push"} for p in people]

    def _list(self, query: dict[str, list[str]]) -> Any:
        page, size = int(query.get("page", ["1"])[0]), int(query.get("per_page", ["30"])[0])
        pulls = [p for p in self.pulls if query["state"][0] in ("all", p["state"])]
        if "head" in query:
            branch = query["head"][0].split(":", 1)[1]
            pulls = [p for p in pulls if p["head"]["ref"] == branch]
        return pulls[(page - 1) * size : page * size]

    def _compare(self, branch: str) -> Any:
        status = "ahead" if self.commits[branch] else "identical"
        return {"status": status, "files": self._diff(branch)}

    def _files(self, number: int) -> Any:
        return self._diff(self._pull(number)["head"]["ref"])

    def _diff(self, branch: str) -> list[dict[str, str]]:
        files = self.branches.get(branch, self.final.get(branch, self.main))
        base = self.bases.get(branch, self.main)
        names = sorted(set(files) | set(base))
        return [
            {"filename": n, "status": "modified" if n in files else "removed"}
            for n in names
            if files.get(n) != base.get(n)
        ]
