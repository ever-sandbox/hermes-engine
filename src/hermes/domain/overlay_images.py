"""Imagens de um overlay: a da aplicação e, com migrações de banco, a de migração (ADR 0037).

O overlay de um target num ambiente tem até duas entradas em ``images:``, ambas por digest:

- ``<registry>/<repositório>/<target>``: a aplicação;
- ``<registry>/<repositório>/<target>-banco``: as migrações Liquibase do target (Job ``PreSync``
  do Argo CD).

A entrada pode ter ``newName`` (ADR 0039): ``name`` é o nome que a base usa (o Kustomize troca
por ele) e ``newName`` a imagem publicada. É assim que um overlay criado antes da v0.44 (base com
``<registry>/<target>``) recebe a imagem ``<registry>/<repositório>/<target>``.

As duas andam juntas: promover, liberar para produção ou voltar um ambiente leva os dois digests.
Puro: recebe o documento do kustomization já lido.
"""

from collections.abc import Mapping
from typing import Any, NamedTuple

__all__ = [
    "MIGRATION_SUFFIX",
    "ImageRef",
    "entry_image",
    "images_of",
    "is_app_image",
    "is_migration_image",
    "migration_doc",
    "migration_from_doc",
    "migration_image",
    "released_digests",
]

MIGRATION_SUFFIX = "-banco"
"""Sufixo da imagem de migração: ``<registry>/<repositório>/<target>-banco`` (o mesmo nome dos
Jobs)."""


class ImageRef(NamedTuple):
    """Imagem da aplicação de um target num ambiente e, se houver, a de migração.

    A igualdade compara as duas: um ambiente com a mesma aplicação e outra migração é diferente
    (a promoção precisa levar a migração nova)."""

    image: str
    digest: str
    migration: tuple[str, str] | None = None
    """(imagem, digest) da imagem de migração; ``None`` = o target não tem migrações."""

    def with_migration(self, migration: tuple[str, str] | None) -> "ImageRef":
        """A mesma aplicação com outra imagem de migração."""
        return ImageRef(self.image, self.digest, migration)


def migration_doc(migration: tuple[str, str] | None) -> dict[str, Any]:
    """``{"banco": {imagem, digest}}`` para os registros do Hermes (origem, candidata, hotfix);
    sem imagem de migração, vazio (o registro fica igual ao das versões anteriores)."""
    if migration is None:
        return {}
    return {"banco": {"imagem": migration[0], "digest": migration[1]}}


def migration_from_doc(found: Any) -> tuple[str, str] | None:
    """O ``banco`` de um registro do Hermes; ausente (registro antigo) ou incompleto = ``None``."""
    if not isinstance(found, Mapping) or not found.get("imagem") or not found.get("digest"):
        return None
    return str(found["imagem"]), str(found["digest"])


def released_digests(ref: ImageRef) -> tuple[str, ...]:
    """Os digests que um registro libera para o ambiente: o da aplicação e o da migração."""
    return (ref.digest, *((ref.migration[1],) if ref.migration else ()))


def migration_image(app_image: str) -> str:
    """Nome da imagem de migração a partir do nome da imagem da aplicação."""
    return f"{app_image}{MIGRATION_SUFFIX}"


def entry_image(entry: Mapping[str, Any]) -> str:
    """A imagem que uma entrada de ``images:`` põe no ambiente: ``newName`` ou, sem ele,
    ``name`` (ADR 0039)."""
    return str(entry.get("newName") or entry.get("name") or "")


def _last(name: str) -> str:
    return name.rsplit("/", 1)[-1]


def is_migration_image(name: str, target: str) -> bool:
    """A entrada é a imagem de migração do target (qualquer registry)?"""
    return _last(name) == f"{target}{MIGRATION_SUFFIX}"


def is_app_image(name: str, target: str) -> bool:
    """A entrada é a imagem da aplicação do target: ``<target>`` ou o nome antigo
    ``<produto>-<target>`` (até a v0.19), nunca a de migração."""
    last = _last(name)
    return not is_migration_image(name, target) and (last == target or last.endswith(f"-{target}"))


def images_of(doc: Mapping[str, Any] | None, target: str) -> ImageRef | None:
    """A imagem da aplicação e a de migração do target, se o overlay tiver. A da aplicação é a
    que tem o nome do target; sem ela, a primeira com digest que não é a de migração. Sem imagem
    da aplicação com digest, ``None``."""
    images = [i for i in (doc or {}).get("images", []) or [] if isinstance(i, dict)]
    pinned = [(entry_image(i), str(i["digest"])) for i in images if i.get("digest")]
    named = [(n, d) for n, d in pinned if is_app_image(n, target)]
    others = [(n, d) for n, d in pinned if not is_migration_image(n, target)]
    migration = [(n, d) for n, d in pinned if is_migration_image(n, target)]
    app = named or others
    if not app:
        return None
    return ImageRef(app[0][0], app[0][1], migration[0] if migration else None)
