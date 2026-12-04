"""Tudo que entra no ``kustomize build`` de um overlay, numa revisão do git.

O alcance são as pastas ``kustomization`` que o overlay usa, direta ou indiretamente, com todos os
arquivos delas. Se o alcance é igual na base e no head (mesmos blobs), o render também é: o
Kustomize só lê arquivos da pasta de cada ``kustomization`` e não há plugin nem rede.
"""

from collections.abc import Iterable
from dataclasses import dataclass, field

from hermes.adapters.git import GitRepo, TreeEntry
from hermes.adapters.yaml_loader import ContractError, load_yaml
from hermes.domain.kustomize import (
    file_references,
    is_remote,
    kustomization_files,
    load_references,
    odd_fields,
    within_repo,
)

__all__ = ["OverlayScope", "Revision"]


@dataclass(frozen=True)
class OverlayScope:
    """Entradas do git no alcance do overlay e o que impede conferi-lo."""

    directory: str
    entries: frozenset[TreeEntry]
    problems: tuple[str, ...] = ()


@dataclass
class _Walk:
    directories: set[str] = field(default_factory=set)
    problems: list[str] = field(default_factory=list)


class Revision:
    """Uma revisão do repositório, com as entradas em memória."""

    def __init__(self, repo: GitRepo, rev: str) -> None:
        self.repo, self.rev = repo, rev
        self._entries = repo.entries(rev)
        self._paths = {e.path for e in self._entries}
        self._dirs = {
            "/".join(parts[:depth])
            for parts in (e.path.split("/") for e in self._entries)
            for depth in range(1, len(parts))
        }

    @property
    def files(self) -> Iterable[str]:
        """Caminhos versionados."""
        return self._paths

    def scope(self, directory: str) -> OverlayScope | None:
        """Alcance do overlay; ``None`` se a pasta não existe na revisão."""
        if directory not in self._dirs:
            return None
        walk = _Walk()
        pending = [directory]
        while pending:
            current = pending.pop()
            if current not in walk.directories:
                walk.directories.add(current)
                pending += self._children(current, walk)
        entries = self._under(walk.directories)
        walk.problems += [
            f"{e.path} é link simbólico ou submódulo" for e in sorted(entries) if not e.is_file
        ]
        return OverlayScope(directory, entries, tuple(dict.fromkeys(walk.problems)))

    def contents(self, scope: OverlayScope) -> dict[str, bytes]:
        """Arquivos do alcance (link e submódulo ficam de fora)."""
        return {e.path: self.repo.blob(e.blob) for e in scope.entries if e.is_file}

    def _under(self, directories: set[str]) -> frozenset[TreeEntry]:
        roots = tuple("" if d == "." else d + "/" for d in directories)
        return frozenset(e for e in self._entries if e.path.startswith(roots))

    def _children(self, directory: str, walk: _Walk) -> list[str]:
        found = kustomization_files(directory if directory != "." else "", self._paths)
        if len(found) != 1:
            names = ", ".join(found) or "nenhum"
            walk.problems.append(f"{directory} precisa de um só kustomization (há: {names})")
        children: list[str] = []
        for path in found:
            children += self._references(directory, path, walk)
        return children

    def _references(self, directory: str, path: str, walk: _Walk) -> list[str]:
        try:
            doc = load_yaml(self.repo.read_file(self.rev, path) or "", path)
        except ContractError as exc:
            walk.problems.append(str(exc))
            return []
        if not isinstance(doc, dict):
            walk.problems.append(f"{path} não é um kustomization")
            return []
        loads, files = load_references(doc), file_references(doc)
        remote = [r for r in (*loads, *files) if is_remote(r)]
        walk.problems += [f"{path}: referência remota {r!r}" for r in remote]
        walk.problems += [f"{path}: campo {k!r} fora do padrão" for k in odd_fields(doc)]
        for reference in set(files) - set(remote):
            if not _inside(directory, within_repo(directory, reference)):
                walk.problems.append(f"{path}: {reference!r} está fora da pasta do kustomization")
        return [
            c for r in loads if r not in remote and (c := self._child(directory, path, r, walk))
        ]

    def _child(self, directory: str, path: str, reference: str, walk: _Walk) -> str | None:
        """Pasta referenciada (para descer); arquivo não desce, e o resto é problema."""
        target = within_repo(directory, reference)
        if target is None:
            walk.problems.append(f"{path}: {reference!r} está fora do repositório")
        elif target in self._dirs or target == ".":
            return target
        elif target not in self._paths:
            walk.problems.append(f"{path}: {reference!r} não existe no repositório")
        elif not _inside(directory, target):
            walk.problems.append(f"{path}: {reference!r} está fora da pasta do kustomization")
        return None


def _inside(directory: str, path: str | None) -> bool:
    return path is not None and (directory == "." or path.startswith(directory + "/"))
