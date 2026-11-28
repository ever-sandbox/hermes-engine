"""Leitura e escrita de arquivos na cópia de trabalho, sempre confinadas à raiz do repo."""

from dataclasses import dataclass
from importlib.resources import files
from pathlib import Path

__all__ = ["Worktree", "read_template"]


@dataclass(frozen=True)
class Worktree:
    """Diretório de trabalho de um repositório."""

    root: Path

    def _path(self, rel: str) -> Path:
        path = (self.root / rel).resolve()
        if not path.is_relative_to(self.root.resolve()):
            msg = f"{rel}: caminho fora do repositório."
            raise ValueError(msg)
        return path

    def read(self, rel: str) -> str | None:
        """Conteúdo do arquivo, ou ``None`` se não existir."""
        path = self._path(rel)
        return path.read_text(encoding="utf-8") if path.is_file() else None

    def exists(self, rel: str) -> bool:
        """Se o arquivo existe."""
        return self._path(rel).exists()

    def write_new(self, rel: str, content: str) -> bool:
        """Cria o arquivo só se ele ainda não existir. Retorna se criou (idempotente)."""
        path = self._path(rel)
        if path.exists():
            return False
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        return True

    def list_files(self) -> tuple[str, ...]:
        """Arquivos do diretório (relativos), ignorando .git."""
        base = self.root.resolve()
        return tuple(
            sorted(
                str(p.relative_to(base))
                for p in base.rglob("*")
                if p.is_file() and ".git" not in p.relative_to(base).parts
            )
        )


def read_template(name: str) -> str:
    """Template empacotado em ``hermes/templates``."""
    return (files("hermes") / "templates" / name).read_text(encoding="utf-8")
