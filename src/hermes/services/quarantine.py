"""Quarentena de uma revisão: rejeições do histórico dos overlays menos as liberações (ADR 0028).

Uma leitura do histórico inteiro dos overlays (``git log --raw``) e uma dos conteúdos
(``git cat-file --batch``): o custo não cresce com o número de targets.
"""

from collections.abc import Mapping
from typing import Any

from hermes.adapters.git import GitRepo
from hermes.adapters.yaml_loader import ContractError, load_yaml, parse_contract
from hermes.contracts.quarantine import QuarantineRelease
from hermes.domain.hotfix import is_hotfix_commit
from hermes.domain.promotion import (
    ORIGIN_FILE,
    OVERLAY_ROOT,
    origin_path,
    overlay_path,
    parse_overlay_path,
)
from hermes.domain.quarantine import (
    RELEASES_PREFIX,
    Build,
    Change,
    Quarantine,
    Rejected,
    Released,
    rejections,
)
from hermes.domain.rollback import is_promotion_commit

__all__ = ["load_quarantine", "rejected_in", "released_in"]


def _doc(text: str | None, path: str) -> dict[str, Any]:
    try:
        doc = load_yaml(text or "", path)
    except ContractError:
        return {}
    return doc if isinstance(doc, dict) else {}


def _digests(text: str | None, path: str) -> frozenset[str]:
    images = _doc(text, path).get("images") or []
    found = (i.get("digest") for i in images if isinstance(i, dict)) if images else ()
    return frozenset(str(d) for d in found if d)


def _changes(repo: GitRepo, rev: str) -> list[Change]:
    log = repo.path_log(rev, OVERLAY_ROOT)
    texts = repo.blobs(b for _, files in log for path, b in files if b and _relevant(path))
    built: dict[tuple[str, str], Mapping[str, Build]] = {}
    changes: list[Change] = []
    for commit, files in log:
        before = dict(built)
        overlays: list[tuple[tuple[str, str], frozenset[str]]] = []
        for path, blob in files:
            key = parse_overlay_path(path)
            if key is None or not _relevant(path):
                continue
            text = texts.get(blob) if blob else None
            if path == origin_path(*key):
                built[key] = _build(text, path)
            elif path == overlay_path(*key):
                overlays.append((key, _digests(text, path)))
        for key, digests in overlays:
            after = [b.content_hash for d, b in built.get(key, {}).items() if d in digests]
            restored = after[0] if after else None
            changes.append(Change(commit, key, digests, before.get(key, {}), restored))
    return changes


def _build(text: str | None, path: str) -> Mapping[str, Build]:
    doc = _doc(text, path)
    if not doc.get("digest"):
        return {}
    content = str(doc["hash_conteudo"]) if doc.get("hash_conteudo") else None
    return {str(doc["digest"]): Build(str(doc.get("commit")), content)}


def _relevant(path: str) -> bool:
    return path.endswith(("/kustomization.yaml", f"/{ORIGIN_FILE}"))


def rejected_in(repo: GitRepo, rev: str) -> list[Rejected]:
    """Rejeições do histórico até ``rev``, com ou sem liberação."""

    def voluntary(commit: str) -> bool:
        subject = repo.subject(commit)
        return is_promotion_commit(subject) or is_hotfix_commit(subject)

    return rejections(_changes(repo, rev), voluntary)


def released_in(repo: GitRepo, rev: str) -> list[Released]:
    """Liberações válidas na revisão (arquivo ilegível não libera nada)."""
    found: list[Released] = []
    for path in repo.list_files(rev):
        if not path.startswith(RELEASES_PREFIX):
            continue
        try:
            item = parse_contract(repo.read_file(rev, path) or "", path, QuarantineRelease)
        except ContractError:
            continue
        found.append(Released(item.alvo, item.ambiente, item.digest, item.rollback))
    return found


def load_quarantine(repo: GitRepo, rev: str) -> Quarantine:
    """Quarentena em vigor na revisão. Clone raso é recusado: esconderia rejeições."""
    repo.ensure_full_history()
    rejected = Quarantine(tuple(rejected_in(repo, rev)))
    return rejected.without(released_in(repo, rev)) if rejected.active else rejected
