"""Imagens de um overlay renderizado: produção só roda ``<registry da org>/<nome>@sha256:...``."""

import re
from collections.abc import Iterable, Iterator, Mapping
from typing import Any

from hermes.domain.findings import Finding, FindingClass, Severity

__all__ = ["image_finding", "pinned", "rendered_images"]

_PINNED = re.compile(
    r"^(?P<name>[a-z0-9.-]+(?::[0-9]+)?(?:/[a-z0-9._-]+)+)@(?P<digest>sha256:[a-f0-9]{64})$"
)
_DATA_KINDS = frozenset({"ConfigMap", "Secret"})
_DATA_FIELDS = frozenset({"data", "binaryData", "stringData"})


def _image(value: Any) -> str | None:
    """Texto da imagem: campo simples, ``image.reference`` (volume) ou repositório + tag."""
    if isinstance(value, str):
        return value
    if not isinstance(value, Mapping):
        return None
    reference, repository = value.get("reference"), value.get("repository")
    if isinstance(reference, str):
        return reference
    if not isinstance(repository, str):
        return None
    digest, tag = value.get("digest"), value.get("tag")
    return f"{repository}@{digest}" if digest else f"{repository}:{tag}" if tag else repository


def _walk(value: Any) -> Iterator[str]:
    if isinstance(value, list):
        for item in value:
            yield from _walk(item)
    if not isinstance(value, Mapping):
        return
    for key, item in value.items():
        image = _image(item) if key == "image" else None
        if image is not None:
            yield image
        yield from _walk(item)


def rendered_images(docs: Iterable[Any]) -> list[str]:
    """Imagens de todos os documentos, em qualquer profundidade (contêiner, init, efêmero, volume
    e recursos customizados com o campo ``image``). Texto de ConfigMap e metadados não contam."""
    found: list[str] = []
    for doc in docs:
        if not isinstance(doc, Mapping):
            continue
        skip = {"metadata", *(_DATA_FIELDS if doc.get("kind") in _DATA_KINDS else ())}
        found += _walk({k: v for k, v in doc.items() if k not in skip})
    return sorted(set(found))


def pinned(image: str) -> tuple[str, str] | None:
    """(nome, digest) da imagem fixada por digest e sem tag; senão ``None``."""
    match = _PINNED.match(image)
    return (match["name"], match["digest"]) if match else None


def image_finding(directory: str, image: str, registry: str | None) -> Finding | None:
    """CFG011 no render: imagem sem digest, com tag ou fora do registry da org."""
    found = pinned(image)
    if found is None:
        problem = "sem digest sha256 ou com tag"
    elif registry is not None and not found[0].startswith(registry.rstrip("/") + "/"):
        problem = f"fora do registry da org ({registry})"
    else:
        return None
    return Finding(
        "CFG011",
        Severity.BLOCK,
        FindingClass.VALIDATION,
        f"{directory}: o render roda a imagem {image}, {problem}.",
        "Produção só roda imagem construída pelo Hermes, por digest, no registry da org. Faça da "
        "imagem um target (Dockerfile) e promova.",
        directory,
        waivable=False,
    )
