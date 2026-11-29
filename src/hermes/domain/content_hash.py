"""Hash de conteúdo do target: identidade do que entra na imagem, independente do commit.

Mesmos arquivos (do target e das dependências internas) = mesmo hash = mesma imagem. O build
da main reaproveita a imagem já publicada com a etiqueta ``hash-<40>`` em vez de reconstruir,
e o digest não muda quando só a configuração do repositório mudou.
"""

import hashlib
from collections.abc import Iterable, Mapping

__all__ = [
    "CACHE_TAG_PREFIX",
    "DOCS_EXCLUDED",
    "ROOT_EXCLUDED",
    "cache_tag",
    "closure",
    "content_hash",
    "in_root_target",
    "in_target_content",
]

CACHE_TAG_PREFIX = "hash-"
DOCS_EXCLUDED = ("docs/", "mkdocs.yml", "catalog-info.yaml")
"""Documentação (TechDocs e catálogo do Backstage), relativa à pasta do target: não entra na
imagem, em nenhum target (ADR 0016)."""
ROOT_EXCLUDED = (".github/", ".hermes/", "hermes.yml", "infra/", *DOCS_EXCLUDED)
"""O que não é do target na raiz: ambientes, workflows, configuração do Hermes e documentação."""


def in_root_target(path: str) -> bool:
    """Se o arquivo conta para o target na raiz do repositório."""
    return not path.startswith(ROOT_EXCLUDED)


def in_target_content(path: str, roots: Iterable[str]) -> bool:
    """Se o arquivo, dentro de uma das pastas ``roots``, conta para o hash de conteúdo.

    O que fica fora é a documentação no topo da pasta do target (``<pasta>/docs/``,
    ``<pasta>/mkdocs.yml``, ``<pasta>/catalog-info.yaml``). Com pastas aninhadas vale a mais
    funda; arquivo fora de todas as pastas conta (quem escolhe as pastas é quem chama).
    """
    owners = [r.rstrip("/") + "/" for r in roots if path.startswith(r.rstrip("/") + "/")]
    if not owners:
        return True
    relative = path[len(max(owners, key=len)) :]
    return not relative.startswith(DOCS_EXCLUDED)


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
