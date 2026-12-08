"""Acesso ao git, só leitura (``fetch_branch`` só atualiza a ref local de ``origin``). É o único
módulo que executa processos externos.

Falha fechado: clone raso (shallow) ou revisão inexistente viram ``GitError``, nunca
"nenhuma mudança".
"""

import subprocess
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path

__all__ = ["GitError", "GitRepo", "GitTree", "TreeEntry"]

_TIMEOUT_SECONDS = 60
_REMOVED = "0" * 40


LogEntry = tuple[str, tuple[tuple[str, str | None], ...]]


def _log_entry(chunk: str) -> LogEntry:
    sha, _, raw = chunk.partition("\n")
    files: list[tuple[str, str | None]] = []
    for line in raw.splitlines():
        meta, _, path = line.partition("\t")
        if not meta.startswith(":"):
            continue
        blob = meta.split()[3]
        files.append((path, None if blob == _REMOVED else blob))
    return sha.strip(), tuple(files)


class GitError(Exception):
    """Falha de infraestrutura ao consultar o git."""


@dataclass(frozen=True, order=True)
class TreeEntry:
    """Entrada de uma revisão: caminho, modo do git e blob (ou commit, num submódulo)."""

    path: str
    mode: str
    blob: str

    @property
    def is_file(self) -> bool:
        """Arquivo comum (link simbólico e submódulo não são)."""
        return self.mode.startswith("100")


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
        out = self._run("diff", "--name-only", "-z", "--no-renames", f"{base}...{head}")
        return tuple(sorted(name for name in out.split("\0") if name))  # -z: nomes sem aspas

    def list_files(self, rev: str) -> tuple[str, ...]:
        """Todos os arquivos versionados numa revisão."""
        out = self._run("ls-tree", "-r", "-z", "--name-only", rev)  # -z: nomes sem aspas
        return tuple(name for name in out.split("\0") if name)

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

    def dated_history(self, rev: str, path: str) -> tuple[tuple[str, date], ...]:
        """(commit, dia em UTC) da linha principal que mudaram o arquivo, do mais recente."""
        out = self._run("log", "--first-parent", "--format=%H %ct", rev, "--", path)
        pairs = (line.split() for line in out.splitlines() if line)
        return tuple((sha, datetime.fromtimestamp(int(ts), UTC).date()) for sha, ts in pairs)

    def remote_url(self, remote: str) -> str | None:
        """Endereço do remote; ``None`` se não existe."""
        try:
            return self._run("remote", "get-url", remote).strip() or None
        except GitError:
            return None

    def remote_head(self, remote: str) -> str | None:
        """Branch padrão do remote, se o clone a conhece."""
        ref = f"refs/remotes/{remote}/HEAD"
        try:
            found = self._run("symbolic-ref", "--quiet", "--short", ref).strip()
        except GitError:
            return None
        return found.removeprefix(f"{remote}/") or None

    def fetch_branch(self, branch: str) -> str:
        """Busca a ponta atual da branch em ``origin`` (só a ref local muda) e devolve o SHA."""
        ref = f"refs/remotes/origin/{branch}"
        self._run("fetch", "--quiet", "--no-tags", "origin", f"+refs/heads/{branch}:{ref}")
        return self.resolve(ref)

    def last_change(self, revs: str, pathspec: str) -> str | None:
        """Commit mais novo de ``revs`` (primeiro pai) que muda ``pathspec``."""
        out = self._run("log", "-1", "--first-parent", "--format=%H", revs, "--", pathspec)
        return out.strip() or None

    def changes(self, revs: str, pathspec: str) -> tuple[str, ...]:
        """Commits de ``revs`` (primeiro pai) que mudam ``pathspec``, do mais recente."""
        out = self._run("log", "--first-parent", "--format=%H", revs, "--", pathspec)
        return tuple(out.split())

    def commit_files(self, rev: str) -> tuple[str, ...]:
        """Arquivos que o commit mudou em relação ao primeiro pai."""
        args = ("--first-parent", "--diff-merges=first-parent", "--no-renames")
        out = self._run("log", "-1", *args, "--format=", "--name-only", "-z", rev)
        return tuple(sorted(name.strip("\n") for name in out.split("\0") if name.strip("\n")))

    def commit_time(self, rev: str) -> int:
        """Data do commit (segundos desde 1970)."""
        return int(self._run("log", "-1", "--format=%ct", rev).strip())

    def path_log(self, rev: str, path: str) -> tuple[LogEntry, ...]:
        """(commit, ((arquivo, blob), ...)) de cada mudança em ``path``, do mais antigo
        para o mais novo (primeiro pai). Blob ``None`` = arquivo removido."""
        # NUL separa os commits: não existe em nome de arquivo nem em mensagem.
        args = ("--first-parent", "--diff-merges=first-parent", "--raw", "--no-abbrev")
        fmt = "--format=%x00%H"
        out = self._run(
            "-c", "core.quotepath=off", "log", "--reverse", "--no-renames", *args, fmt, rev,
            "--", path,
        )  # fmt: skip
        return tuple(_log_entry(chunk) for chunk in out.split("\0") if chunk.strip())

    def blobs(self, ids: Iterable[str]) -> dict[str, str]:
        """Conteúdo de cada blob, numa leitura só."""
        wanted = list(dict.fromkeys(ids))
        if not wanted:
            return {}
        found: dict[str, str] = {}
        data = self._raw("cat-file", "--batch", stdin="\n".join(wanted) + "\n")
        position = 0
        for blob in wanted:
            end = data.index(b"\n", position)
            header = data[position:end].split()
            if header[-1] == b"missing":
                position = end + 1
                continue
            size = int(header[2])
            found[blob] = data[end + 1 : end + 1 + size].decode(errors="replace")
            position = end + 1 + size + 1
        return found

    def _raw(self, *args: str, stdin: str) -> bytes:
        try:
            result = subprocess.run(
                ["git", "-C", str(self.root), *args],
                capture_output=True,
                check=True,
                timeout=_TIMEOUT_SECONDS,
                input=stdin.encode(),
            )
        except (OSError, subprocess.SubprocessError) as exc:
            msg = f"git {' '.join(args)} falhou: {exc}"
            raise GitError(msg) from exc
        return result.stdout

    def tree_entries(self, rev: str, paths: tuple[str, ...]) -> tuple[tuple[str, str], ...]:
        """(caminho, blob) dos arquivos versionados em ``paths`` na revisão."""
        return tuple((e.path, e.blob) for e in self.entries(rev, paths))

    def entries(self, rev: str, paths: tuple[str, ...] = ()) -> tuple[TreeEntry, ...]:
        """Entradas versionadas em ``paths`` (vazio = todas) na revisão, com o modo."""
        out = self._run("ls-tree", "-r", "-z", rev, "--", *paths)
        found: list[TreeEntry] = []
        for line in out.split("\0"):
            meta, _, path = line.partition("\t")
            if path:
                mode, _, blob = meta.split()
                found.append(TreeEntry(path, mode, blob))
        return tuple(found)

    def blob(self, blob: str) -> bytes:
        """Conteúdo cru do blob, sem filtros do ``.gitattributes``."""
        try:
            result = subprocess.run(
                ["git", "-C", str(self.root), "cat-file", "blob", blob],
                capture_output=True,
                check=True,
                timeout=_TIMEOUT_SECONDS,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            msg = f"git cat-file blob {blob} falhou: {exc}"
            raise GitError(msg) from exc
        return result.stdout

    def tags(self) -> tuple[str, ...]:
        """Tags do repositório (o checkout precisa de ``fetch-depth: 0``)."""
        return tuple(line for line in self._run("tag", "--list").splitlines() if line)

    def tags_merged(self, rev: str) -> tuple[str, ...]:
        """Tags alcançáveis a partir da revisão."""
        return tuple(self._run("tag", "--list", "--merged", rev).split())

    def tags_at(self, rev: str) -> tuple[str, ...]:
        """Tags que apontam para o commit."""
        return tuple(self._run("tag", "--list", "--points-at", rev).split())

    def remote_branches(self, prefix: str) -> tuple[str, ...]:
        """Branches de ``origin`` (já buscadas) sob ``prefix``."""
        root = "refs/remotes/origin/"
        out = self._run("for-each-ref", "--format=%(refname)", root + prefix.rstrip("/"))
        return tuple(ref.removeprefix(root) for ref in out.split())

    def merge_base(self, left: str, right: str) -> str:
        """Ancestral comum mais recente."""
        return self._run("merge-base", left, right).strip()

    def is_ancestor(self, older: str, newer: str) -> bool:
        """``older`` está no histórico de ``newer``? Revisão inexistente = não."""
        try:
            return self.merge_base(older, newer) == self.resolve(older)
        except GitError:
            return False

    def commits(self, since: str, head: str) -> tuple[str, ...]:
        """Commits de ``since..head``, do mais antigo para o mais novo."""
        return tuple(self._run("rev-list", "--reverse", "--topo-order", f"{since}..{head}").split())

    def changed_by_commit(self, since: str | None, head: str) -> dict[str, tuple[str, ...]]:
        """Commit -> arquivos que ele muda, em ``since..head`` (sem ``since``, todo o histórico)."""
        rev = f"{since}..{head}" if since else head
        out = self._run(
            "log", "-z", "-m", "--no-renames", "--name-only", "--format=%x01%H%x02", rev
        )
        found: dict[str, list[str]] = {}
        for block in out.split("\x01")[1:]:
            sha, _, names = block.partition("\x02")
            files = (n.lstrip("\n") for n in names.split("\0"))
            found.setdefault(sha, []).extend(f for f in files if f)
        return {sha: tuple(files) for sha, files in found.items()}

    def parents(self, rev: str) -> tuple[str, ...]:
        """Pais do commit."""
        return tuple(self._run("rev-list", "--parents", "-n", "1", rev).split()[1:])

    def message(self, rev: str) -> str:
        """Mensagem completa do commit."""
        return self._run("log", "-1", "--format=%B", rev).strip()

    def changed_lines(self, base: str, head: str, paths: tuple[str, ...]) -> tuple[str, ...]:
        """Linhas acrescentadas/removidas entre duas revisões (sem posição), ordenadas."""
        out = self._run("diff", "-U0", "--no-renames", "--no-color", base, head, "--", *paths)
        skip = ("diff ", "index ", "@@", "--- ", "+++ ")
        return tuple(sorted(x for x in out.splitlines() if x and not x.startswith(skip)))

    def messages(self, since: str | None, head: str, paths: tuple[str, ...]) -> tuple[str, ...]:
        """Mensagens completas dos commits em ``since..head`` que tocam ``paths``."""
        rev = f"{since}..{head}" if since else head
        out = self._run("log", "--format=%B%x00", rev, "--", *paths)
        return tuple(m.strip() for m in out.split("\x00") if m.strip())

    def recent(self, rev: str, limit: int) -> tuple[tuple[str, str], ...]:
        """(commit, assunto) dos ``limit`` commits mais recentes da linha principal de ``rev``."""
        out = self._run("log", "--first-parent", f"-n{limit}", "--format=%H%x00%s", rev)
        return tuple(
            (sha, subject)
            for line in out.splitlines()
            if line
            for sha, subject in [line.split("\0", 1)]
        )

    def subject(self, rev: str) -> str:
        """Primeira linha da mensagem do commit."""
        return self._run("log", "-1", "--format=%s", rev).strip()

    def numstat(self, base: str, head: str) -> tuple[tuple[str, int | None], ...]:
        """(arquivo, linhas acrescentadas + removidas) de ``base...head`` (desde o ancestral
        comum). Binário = ``None``."""
        out = self._run("diff", "--numstat", "--no-renames", "-z", f"{base}...{head}")
        found: list[tuple[str, int | None]] = []
        for item in out.split("\0"):
            added, _, rest = item.lstrip("\n").partition("\t")
            deleted, _, path = rest.partition("\t")
            if not path:
                continue
            binary = added == "-" or deleted == "-"
            found.append((path, None if binary else int(added) + int(deleted)))
        return tuple(found)

    def author_times(self, base: str, head: str) -> tuple[int, ...]:
        """Data de autoria (segundos desde 1970) de cada commit de ``base..head``. Rebase
        preserva a autoria: é ela que diz quando o trabalho começou."""
        out = self._run("log", "--format=%at", f"{base}..{head}")
        return tuple(int(x) for x in out.split())

    def timeline(self, rev: str, since: int) -> tuple[tuple[str, int, str], ...]:
        """(commit, data, assunto) da linha principal de ``rev`` desde ``since`` (segundos desde
        1970), do mais antigo para o mais novo."""
        out = self._run(
            "log", "--first-parent", f"--since={since}", "--format=%H%x00%ct%x00%s", rev
        )
        rows = (line.split("\0", 2) for line in out.splitlines() if line)
        return tuple(reversed([(sha, int(ts), subject) for sha, ts, subject in rows]))


@dataclass(frozen=True)
class GitTree:
    """Arquivos de uma revisão com a mesma leitura da ``Worktree``, sem checkout."""

    repo: GitRepo
    rev: str

    def read(self, rel: str) -> str | None:
        """Conteúdo do arquivo na revisão, ou ``None``."""
        return self.repo.read_file(self.rev, rel)

    def list_files(self) -> tuple[str, ...]:
        """Arquivos versionados na revisão."""
        return self.repo.list_files(self.rev)
