"""Acesso ao git, só leitura. É o único módulo que executa processos externos.

Falha fechado: clone raso (shallow) ou revisão inexistente viram ``GitError``, nunca
"nenhuma mudança".
"""

import subprocess
from dataclasses import dataclass
from pathlib import Path

__all__ = ["GitError", "GitRepo"]

_TIMEOUT_SECONDS = 60


class GitError(Exception):
    """Falha de infraestrutura ao consultar o git."""


@dataclass(frozen=True)
class GitRepo:
    """Repositório git local."""

    root: Path

    def _run(self, *args: str) -> str:
        try:
            result = subprocess.run(
                ["git", "-C", str(self.root), *args],
                capture_output=True,
                text=True,
                check=True,
                timeout=_TIMEOUT_SECONDS,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            detail = getattr(exc, "stderr", "") or str(exc)
            msg = f"git {' '.join(args)} falhou: {detail.strip()}"
            raise GitError(msg) from exc
        return result.stdout

    def ensure_full_history(self) -> None:
        """Recusa clone raso: sem histórico, o diff com a base não é confiável."""
        if self._run("rev-parse", "--is-shallow-repository").strip() == "true":
            msg = "clone raso: use fetch-depth: 0 no checkout (ou git fetch --unshallow)."
            raise GitError(msg)

    def resolve(self, rev: str) -> str:
        """SHA completo de uma revisão."""
        return self._run("rev-parse", "--verify", f"{rev}^{{commit}}").strip()

    def changed_files(self, base: str, head: str) -> tuple[str, ...]:
        """Arquivos alterados entre o merge-base de ``base`` e ``head`` (inclui removidos)."""
        out = self._run("diff", "--name-only", "--no-renames", f"{base}...{head}")
        return tuple(sorted(line for line in out.splitlines() if line))

    def list_files(self, rev: str) -> tuple[str, ...]:
        """Todos os arquivos versionados numa revisão."""
        out = self._run("ls-tree", "-r", "--name-only", rev)
        return tuple(line for line in out.splitlines() if line)

    def read_file(self, rev: str, path: str) -> str | None:
        """Conteúdo de um arquivo numa revisão, ou ``None`` se não existir nela."""
        try:
            return self._run("show", f"{rev}:{path}")
        except GitError:
            return None

    def file_history(self, rev: str, path: str, limit: int = 20) -> tuple[str, ...]:
        """Commits (mais recente primeiro) que alteraram o arquivo até ``rev``."""
        out = self._run("log", f"-{limit}", "--format=%H", rev, "--", path)
        return tuple(line for line in out.splitlines() if line)

    def tree_entries(self, rev: str, paths: tuple[str, ...]) -> tuple[tuple[str, str], ...]:
        """(caminho, blob) dos arquivos versionados em ``paths`` na revisão."""
        out = self._run("ls-tree", "-r", rev, "--", *paths)
        entries: list[tuple[str, str]] = []
        for line in out.splitlines():
            meta, _, path = line.partition("\t")
            entries.append((path, meta.split()[2]))
        return tuple(entries)

    def tags(self) -> tuple[str, ...]:
        """Tags do repositório (o checkout precisa de ``fetch-depth: 0``)."""
        return tuple(line for line in self._run("tag", "--list").splitlines() if line)

    def messages(self, since: str | None, head: str, paths: tuple[str, ...]) -> tuple[str, ...]:
        """Mensagens completas dos commits em ``since..head`` que tocam ``paths``."""
        rev = f"{since}..{head}" if since else head
        out = self._run("log", "--format=%B%x00", rev, "--", *paths)
        return tuple(m.strip() for m in out.split("\x00") if m.strip())

    def subject(self, rev: str) -> str:
        """Primeira linha da mensagem do commit."""
        return self._run("log", "-1", "--format=%s", rev).strip()
