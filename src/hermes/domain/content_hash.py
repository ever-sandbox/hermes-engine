"""Hash de conteúdo do target: identidade do que entra na imagem, independente do commit.

Mesmos arquivos (do target e das dependências internas) = mesmo hash = mesma imagem. O build
da main reaproveita a imagem já publicada com a etiqueta ``hash-<40>`` em vez de reconstruir,
e o digest não muda quando só a configuração do repositório mudou.
"""

import hashlib
from collections.abc import Iterable, Mapping

__all__ = [
    "CACHE_TAG_PREFIX",
    "ROOT_EXCLUDED",
    "cache_tag",
    "closure",
    "content_hash",
    "in_root_target",
]

CACHE_TAG_PREFIX = "hash-"
ROOT_EXCLUDED = (
    "infra/",
    ".github/",
    ".hermes/",
    "hermes.yml",
    "docs/",
    "mkdocs.yml",
    "catalog-info.yaml",
)
"""O que não é do target na raiz: ambientes, workflows, configuração do Hermes e documentação
(TechDocs e catálogo do Backstage), que não entram na imagem."""


def in_root_target(path: str) -> bool:
    """Se o arquivo conta para o target na raiz do repositório."""
    return not path.startswith(ROOT_EXCLUDED)


def closure(target: str, graph: Mapping[str, frozenset[str]]) -> frozenset[str]:
    """O target e todas as dependências internas (transitivas)."""
    seen: set[str] = set()
    pending = [target]
    while pending:
        current = pending.pop()
        if current not in seen:
            seen.add(current)
            pending.extend(graph.get(current, ()))
    return frozenset(seen)


def content_hash(entries: Iterable[tuple[str, str]]) -> str:
    """sha256 dos pares (caminho, blob do git), em ordem."""
    digest = hashlib.sha256()
    for path, blob in sorted(set(entries)):
        digest.update(f"{blob} {path}\n".encode())
    return "sha256:" + digest.hexdigest()


def cache_tag(value: str) -> str:
    """Etiqueta da imagem para o hash (OCI: até 128 caracteres; 40 hex bastam)."""
    return CACHE_TAG_PREFIX + value.removeprefix("sha256:")[:40]
