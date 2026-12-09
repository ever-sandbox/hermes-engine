"""Promoção por PR de digest: overlays Kustomize, cadeia de ambientes e aprovação de prod.

Um ambiente é só um ponteiro de digest no overlay do alvo. Promover = abrir PR que copia o
digest do ambiente anterior. O mesmo digest atravessa todos os ambientes (build uma vez).
"""

import posixpath
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from hermes.domain.deployments import NO_DEPLOY_CHECK, DeployCheck
from hermes.domain.overlay_images import (
    ImageRef,
    entry_image,
    is_app_image,
    is_migration_image,
    migration_doc,
    migration_from_doc,
)

__all__ = [
    "ORIGIN_FILE",
    "OVERLAY_ROOT",
    "EnvSpec",
    "ImageKeys",
    "Origin",
    "approval_ok",
    "first_environment",
    "image_keys",
    "next_environment",
    "origin_path",
    "overlay_path",
    "parse_overlay_path",
    "promoted_environment",
    "promotion_branch",
    "valid_approvers",
    "with_image_digest",
    "with_images",
]

OVERLAY_ROOT = "infra/kubernetes/kustomize"
_OVERLAY = re.compile(rf"^{re.escape(OVERLAY_ROOT)}/([^/]+)/overlays/([^/]+)/")


@dataclass(frozen=True)
class EnvSpec:
    """Ambiente da cadeia, na forma que o domínio usa."""

    name: str
    promotes_from: str | None
    automatic: bool
    production: bool
    approvers: tuple[str, ...]
    smoke: bool = False
    acceptors: tuple[str, ...] = ()
    deploy: DeployCheck = NO_DEPLOY_CHECK
    """Esperar o CD confirmar a implantação antes de seguir (ADR 0031)."""

    @property
    def acceptance_approvers(self) -> tuple[str, ...]:
        """Quem aceita a candidata (UAT): ``aceite`` ou, se vazio, os aprovadores."""
        return self.acceptors or self.approvers


ORIGIN_FILE = "hermes-origem.yaml"


@dataclass(frozen=True)
class Origin:
    """De onde veio o digest de um overlay: commit e execução do build, e se foi assinado."""

    target: str
    image: str
    digest: str
    commit: str
    run_url: str | None = None
    signed: bool = False
    candidate: int | None = None
    """Candidata aceita que trouxe o digest para o ambiente (só em produção)."""
    version: str | None = None
    """Versão SemVer do target no build do digest (ADR 0013)."""
    content_hash: str | None = None
    """Hash do conteúdo que gerou o digest: sem assinatura, é a prova do cache (ADR 0029)."""
    migration: tuple[str, str] | None = None
    """(imagem, digest) da imagem de migração do mesmo build (ADR 0037); ``None`` = sem banco."""

    def to_doc(self) -> dict[str, Any]:
        """Documento do ``hermes-origem.yaml``."""
        return {
            "alvo": self.target,
            "imagem": self.image,
            "digest": self.digest,
            "commit": self.commit,
            "execucao": self.run_url,
            "assinada": self.signed,
            **({"candidata": self.candidate} if self.candidate is not None else {}),
            **({"versao": self.version} if self.version else {}),
            **({"hash_conteudo": self.content_hash} if self.content_hash else {}),
            **migration_doc(self.migration),
        }

    @classmethod
    def from_doc(cls, doc: Mapping[str, Any]) -> "Origin":
        """Lê o ``hermes-origem.yaml``."""
        return cls(
            target=str(doc["alvo"]),
            image=str(doc["imagem"]),
            digest=str(doc["digest"]),
            commit=str(doc["commit"]),
            run_url=str(doc["execucao"]) if doc.get("execucao") else None,
            signed=bool(doc.get("assinada", False)),
            candidate=int(doc["candidata"]) if doc.get("candidata") is not None else None,
            version=str(doc["versao"]) if doc.get("versao") else None,
            content_hash=str(doc["hash_conteudo"]) if doc.get("hash_conteudo") else None,
            migration=migration_from_doc(doc.get("banco")),
        )


def origin_path(target_id: str, env: str) -> str:
    """Arquivo de origem ao lado do kustomization do alvo no ambiente."""
    return posixpath.join(OVERLAY_ROOT, target_id, "overlays", env, ORIGIN_FILE)


def overlay_path(target_id: str, env: str) -> str:
    """Caminho do kustomization do alvo no ambiente."""
    return posixpath.join(OVERLAY_ROOT, target_id, "overlays", env, "kustomization.yaml")


def parse_overlay_path(path: str) -> tuple[str, str] | None:
    """(alvo, ambiente) de um caminho de overlay, ou ``None``."""
    match = _OVERLAY.match(path)
    return (match.group(1), match.group(2)) if match else None


def first_environment(envs: Sequence[EnvSpec]) -> EnvSpec:
    """Primeiro ambiente da cadeia (o único sem ``promove_de``)."""
    return next(e for e in envs if e.promotes_from is None)


def next_environment(envs: Sequence[EnvSpec], current: str) -> EnvSpec | None:
    """Ambiente seguinte na cadeia, ou ``None`` se ``current`` é o último."""
    return next((e for e in envs if e.promotes_from == current), None)


def promoted_environment(changed: Iterable[str], envs: Sequence[EnvSpec]) -> str | None:
    """Se o commit só mexeu em overlays de UM ambiente, é uma promoção para ele."""
    names = {e.name for e in envs}
    found: set[str] = set()
    for path in changed:
        parsed = parse_overlay_path(path)
        if parsed is None or parsed[1] not in names:
            return None
        found.add(parsed[1])
    return found.pop() if len(found) == 1 else None


