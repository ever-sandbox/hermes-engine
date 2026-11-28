"""Stacks suportadas e descoberta de targets a partir da lista de arquivos do repositório.

Segue o padrão de monorepo de produto:

- target direto em ``apps/<categoria>/<target>/`` → ID ``<target>``;
- subtarget de bounded context em ``apps/<categoria>/<bc>/<sub>/`` → ID ``<bc>-<sub>``;
- biblioteca compartilhada em ``shared/libraries/<lib>/`` → ID ``<lib>``;
- fora disso, o ID é o caminho com ``-`` (compatibilidade com repos ainda não padronizados).

No .NET, a ``.sln`` na raiz do target define o target; os ``.csproj`` de ``src/`` e ``tests/``
pertencem a ele. Sem ``.sln``, cada diretório com ``.csproj`` é um target. IDs são únicos no
monorepo: colisão é erro explícito.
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
    "target_id",
]


class Stack(StrEnum):
    """Stacks com suporte no MVP. Adicionar uma é mudança de contrato (ADR)."""

    DOTNET = "dotnet"
    JAVA = "java"
    ANGULAR = "angular"


STACK_MARKERS: Mapping[Stack, tuple[str, ...]] = MappingProxyType(
    {
        Stack.DOTNET: ("*.sln", "*.csproj"),
        Stack.JAVA: ("pom.xml", "build.gradle", "build.gradle.kts"),
        Stack.ANGULAR: ("angular.json",),
    }
)

IGNORED_DIRS: frozenset[str] = frozenset(
    {".git", "node_modules", "bin", "obj", "target", "dist", "build", ".venv", ".angular"}
)


def target_id(path: str) -> str:
    """ID do target pelo padrão de monorepo (ver docstring do módulo)."""
    if not path:
        return "root"
    parts = path.split("/")
    if parts[0] == "apps" and len(parts) >= 3:
        return "-".join(parts[2:])
    if parts[:2] == ["shared", "libraries"] and len(parts) >= 3:
        return "-".join(parts[2:])
    return "-".join(parts)


@dataclass(frozen=True, order=True)
class Target:
    """Um target: diretório, stack e o arquivo marcador que o definiu."""

    path: str
    stack: Stack
    marker: str

    @property
    def id(self) -> str:
        """Identificador global único (diretório, imagens, overlays, checks)."""
        return target_id(self.path)

    @property
    def dockerfile(self) -> str:
        """Dockerfile do target: se existe, o target publica imagem e é implantável."""
        return f"{self.path}/Dockerfile" if self.path else "Dockerfile"


def _is_ignored(path: str) -> bool:
    return any(part in IGNORED_DIRS for part in path.split("/")[:-1])


def _stack_of(filename: str) -> Stack | None:
    for stack, patterns in STACK_MARKERS.items():
        if any(fnmatch(filename, pattern) for pattern in patterns):
            return stack
    return None


def _inside(path: str, directory: str) -> bool:
    return not directory or path == directory or path.startswith(directory + "/")


def _candidates(files: Iterable[str]) -> dict[str, tuple[Stack, str]]:
    """Diretório → (stack, marcador). ``.sln`` vence ``.csproj`` no mesmo diretório."""
    found: dict[str, tuple[Stack, str]] = {}
    for path in sorted(files):
        if _is_ignored(path):
            continue
        directory, filename = posixpath.split(path)
        stack = _stack_of(filename)
        if stack is None:
            continue
        current = found.get(directory)
        if current is not None and current[0] is not stack:
            msg = f"{directory or '.'}: marcadores de {current[0]} e {stack} no mesmo diretório."
            raise ValueError(msg)
        if current is None or filename.endswith(".sln"):
            found[directory] = (stack, path)
    return found


def discover_targets(files: Iterable[str]) -> tuple[Target, ...]:
    """Descobre targets; ``.csproj`` dentro de um target ``.sln`` pertence a ele."""
    found = _candidates(files)
    solutions = [d for d, (_, marker) in found.items() if marker.endswith(".sln")]
    targets = [
        Target(directory, stack, marker)
        for directory, (stack, marker) in found.items()
        if marker.endswith(".sln")
        or not any(_inside(directory, s) for s in solutions if s != directory)
    ]
    ids: dict[str, str] = {}
    for target in targets:
        if target.id in ids:
            msg = (
                f"ID de target duplicado '{target.id}': {ids[target.id]} e {target.path}. "
                "Renomeie um dos diretórios (IDs são únicos no monorepo)."
            )
            raise ValueError(msg)
        ids[target.id] = target.path
    return tuple(sorted(targets))


def owner_of(path: str, targets: Iterable[Target]) -> Target | None:
    """Target mais profundo que contém o arquivo (prefixo de diretório mais longo)."""
    best: Target | None = None
    for target in targets:
        if _inside(path, target.path) and (best is None or len(target.path) > len(best.path)):
            best = target
    return best


_PROJECT_REFERENCE = re.compile(r"<ProjectReference\s+Include\s*=\s*\"([^\"]+)\"", re.IGNORECASE)


def dotnet_references(csproj_path: str, content: str) -> tuple[str, ...]:
    """Caminhos (normalizados a partir da raiz) dos ``ProjectReference`` de um .csproj."""
    base = posixpath.dirname(csproj_path)
    refs = (ref.replace("\\", "/") for ref in _PROJECT_REFERENCE.findall(content))
    return tuple(sorted({posixpath.normpath(posixpath.join(base, ref)) for ref in refs}))
