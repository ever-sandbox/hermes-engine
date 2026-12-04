"""O "GitHub" do laboratório: repositórios git, PRs, revisões, status e a fila de merge.

Estado em disco (git bare + JSON), para copiar um mundo inteiro entre cenários. As regras são as
do GitHub que importam ao Hermes: PR de conflito não entra, a fila testa um commit de squash por
vez sobre a ponta da branch, a aprovação é de um commit, e quem empurra fica na atividade.
"""

import json
import shutil
import threading
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from tests.e2e.lab.store import ZERO, Store, email_of

REPO = "acme/loja"
ORG_REPO = "acme/.github"
CHECK = "Hermes CI"
Json = dict[str, Any]


class RefusedError(Exception):
    """Pedido recusado, com o código HTTP."""

    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status


def now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _empty() -> Json:
    keys = ("reviews", "comments", "events", "statuses", "requested")
    state: Json = {key: {} for key in keys}
    lists = {"pulls": [], "activity": [], "releases": [], "deployments": []}
    return state | lists | {"ids": 0, "queue": 0}


@dataclass
class Hub:
    """Estado inteiro de um mundo."""

    folder: Path
    state: Json = field(default_factory=_empty)
    org_readable: bool = True
    """O repositório da org existe e pode ser lido?"""
    org_private: bool = False
    """O ``.github`` é privado: só o token da App Hermes Leitura o lê."""
    teams: dict[str, list[str]] = field(default_factory=dict)
    rules: dict[str, list[Json]] = field(default_factory=dict)
    """Prefixo de branch -> regras ativas."""
    lock: threading.RLock = field(default_factory=threading.RLock)

    @property
    def repo(self) -> Store:
        return Store(self.folder / "loja.git")

    @property
    def org(self) -> Store:
        return Store(self.folder / "org.git")

    def create(self) -> "Hub":
        self.repo.create()
        self.org.create()
        return self

    def copy_to(self, folder: Path) -> "Hub":
        """Outro mundo, igual a este."""
        shutil.copytree(self.folder, folder)
        state = json.loads(json.dumps(self.state))
        return Hub(folder, state, True, False, dict(self.teams), dict(self.rules))

    def next_id(self) -> int:
        self.state["ids"] += 1
        return int(self.state["ids"])

    # ------------------------------------------------------------------ refs

    def move(self, ref: str, sha: str | None, actor: str, kind: str = "push") -> None:
        """Muda uma ref e registra a atividade de quem empurrou."""
        before = self.repo.rev(ref) or ZERO
        if sha is None:
            self.repo.drop_ref(ref)
            kind = "branch_deletion"
        else:
            self.repo.set_ref(ref, sha)
        if ref.startswith("refs/heads/"):
            entry = {"ref": ref, "before": before, "after": sha or ZERO}
            entry |= {"actor": {"login": actor}, "activity_type": kind, "timestamp": now()}
            self.state["activity"].insert(0, entry)

    def push(
        self, branch: str, files: dict[str, str | None], message: str, author: str, frm: str = ""
    ) -> str:
        """Commit de uma pessoa numa branch (criada de ``frm``, padrão main, se não existe)."""
        with self.lock:
            parent = self.repo.tip(branch) or self.repo.tip(frm or "main")
            sha = self.repo.commit_files(parent, files, message, author)
            kind = "push" if self.repo.tip(branch) else "branch_creation"
            self.move(f"refs/heads/{branch}", sha, author, kind)
            return sha

    def publish_org(self, text: str) -> None:
        """hermes-org.yml no repositório da org."""
        tip = self.org.tip("main")
        sha = self.org.commit_files(tip, {"hermes-org.yml": text}, "chore: org", "lia")
        self.org.set_ref("refs/heads/main", sha)

    # ------------------------------------------------------------------ PRs

    def pull(self, number: int) -> Json:
        for pr in self.state["pulls"]:
            if pr["number"] == number:
                found: Json = pr
                return found
        raise RefusedError(404, "Not Found")

    def head_sha(self, pr: Json) -> str:
        """Ponta da branch do PR (congelada quando ele fecha)."""
        if pr["state"] == "open":
            tip = self.repo.tip(pr["branch"])
            if tip is not None:
                pr["head_sha"] = tip
        return str(pr["head_sha"])

    def open_pull(self, branch: str, base: str, title: str, body: str, user: str) -> Json:
        with self.lock:
            head, tip = self.repo.tip(branch), self.repo.tip(base)
            if head is None or tip is None:
                raise RefusedError(422, "Validation Failed: head ou base não existe")
            pulls = self.state["pulls"]
            if any(p["branch"] == branch and p["state"] == "open" for p in pulls):
                raise RefusedError(422, f"A pull request already exists for acme:{branch}.")
            if head == tip or not self.repo.commits(tip, head):
                raise RefusedError(422, f"No commits between {base} and {branch}")
            pr: Json = {
                "number": len(pulls) + 1,
                "title": title,
                "body": body,
                "user": user,
                "branch": branch,
                "base": base,
                "state": "open",
                "head_sha": head,
                "base_sha": tip,
                "merged_at": None,
                "merge_commit_sha": None,
                "labels": [],
                "auto_merge": False,
                "fork": None,
            }
            pulls.append(pr)
            return pr

    def base_of(self, pr: Json) -> str:
        """Commit da base que o PR compara (a ponta, enquanto aberto)."""
        if pr["state"] == "open":
            return self.repo.must(f"refs/heads/{pr['base']}")
        return str(pr["base_sha"])

    def files(self, pr: Json) -> list[tuple[str, str]]:
        return self.repo.changes(self.base_of(pr), self.head_sha(pr))

    def view(self, pr: Json) -> Json:
        """PR no formato da API."""
        repo = {"full_name": REPO, "owner": {"login": "acme"}}
        head_repo = repo if pr["fork"] is None else {"full_name": pr["fork"]}
        return {
            "number": pr["number"],
            "node_id": f"PR_{pr['number']}",
            "html_url": f"https://github.com/{REPO}/pull/{pr['number']}",
            "title": pr["title"],
            "body": pr["body"],
            "state": pr["state"],
            "merged": pr["merged_at"] is not None,
            "merged_at": pr["merged_at"],
            "merge_commit_sha": pr["merge_commit_sha"],
            "user": {"login": pr["user"]},
            "labels": [{"name": n} for n in pr["labels"]],
            "head": {"ref": pr["branch"], "sha": self.head_sha(pr), "repo": head_repo},
            "base": {"ref": pr["base"], "sha": self.base_of(pr), "repo": repo},
        }

    def review(self, number: int, user: str, state: str = "APPROVED") -> None:
        """Revisão de uma pessoa no commit atual do PR."""
        pr = self.pull(number)
        if user == pr["user"] and state == "APPROVED":
            raise RefusedError(422, "Can not approve your own pull request")
        review = {"id": self.next_id(), "user": {"login": user}, "state": state}
        review["commit_id"] = self.head_sha(pr)
        self.state["reviews"].setdefault(str(number), []).append(review)

    def close(self, number: int) -> None:
        pr = self.pull(number)
        self.head_sha(pr)
        pr["base_sha"] = self.base_of(pr)
        pr["state"] = "closed"

    def check(self, sha: str, context: str = CHECK) -> str | None:
        """Último estado de um status do commit."""
        found = self.state["statuses"].get(sha, [])
        return next((str(s["state"]) for s in reversed(found) if s["context"] == context), None)

    def required(self, branch: str) -> list[str]:
        """Checks exigidos pelas regras da branch."""
        return [
            str(c["context"])
            for rule in self.rules_of(branch)
            if rule["type"] == "required_status_checks"
            for c in rule["parameters"]["required_status_checks"]
        ]

    def rules_of(self, branch: str) -> list[Json]:
        found = (r for prefix, r in self.rules.items() if branch.startswith(prefix))
        return next(found, [])

    # ------------------------------------------------------------------ merge

    def merge_ref(self, pr: Json) -> str:
        """``refs/pull/N/merge``: a junção que o evento de PR testa."""
        base, head = self.base_of(pr), self.head_sha(pr)
        tree = self.repo.merged_tree(base, head)
        if tree is None:
            raise RefusedError(409, f"PR #{pr['number']} está em conflito com {pr['base']}")
        message = f"Merge {head} into {base}"
        sha = self.repo.commit_tree(tree, [base, head], message, "web-flow")
        self.repo.set_ref(f"refs/pull/{pr['number']}/merge", sha)
        return sha

    def squash(self, pr: Json) -> str:
        """Commit de squash sobre a ponta: título e corpo do PR, como o ``setup org`` configura."""
        base, head = self.base_of(pr), self.head_sha(pr)
        tree = self.repo.merged_tree(base, head)
        if tree is None:
            raise RefusedError(409, f"PR #{pr['number']} está em conflito com {pr['base']}")
        commits = self.repo.commits(base, head)
        title, body = pr["title"], pr["body"] or ""
        people = {self.repo.author(c) for c in commits} - {email_of(pr["user"])}
        trailers = "\n".join(f"Co-authored-by: {p.split('@')[0]} <{p}>" for p in sorted(people))
        parts = [f"{title} (#{pr['number']})", body.strip(), trailers]
        message = "\n\n".join(p for p in parts if p)
        return self.repo.commit_tree(tree, [base], message, pr["user"], "web-flow")

    def queue_group(self, number: int) -> tuple[str, str, str]:
        """Grupo da fila de merge: (ref, commit, base)."""
        pr = self.pull(number)
        base, sha = self.base_of(pr), self.squash(pr)
        ref = f"refs/heads/gh-readonly-queue/{pr['base']}/pr-{number}-{base}"
        self.repo.set_ref(ref, sha)
        return ref, sha, base

    def land(self, number: int, sha: str) -> str:
        """O commit vira a ponta da branch e o PR fica mergeado."""
        pr = self.pull(number)
        self.head_sha(pr)
        base = self.base_of(pr)
        self.move(f"refs/heads/{pr['base']}", sha, "web-flow", "merge_queue_merge")
        pr.update(state="closed", merged_at=now(), merge_commit_sha=sha, base_sha=base)
        return base
