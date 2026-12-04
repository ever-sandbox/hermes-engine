"""Repositório git do lado do "GitHub": bare, em disco, com git de verdade."""

import os
import subprocess
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

ZERO = "0" * 40
_DOMAIN = "users.acme.example"


def email_of(login: str) -> str:
    """E-mail que o "GitHub" liga ao login."""
    return f"{login.replace('[bot]', '--bot')}@{_DOMAIN}"


def login_of(email: str) -> str | None:
    """Login dono do e-mail; desconhecido = nenhum (como no GitHub)."""
    name, _, domain = email.partition("@")
    return name.replace("--bot", "[bot]") if domain == _DOMAIN else None


class StoreError(Exception):
    """Operação que o git recusou."""


@dataclass(frozen=True)
class Store:
    """Um repositório bare."""

    path: Path

    def create(self) -> "Store":
        self.path.mkdir(parents=True)
        self.git("init", "-q", "--bare", "-b", "main")
        # Como o GitHub: qualquer ref pode ser buscada (refs/pull, fila de merge).
        self.git("config", "uploadpack.allowAnySHA1InWant", "true")
        return self

    def raw(
        self, *args: str, stdin: bytes | None = None, env: Mapping[str, str] | None = None
    ) -> subprocess.CompletedProcess[bytes]:
        return subprocess.run(
            ["git", "-C", str(self.path), *args],
            input=stdin,
            capture_output=True,
            check=False,
            env={**os.environ, **(env or {})},
        )

    def git(
        self, *args: str, stdin: bytes | None = None, env: Mapping[str, str] | None = None
    ) -> str:
        done = self.raw(*args, stdin=stdin, env=env)
        if done.returncode != 0:
            msg = f"git {' '.join(args)}: {done.stderr.decode(errors='replace')}"
            raise StoreError(msg)
        return done.stdout.decode().rstrip("\n")

    # ------------------------------------------------------------------ leitura

    def rev(self, name: str) -> str | None:
        """SHA do commit, ou ``None``."""
        done = self.raw("rev-parse", "--verify", "-q", f"{name}^{{commit}}")
        return done.stdout.decode().strip() if done.returncode == 0 else None

    def must(self, name: str) -> str:
        found = self.rev(name)
        if found is None:
            msg = f"revisão inexistente: {name}"
            raise StoreError(msg)
        return found

    def tip(self, branch: str) -> str | None:
        return self.rev(f"refs/heads/{branch}")

    def read(self, rev: str, path: str) -> str | None:
        done = self.raw("show", f"{rev}:{path}")
        return done.stdout.decode() if done.returncode == 0 else None

    def blob(self, rev: str, path: str) -> str | None:
        out = self.git("ls-tree", rev, "--", path)
        return out.split()[2] if out else None

    def ls(self, rev: str) -> list[str]:
        return [p for p in self.git("ls-tree", "-r", "-z", "--name-only", rev).split("\0") if p]

    def refs(self, prefix: str) -> dict[str, str]:
        out = self.git("for-each-ref", "--format=%(refname) %(objectname)", prefix)
        pairs = (line.split() for line in out.splitlines())
        return {name: sha for name, sha in pairs}

    def starting_with(self, prefix: str) -> dict[str, str]:
        """Refs cujo nome começa com o texto (``matching-refs``)."""
        return {n: s for n, s in self.refs("refs").items() if n.startswith(prefix)}

    def parents(self, sha: str) -> list[str]:
        return self.git("log", "-1", "--format=%P", sha).split()

    def message(self, sha: str) -> str:
        return self.git("log", "-1", "--format=%B", sha)

    def author(self, sha: str) -> str:
        return self.git("log", "-1", "--format=%ae", sha)

    def committer(self, sha: str) -> str:
        return self.git("log", "-1", "--format=%ce", sha)

    def tree(self, sha: str) -> str:
        return self.git("rev-parse", f"{sha}^{{tree}}")

    def commits(self, base: str, head: str) -> list[str]:
        """Commits de ``head`` fora de ``base``, do mais antigo para o mais novo."""
        return self.git("rev-list", "--reverse", f"{base}..{head}").split()

    def changes(self, base: str, head: str) -> list[tuple[str, str]]:
        """(status, caminho) do diff de três pontos."""
        out = self.git("diff", "--name-status", "--no-renames", f"{base}...{head}")
        names = {"A": "added", "D": "removed"}
        pairs = (line.split("\t", 1) for line in out.splitlines())
        return [(names.get(code, "modified"), path) for code, path in pairs]

    def ancestor(self, older: str, newer: str) -> bool:
        return self.raw("merge-base", "--is-ancestor", older, newer).returncode == 0

    # ------------------------------------------------------------------ escrita

    def _who(self, author: str, committer: str) -> dict[str, str]:
        return {
            "GIT_AUTHOR_NAME": author,
            "GIT_AUTHOR_EMAIL": email_of(author),
            "GIT_COMMITTER_NAME": committer,
            "GIT_COMMITTER_EMAIL": email_of(committer),
        }

    def commit_tree(
        self, tree: str, parents: list[str], message: str, author: str, committer: str = ""
    ) -> str:
        args = [a for p in parents for a in ("-p", p)]
        env = self._who(author, committer or author)
        return self.git("commit-tree", tree, *args, stdin=message.encode(), env=env)

    def write_tree(self, base: str | None, files: Mapping[str, str | None]) -> str:
        """Árvore de ``base`` com os arquivos trocados (``None`` remove)."""
        index = self.path / f"index-{os.urandom(6).hex()}"
        env = {"GIT_INDEX_FILE": str(index)}
        try:
            self.git("read-tree", *([base] if base else ["--empty"]), env=env)
            for path, text in files.items():
                if text is None:
                    self.git("update-index", "--force-remove", "--", path, env=env)
                    continue
                blob = self.git("hash-object", "-w", "--stdin", stdin=text.encode())
                self.git("update-index", "--add", "--cacheinfo", f"100644,{blob},{path}", env=env)
            return self.git("write-tree", env=env)
        finally:
            index.unlink(missing_ok=True)

    def commit_files(
        self, parent: str | None, files: Mapping[str, str | None], message: str, author: str
    ) -> str:
        tree = self.write_tree(parent, files)
        return self.commit_tree(tree, [parent] if parent else [], message, author)

    def merged_tree(self, base: str, head: str) -> str | None:
        """Árvore da junção das duas pontas; ``None`` se há conflito."""
        done = self.raw("merge-tree", "--write-tree", base, head)
        return done.stdout.decode().split("\n", 1)[0] if done.returncode == 0 else None

    def set_ref(self, ref: str, sha: str) -> None:
        self.git("update-ref", ref, sha)

    def drop_ref(self, ref: str) -> None:
        self.git("update-ref", "-d", ref)
