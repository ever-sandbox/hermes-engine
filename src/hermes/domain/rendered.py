"""Imagens de um overlay renderizado: produção só roda ``<registry da org>/<nome>@sha256:...``."""

import re
from collections.abc import Iterable, Iterator, Mapping
from typing import Any

from hermes.domain.findings import Finding, FindingClass, Severity
from hermes.domain.overlay_images import MIGRATION_SUFFIX

__all__ = ["image_finding", "migration_marker_finding", "pinned", "rendered_images"]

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


_FIX = (
    "Produção só roda imagem construída pelo Hermes, por digest, no registry da org. Faça da "
    "imagem um target (Dockerfile) e promova."
)
_MIGRATION_FIX = (
    "Imagem de migração (ADR 0037) sem digest: ela entra no images: do overlay pelo build na main "
    "(com banco.imagem_base) e segue pela promoção, candidata e aceite, mesmo sem o componente. "
    "Inclua o componente liquibase no overlay de produção depois que a promoção trouxer o digest."
)


def _is_migration(image: str) -> bool:
    name = image.split("@", 1)[0].rsplit("/", 1)[-1].split(":", 1)[0]
    return name.endswith(MIGRATION_SUFFIX)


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
        _MIGRATION_FIX if _is_migration(image) else _FIX,
        directory,
        waivable=False,
    )


_MARKER_LABEL = "hermes/banco"
_MARKER_VALUE = "versao"


def _banco_label(doc: Any) -> str | None:
    if not isinstance(doc, Mapping):
        return None
    labels = (doc.get("metadata") or {}).get("labels") or {}
    value = labels.get(_MARKER_LABEL) if isinstance(labels, Mapping) else None
    return str(value) if value is not None else None


def migration_marker_finding(directory: str, docs: Iterable[Any]) -> Finding | None:
    """DB007 no render: Jobs do componente ``liquibase`` sem o marcador ``<target>-banco-versao``.

    Os Jobs são hooks do Argo CD, e hook não conta na comparação: sem um recurso acompanhado que
    mude com o digest de migração, a Application fica ``Synced`` e a migração não roda (cópia
    antiga do componente)."""
    found = [(d.get("kind"), _banco_label(d)) for d in docs if _banco_label(d) is not None]
    jobs = any(kind == "Job" for kind, _ in found)
    marker = any(kind == "PodTemplate" and v == _MARKER_VALUE for kind, v in found)
    if not jobs or marker:
        return None
    return Finding(
        "DB007",
        Severity.WARN,
        FindingClass.POLICY,
        f"{directory}: o componente liquibase do overlay não tem o marcador <target>-banco-versao. "
        "Os Jobs de migração são hooks do Argo CD, que não contam na comparação: uma promoção "
        "que só troca o digest de <target>-banco (aplicação igual), ou o PR que inclui o "
        "componente, deixa a Application Synced, e a migração não roda.",
        "Atualize a cópia do componente em infra/kubernetes/components/liquibase/ com a do "
        "engine (components/liquibase/, com o versao.yaml): o PodTemplate inerte leva o digest da "
        "migração e faz o Argo CD sincronizar quando ele muda, sem reiniciar a aplicação.",
        directory,
    )