def promotion_branch(env: str, sha: str) -> str:
    """Branch do PR de promoção (o prefixo identifica PRs anteriores do mesmo ambiente)."""
    return f"hermes/promover-{env}-{sha[:7]}"


def _same_target(name: str, image: str, target: str | None) -> bool:
    """Entrada da mesma imagem: mesmo nome ou, com ``target``, outro nome do mesmo papel.

    A aplicação e a migração (``<target>-banco``, ADR 0037) são papéis distintos: trocar uma
    nunca apaga a outra. O papel é dado pelo último segmento do nome, então valem os nomes
    antigos: ``<registry>/<alvo>`` (até a v0.43), ``<produto>-<alvo>`` (até a v0.19) e o
    mesmo nome em outro registry."""
    if name == image:
        return True
    if target is None:
        return False
    if is_migration_image(image, target):
        return is_migration_image(name, target)
    return is_app_image(name, target)


def _matches(entry: Mapping[str, Any], image: str, target: str | None) -> bool:
    names = {str(entry.get("name", "")), entry_image(entry)}
    return any(_same_target(n, image, target) for n in names)


ImageKeys = tuple[str | None, str | None]
"""Nome que a base do target usa para (aplicação, migração), lido de outro overlay do target:
a chave ``name`` da entrada de ``images:`` (ADR 0039). ``None`` = nenhum overlay tem."""


def image_keys(docs: Iterable[Mapping[str, Any] | None], target: str) -> ImageKeys:
    """O ``name`` das entradas de aplicação e de migração do target em outros overlays dele."""
    app: str | None = None
    migration: str | None = None
    for doc in docs:
        if not isinstance(doc, Mapping):
            continue
        for entry in doc.get("images", []) or []:
            name = str(entry.get("name", "")) if isinstance(entry, Mapping) else ""
            if not name:
                continue
            if is_migration_image(name, target):
                migration = migration or name
            elif is_app_image(name, target):
                app = app or name
    return app, migration


def with_image_digest(
    doc: Mapping[str, Any] | None,
    image: str,
    digest: str,
    target: str | None = None,
    key: str | None = None,
) -> dict[str, Any]:
    """Kustomization com a imagem apontando para o digest (sem ``newTag``). Com ``target``,
    a entrada antiga do mesmo alvo e do mesmo papel (outro nome de imagem) é substituída.

    O ``name`` da entrada é o nome que a base usa (é por ele que o Kustomize troca a imagem): o
    da entrada antiga ou, sem ela, ``key`` (o de outro overlay do target); sem nenhum dos dois, a
    própria imagem. Se ele difere da imagem, ela vai em ``newName`` (ADR 0039): um overlay criado
    antes da v0.44 recebe ``<registry>/<repositório>/<alvo>`` sem mexer na base."""
    result: dict[str, Any] = dict(doc or {})
    result.setdefault("apiVersion", "kustomize.config.k8s.io/v1beta1")
    result.setdefault("kind", "Kustomization")
    result.setdefault("resources", ["../../base"])
    current = [dict(i) for i in result.get("images", []) or [] if isinstance(i, Mapping)]
    same = [i for i in current if _matches(i, image, target)]
    images = [i for i in current if not _matches(i, image, target)]
    name = next((str(i["name"]) for i in same if i.get("name")), None) or key or image
    entry: dict[str, Any] = {"name": name}
    if name != image:
        entry["newName"] = image
    entry["digest"] = digest
    images.append(entry)
    result["images"] = sorted(images, key=lambda i: str(i["name"]))
    return result


def with_images(
    doc: Mapping[str, Any] | None,
    ref: ImageRef,
    target: str,
    keys: ImageKeys = (None, None),
) -> dict[str, Any]:
    """Kustomization com os dois digests do target: aplicação e, se houver, migração.

    Sem migração em ``ref``, a entrada de migração que o overlay já tem fica como está. ``keys``:
    o nome que a base usa, para overlay sem a entrada (``image_keys``)."""
    result = with_image_digest(doc, ref.image, ref.digest, target, keys[0])
    if ref.migration is not None:
        result = with_image_digest(result, *ref.migration, target, keys[1])
    return result


_DECISIONS = frozenset({"APPROVED", "CHANGES_REQUESTED", "DISMISSED"})


def valid_approvers(
    reviews: Iterable[tuple[str, str]],
    author: str,
    allowed: Iterable[str] | None,
    allow_author: bool = False,
) -> list[str]:
    """Quem aprovou e conta: última decisão APPROVED, permitido, e não o autor (salvo modo dev).

    Comentário (COMMENTED) não é decisão: não anula a aprovação. CHANGES_REQUESTED e DISMISSED
    anulam.
    """
    latest: dict[str, str] = {}
    for user, state in reviews:
        if state in _DECISIONS:
            latest[user] = state
    allowed_set = set(allowed) if allowed is not None else None
    return sorted(
        user
        for user, state in latest.items()
        if state == "APPROVED"
        and (allow_author or user != author)
        and (allowed_set is None or user in allowed_set or (allow_author and user == author))
    )


def approval_ok(
    reviews: Iterable[tuple[str, str]],
    author: str,
    allowed: Iterable[str] | None,
    allow_author: bool = False,
) -> bool:
    """Há APPROVED de alguém permitido? O autor só conta com ``allow_author`` (modo dev)."""
    return bool(valid_approvers(reviews, author, allowed, allow_author))
