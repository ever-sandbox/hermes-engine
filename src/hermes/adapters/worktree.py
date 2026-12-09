"""Leitura e escrita de arquivos na cópia de trabalho, sempre confinadas à raiz do repo."""

import os
from collections.abc import Mapping
from dataclasses import dataclass
from importlib.resources import files
from pathlib import Path
from typing import Protocol

from hermes.domain.source_scope import ENGINE_DIR

__all__ = ["FileTree", "Worktree", "read_template", "write_files", "write_output", "write_private"]


class FileTree(Protocol):
    """Leitura de arquivos: a cópia de trabalho ou uma revisão do git (``GitTree``)."""

    def read(self, rel: str) -> str | None:
        """Conteúdo do arquivo, ou ``None``."""

    def list_files(self) -> tuple[str, ...]:
        """Todos os arquivos."""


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
        """Arquivos do diretório (relativos), ignorando .git e o código do engine (ENGINE_DIR)."""
        base = self.root.resolve()
        return tuple(
            sorted(
                str(rel)
                for p in base.rglob("*")
                if p.is_file()
                and ".git" not in (rel := p.relative_to(base)).parts
                and rel.parts[0] != ENGINE_DIR
            )
        )


def read_template(name: str) -> str:
    """Template empacotado em ``hermes/templates`` (``name`` pode ter subpastas: ``a/b.tmpl``)."""
    return files("hermes").joinpath("templates", *name.split("/")).read_text(encoding="utf-8")


def write_files(root: Path, files: Mapping[str, bytes]) -> None:
    """Grava arquivos (caminhos relativos) sob uma pasta temporária, sem sair dela."""
    for rel, content in files.items():
        path = (root / rel).resolve()
        if not path.is_relative_to(root.resolve()):
            msg = f"{rel}: caminho fora da pasta."
            raise ValueError(msg)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)


def write_private(path: Path, text: str) -> None:
    """Grava um arquivo ``0600``, sem seguir um que já exista."""
    path.unlink(missing_ok=True)
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as file:
        file.write(text)


def write_output(path: Path, content: str, append: bool = False) -> None:
    """Grava um arquivo de saída (relatório, resumo do job)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a" if append else "w", encoding="utf-8") as handle:
        handle.write(content)
