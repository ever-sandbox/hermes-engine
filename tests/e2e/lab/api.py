"""API REST e GraphQL do "GitHub" sobre o ``Hub``: só o que o Hermes chama.

Rota desconhecida é 404 com aviso em ``unknown``, e os testes conferem que a lista está vazia:
chamada nova do engine aparece em vez de passar por "não existe".
"""

import base64
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import parse_qs, unquote, urlsplit

from tests.e2e.lab.graphql import answer
from tests.e2e.lab.hub import ORG_REPO, REPO, Hub, Json, RefusedError, now
from tests.e2e.lab.permissions import Token, check

_CONTENTS = "/contents/"


@dataclass
class Api:
    """Uma chamada já autenticada vira leitura ou mudança no ``Hub``."""

    hub: Hub
    tokens: dict[str, Token] = field(default_factory=dict)
    unknown: list[str] = field(default_factory=list)
    denied: list[str] = field(default_factory=list)
    on_read: Callable[[str], None] | None = None
    """Vê cada leitura do repositório (rota), como o CD que reage ao que o Hermes pergunta."""

    def handle(self, method: str, target: str, token: str, body: Json) -> tuple[int, Any]:
        """(código HTTP, JSON)."""
        url = urlsplit(target)
        query = {k: v[0] for k, v in parse_qs(url.query).items()}
        known = self.tokens.get(token)
        if known is None:
            return 401, {"message": "Bad credentials"}
        try:
            with self.hub.lock:
                return 200, self._route(known, method, unquote(url.path), query, body)
        except RefusedError as exc:
            if exc.status == 403:
                self.denied.append(f"{method} {url.path}: {exc}")
            return exc.status, {"message": str(exc)}

    def _route(self, token: Token, method: str, path: str, query: Json, body: Json) -> Any:
        if path == "/graphql":
            return answer(self.hub, token, body)
        if path == "/installation/token" and method == "DELETE":
            self.tokens.pop(token.value, None)  # revogado: não serve mais
            return None
        if path.startswith("/orgs/"):
            return self._team(token, path)
        if path.startswith(f"/repos/{ORG_REPO}/"):
            return self._org(token, path.removeprefix(f"/repos/{ORG_REPO}"))
        if not path.startswith(f"/repos/{REPO}/"):
            self.unknown.append(f"{method} {path}")
            raise RefusedError(404, "Not Found")
        if "loja" not in token.repos:
            raise RefusedError(404, "Not Found")
        route = path.removeprefix(f"/repos/{REPO}")
        try:
            check(token, method, route)
        except RefusedError as exc:
            if exc.status == 404:
                self.unknown.append(f"{method} {path}")
            raise
        if method == "GET":
            return self._get(route, query.copy())
        return self._write(token, method, route, body)

    # ------------------------------------------------------------------ org

    def _team(self, token: Token, path: str) -> Any:
        match = re.fullmatch(r"/orgs/(\w+)/teams/([^/]+)/(memberships/([^/]+)|members)", path)
        if match is None:
            self.unknown.append(f"GET {path}")
            raise RefusedError(404, "Not Found")
        if not token.has("members", "read"):
            raise RefusedError(403, "Resource not accessible by integration (members: read)")
        people = self.hub.teams.get(match[2])
        if people is None:
            raise RefusedError(404, "Not Found")
        if match[3] == "members":
            return [{"login": p} for p in people]
        if match[4] in people:
            return {"state": "active"}
        raise RefusedError(404, "Not Found")

    def _org(self, token: Token, route: str) -> Json:
        hidden = self.hub.org_private and ".github" not in token.repos
        if hidden or not self.hub.org_readable or not route.startswith(_CONTENTS):
            raise RefusedError(404, "Not Found")
        return self._content(self.hub.org, "main", route.removeprefix(_CONTENTS))

    @staticmethod
    def _content(store: Any, ref: str, path: str) -> Json:
        rev = store.rev(f"refs/heads/{ref}") or store.rev(ref)
        text = store.read(rev, path) if rev else None
        if rev is None or text is None:
            raise RefusedError(404, "Not Found")
        encoded = base64.encodebytes(text.encode()).decode()
        return {"type": "file", "path": path, "sha": store.blob(rev, path), "content": encoded}

    # ------------------------------------------------------------------ leitura

    def _get(self, route: str, query: Json) -> Any:
        if self.on_read is not None:
            self.on_read(route)
        if route.startswith(_CONTENTS):
            ref = query.get("ref", "main")
            return self._content(self.hub.repo, ref, route.removeprefix(_CONTENTS))
        for prefix, reader in (
            ("/git/", self._git),
            ("/pulls", self._pulls),
            ("/commits/", self._commit),
            ("/issues/", self._issue),
        ):
            if route.startswith(prefix):
                return reader(route.removeprefix(prefix), query)
        return self._other(route, query)

    def _other(self, route: str, query: Json) -> Any:
        if route.startswith("/deployments"):
            return self._deployments(route.removeprefix("/deployments"), query)
        if route.startswith("/compare/"):
            return self._compare(route.removeprefix("/compare/"))
        if route == "/activity":
            found = [a for a in self.hub.state["activity"] if a["ref"] == query.get("ref")]
            return found[: int(query.get("per_page", 30))]
        if route.startswith("/rules/branches/"):
            return _page(self.hub.rules_of(route.removeprefix("/rules/branches/")), query)
        if route.startswith("/releases/tags/"):
            tag = route.removeprefix("/releases/tags/")
            found = [r for r in self.hub.state["releases"] if r["tag_name"] == tag]
            if found:
                return found[0]
        raise RefusedError(404, "Not Found")

    def _deployments(self, rest: str, query: Json) -> Any:
        """Do mais novo para o mais antigo, como a API (filtro por ``environment`` e ``sha``)."""
        every: list[Json] = self.hub.state["deployments"]
        if not rest:
            found = [
                {k: v for k, v in d.items() if k != "statuses"}
                for d in reversed(every)
                if all(d[k] == query[k] for k in ("environment", "sha") if k in query)
            ]
            return _page(found, query)
        match = re.fullmatch(r"/(\d+)/statuses", rest)
        deployment = next((d for d in every if match and d["id"] == int(match[1])), None)
        if deployment is None:
            raise RefusedError(404, "Not Found")
        return _page(list(reversed(deployment["statuses"])), query)

    def _git(self, rest: str, query: Json) -> Any:
        repo = self.hub.repo
        if rest.startswith("ref/"):
            sha = repo.rev(f"refs/{rest.removeprefix('ref/')}")
            if sha is None:
                raise RefusedError(404, "Not Found")
            return _ref(f"refs/{rest.removeprefix('ref/')}", sha)
        if rest.startswith("matching-refs/"):
            found = repo.starting_with(f"refs/{rest.removeprefix('matching-refs/')}")
            return _page([_ref(n, s) for n, s in sorted(found.items())], query)
        kind, _, name = rest.partition("/")
        sha = repo.rev(name)
        if sha is None or kind not in {"commits", "trees"}:
            raise RefusedError(404, "Not Found")
        if kind == "commits":
            return {"sha": sha, "tree": {"sha": repo.tree(sha)}, "message": repo.message(sha)}
        return {"sha": repo.tree(sha), "truncated": False, "tree": self._entries(sha, query)}

    def _entries(self, sha: str, query: Json) -> list[Json]:
        flags = ["-r", "-t"] if query.get("recursive") else []
        out = self.hub.repo.git("ls-tree", *flags, sha)
        rows = (line.split("\t") for line in out.splitlines())
        found = []
        for meta, path in rows:
            mode, kind, blob = meta.split()
            found.append({"path": path, "mode": mode, "type": kind, "sha": blob})
        return found

    def _pulls(self, rest: str, query: Json) -> Any:
        hub = self.hub
        if not rest:
            return _page(self._listed(query), query)
        number, _, what = rest.strip("/").partition("/")
        pr = hub.pull(int(number))
        if not what:
            return hub.view(pr)
        if what == "files":
            rows = [{"filename": p, "status": s} for s, p in hub.files(pr)]
            return _page(rows, query)
        if what == "reviews":
            return _page(hub.state["reviews"].get(number, []), query)
        if what == "commits":
            shas = hub.repo.commits(hub.base_of(pr), hub.head_sha(pr))
            rows = [{"sha": s, "commit": {"message": hub.repo.message(s)}} for s in shas]
            return _page(rows, query)
        raise RefusedError(404, "Not Found")

    def _listed(self, query: Json) -> list[Json]:
        state, head = query.get("state", "open"), query.get("head", "")
        found = [
            p
            for p in reversed(self.hub.state["pulls"])
            if state in ("all", p["state"]) and head in ("", f"acme:{p['branch']}")
        ]
        return [self.hub.view(p) for p in found]

    def _commit(self, rest: str, query: Json) -> Any:
        ref, _, what = rest.rpartition("/")
        sha = self.hub.repo.rev(ref)
        if sha is None:
            raise RefusedError(404, "Not Found")
        if what == "pulls":
            pulls = [self.hub.view(p) for p in self.hub.state["pulls"]]
            linked = [p for p in pulls if sha in (p["merge_commit_sha"], p["head"]["sha"])]
            return _page(linked, query)
        latest: dict[str, Json] = {}
        for status in self.hub.state["statuses"].get(sha, []):
            latest[status["context"]] = status
        return {"sha": sha, "statuses": list(latest.values())}

    def _issue(self, rest: str, query: Json) -> Any:
        number, _, what = rest.partition("/")
        if what not in {"comments", "events"}:
            raise RefusedError(404, "Not Found")
        return _page(self.hub.state[what].get(number, []), query)

    def _compare(self, spec: str) -> Json:
        repo = self.hub.repo
        left, _, right = spec.partition("...")
        base, head = repo.rev(left), repo.tip(right) or repo.rev(right)
        if base is None or head is None:
            raise RefusedError(404, "Not Found")
        ahead, behind = repo.ancestor(base, head), repo.ancestor(head, base)
        status = {(True, True): "identical", (True, False): "ahead", (False, True): "behind"}
        files = [{"filename": p, "status": s} for s, p in repo.changes(base, head)]
        return {"status": status.get((ahead, behind), "diverged"), "files": files}

    # ------------------------------------------------------------------ escrita

    def _write(self, token: Token, method: str, route: str, body: Json) -> Any:
        if route.startswith(_CONTENTS):
            return self._put(token, method, route.removeprefix(_CONTENTS), body)
        if route.startswith("/git/"):
            return self._write_git(token, method, route.removeprefix("/git/"), body)
        if route.startswith("/pulls"):
            return self._write_pull(token, method, route.removeprefix("/pulls"), body)
        if route.startswith("/issues/"):
            return self._write_issue(token, method, route.removeprefix("/issues/"), body)
        return self._write_other(token, route, body)

    def _write_other(self, token: Token, route: str, body: Json) -> Any:
        if route.startswith("/statuses/"):
            status = {**body, "created_at": now(), "creator": {"login": token.login}}
            sha = route.removeprefix("/statuses/")
            self.hub.state["statuses"].setdefault(sha, []).append(status)
            return status
        if route == "/releases":
            return self._release(body)
        if route.startswith("/deployments"):
            return self._deploy(token, route.removeprefix("/deployments"), body)
        raise RefusedError(404, "Not Found")

    def _deploy(self, token: Token, rest: str, body: Json) -> Json:
        """``POST /deployments`` e ``POST /deployments/{id}/statuses``: o que o CD faz."""
        hub = self.hub
        if not rest:
            sha = hub.repo.rev(str(body["ref"]))
            if sha is None:
                raise RefusedError(422, "No ref found")
            found: Json = {"id": hub.next_id(), "sha": sha, "ref": body["ref"]}
            found |= {"environment": body.get("environment", "production"), "statuses": []}
            found |= {"creator": {"login": token.login}, "created_at": now()}
            hub.state["deployments"].append(found)
            return {k: v for k, v in found.items() if k != "statuses"}
        match = re.fullmatch(r"/(\d+)/statuses", rest)
        every: list[Json] = hub.state["deployments"]
        deployment = next((d for d in every if match and d["id"] == int(match[1])), None)
        if deployment is None:
            raise RefusedError(404, "Not Found")
        status = {k: body[k] for k in ("state", "description", "log_url") if k in body}
        status |= {"id": hub.next_id(), "creator": {"login": token.login}}
        deployment["statuses"].append(status)
        return status

    def _release(self, body: Json) -> Json:
        if self.hub.repo.rev(f"refs/tags/{body['tag_name']}") is None:
            raise RefusedError(422, "tag inexistente")
        url = f"https://github.com/{REPO}/releases/tag/{body['tag_name']}"
        release = {**body, "html_url": url}
        self.hub.state["releases"].append(release)
        return release

    def _guard(self, ref: str) -> None:
        """Branch protegida não aceita escrita direta."""
        branch = ref.removeprefix("refs/heads/")
        if ref.startswith("refs/heads/") and self.hub.rules_of(branch):
            raise RefusedError(422, f"Repository rule violations found: {branch}")

    def _put(self, token: Token, method: str, path: str, body: Json) -> Json:
        hub, branch = self.hub, str(body.get("branch", "main"))
        ref, tip = f"refs/heads/{branch}", hub.repo.tip(branch)
        self._guard(ref)
        if tip is None:
            raise RefusedError(404, f"Branch {branch} not found")
        current = hub.repo.blob(tip, path)
        if current != body.get("sha"):
            raise RefusedError(409 if body.get("sha") else 422, f"{path} does not match {current}")
        text = None if method == "DELETE" else base64.b64decode(body["content"]).decode()
        sha = hub.repo.commit_files(tip, {path: text}, body["message"], token.login)
        hub.move(ref, sha, token.login)
        return {"commit": {"sha": sha}}

    def _write_git(self, token: Token, method: str, rest: str, body: Json) -> Any:
        hub = self.hub
        if rest == "trees":
            return {"sha": self._new_tree(body)}
        if rest == "commits":
            author = token.login
            sha = hub.repo.commit_tree(body["tree"], body["parents"], body["message"], author)
            return {"sha": sha}
        if rest == "refs":
            return self._new_ref(token, body)
        ref = f"refs/{rest.removeprefix('refs/')}"
        self._guard(ref)
        if hub.repo.rev(ref) is None:
            raise RefusedError(422, "Reference does not exist")
        if method == "DELETE":
            hub.move(ref, None, token.login)
            self._close_orphans(ref)
            return None
        if not body.get("force") and not hub.repo.ancestor(hub.repo.must(ref), body["sha"]):
            raise RefusedError(422, "Update is not a fast forward")
        hub.move(ref, body["sha"], token.login, "force_push" if body.get("force") else "push")
        return _ref(ref, body["sha"])

    def _new_ref(self, token: Token, body: Json) -> Json:
        ref, hub = str(body["ref"]), self.hub
        if hub.repo.rev(ref) is not None:
            raise RefusedError(422, "Reference already exists")
        if hub.repo.rev(body["sha"]) is None:
            raise RefusedError(422, "Object does not exist")
        self._guard(ref)
        hub.move(ref, body["sha"], token.login, "branch_creation")
        return _ref(ref, body["sha"])

    def _close_orphans(self, ref: str) -> None:
        """Apagar a branch fecha o PR dela, como no GitHub."""
        for pr in self.hub.state["pulls"]:
            if pr["state"] == "open" and ref == f"refs/heads/{pr['branch']}":
                pr["state"] = "closed"

    def _new_tree(self, body: Json) -> str:
        files: dict[str, str | None] = {}
        for entry in body["tree"]:
            if "content" in entry:
                files[entry["path"]] = entry["content"]
            elif entry.get("sha") is None:
                files[entry["path"]] = None
            else:
                raw = self.hub.repo.raw("cat-file", "blob", entry["sha"]).stdout
                files[entry["path"]] = raw.decode()
        return self.hub.repo.write_tree(body.get("base_tree"), files)

    def _write_pull(self, token: Token, method: str, rest: str, body: Json) -> Any:
        hub = self.hub
        if not rest:
            pr = hub.open_pull(body["head"], body["base"], body["title"], body["body"], token.login)
            pr["actions"] = token.actions
            return hub.view(pr)
        number, _, what = rest.strip("/").partition("/")
        pr = hub.pull(int(number))
        if what == "requested_reviewers":
            people = [*body.get("reviewers", []), *body.get("team_reviewers", [])]
            hub.state["requested"].setdefault(number, []).extend(people)
            return hub.view(pr)
        if method != "PATCH" or what:
            raise RefusedError(404, "Not Found")
        if body.get("state") == "closed" and pr["state"] == "open":
            hub.close(int(number))
        pr.update({k: body[k] for k in ("title", "body") if k in body})
        return hub.view(pr)

    def _write_issue(self, token: Token, method: str, rest: str, body: Json) -> Any:
        hub = self.hub
        if method == "PATCH" and rest.startswith("comments/"):
            wanted = int(rest.removeprefix("comments/"))
            for comment in (c for found in hub.state["comments"].values() for c in found):
                if comment["id"] == wanted:
                    comment["body"] = body["body"]
                    return comment
        number, _, what = rest.partition("/")
        if what == "comments":
            comment = {"id": hub.next_id(), "body": body["body"], "user": {"login": token.login}}
            hub.state["comments"].setdefault(number, []).append(comment)
            return comment
        if what == "labels":
            self.label(int(number), body["labels"], token.login)
            return [{"name": n} for n in hub.pull(int(number))["labels"]]
        raise RefusedError(404, "Not Found")

    def label(self, number: int, names: list[str], actor: str) -> None:
        """Etiquetas no PR, com o evento de quem as colocou."""
        for name in names:
            self.hub.pull(number)["labels"].append(name)
            event = {"event": "labeled", "label": {"name": name}, "actor": {"login": actor}}
            self.hub.state["events"].setdefault(str(number), []).append(event)


def _ref(name: str, sha: str) -> Json:
    return {"ref": name, "object": {"type": "commit", "sha": sha}}


def _page(rows: list[Any], query: Json) -> list[Any]:
    size, page = int(query.get("per_page", 30)), int(query.get("page", 1))
    return rows[(page - 1) * size : page * size]
