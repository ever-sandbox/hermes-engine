"""Stacks suportadas e descoberta de alvos a partir da lista de arquivos do repositório.

Um alvo é o diretório que contém o marcador de uma stack. Com marcadores aninhados, vale o
diretório mais próximo do arquivo. Este módulo é a única lista de stacks do Hermes.
"""

import posixpath
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from enum import StrEnum
from fnmatch import fnmatch
from types import MappingProxyType

__all__ = [
    "IGNORED_DIRS",
    "STACK_MARKERS",
    "Stack",
    "Target",
    "discover_targets",
    "dotnet_references",
    "owner_of",
]


class Stack(StrEnum):
    """Stacks com suporte no MVP. Adicionar uma é mudança de contrato (ADR)."""

    DOTNET = "dotnet"
    JAVA = "java"
    ANGULAR = "angular"


STACK_MARKERS: Mapping[Stack, tuple[str, ...]] = MappingProxyType(
    {
        Stack.DOTNET: ("*.csproj",),
        Stack.JAVA: ("pom.xml", "build.gradle", "build.gradle.kts"),
        Stack.ANGULAR: ("angular.json",),
    }
)

IGNORED_DIRS: frozenset[str] = frozenset(
    {".git", "node_modules", "bin", "obj", "target", "dist", "build", ".venv", ".angular"}
)


@dataclass(frozen=True, order=True)
class Target:
    """Um alvo construível: diretório, stack e o arquivo marcador que o definiu."""

    path: str
    stack: Stack
    marker: str

    @property
    def id(self) -> str:
        """Identificador estável derivado do caminho (``apps/api`` → ``apps-api``)."""
        return self.path.replace("/", "-") if self.path else "root"


def _is_ignored(path: str) -> bool:
    return any(part in IGNORED_DIRS for part in path.split("/")[:-1])


def _stack_of(filename: str) -> Stack | None:
    for stack, patterns in STACK_MARKERS.items():
        if any(fnmatch(filename, pattern) for pattern in patterns):
            return stack
    return None


def discover_targets(files: Iterable[str]) -> tuple[Target, ...]:
    """Descobre alvos. Um diretório com marcadores de duas stacks gera erro explícito."""
    found: dict[str, Target] = {}
    for path in sorted(files):
        if _is_ignored(path):
            continue
        directory, filename = posixpath.split(path)
        stack = _stack_of(filename)
        if stack is None:
            continue
        current = found.get(directory)
        if current is not None and current.stack is not stack:
            msg = f"{directory or '.'}: marcadores de {current.stack} e {stack} no mesmo diretório."
            raise ValueError(msg)
        found.setdefault(directory, Target(directory, stack, path))
    return tuple(sorted(found.values()))


def owner_of(path: str, targets: Iterable[Target]) -> Target | None:
    """Alvo mais profundo que contém o arquivo (prefixo de diretório mais longo)."""
    best: Target | None = None
    for target in targets:
        inside = not target.path or path == target.path or path.startswith(target.path + "/")
        if inside and (best is None or len(target.path) > len(best.path)):
            best = target
    return best


_PROJECT_REFERENCE = re.compile(r"<ProjectReference\s+Include\s*=\s*\"([^\"]+)\"", re.IGNORECASE)


def dotnet_references(csproj_path: str, content: str) -> tuple[str, ...]:
    """Caminhos (normalizados a partir da raiz) dos ``ProjectReference`` de um .csproj."""
    base = posixpath.dirname(csproj_path)
    refs = (ref.replace("\\", "/") for ref in _PROJECT_REFERENCE.findall(content))
    return tuple(sorted({posixpath.normpath(posixpath.join(base, ref)) for ref in refs}))
