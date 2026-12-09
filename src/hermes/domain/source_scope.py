"""Pastas de build que ficam fora do código montado, e as que estão versionadas apesar disso."""

from collections.abc import Iterable

__all__ = ["ENGINE_DIR", "EXCLUDED", "versioned_outputs"]

_ANYWHERE = ("node_modules", "bin", "obj", "target", "dist")
ENGINE_DIR = ".hermes-engine"
"""Onde os workflows do engine põem o código dele, dentro da cópia do repositório: não é do repo."""
_AT_ROOT = (".venv", ENGINE_DIR)
EXCLUDED = (".git", *(f"**/{name}" for name in _ANYWHERE), *_AT_ROOT)
"""O que não é montado nas receitas: saída de build e dependências baixadas."""


def versioned_outputs(files: Iterable[str]) -> tuple[str, ...]:
    """Caminhos excluídos de ``EXCLUDED`` que têm arquivo versionado (a pasta mais alta)."""
    found: set[str] = set()
    for path in files:
        parts = path.split("/")
        for depth, part in enumerate(parts, start=1):
            if part in _ANYWHERE or (depth == 1 and part in _AT_ROOT):
                found.add("/".join(parts[:depth]))
                break
    return tuple(sorted(found))
