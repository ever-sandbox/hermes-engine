"""Prova de que um PR de rollback só volta digests que o ambiente já usou.

A isenção do rollback (ENV001 e LIN008) não pode vir só do título e da branch, que são de quem
abre o PR. Aqui o PR é conferido por inteiro contra o histórico da base: cada overlay muda só de
digest, para um par (imagem, digest) que já esteve nele, e cada ``hermes-origem.yaml`` é
removido ou volta a um conteúdo que já teve.
"""

from collections.abc import Callable, Sequence
from typing import Any

from hermes.adapters.git import GitRepo
from hermes.adapters.yaml_loader import ContractError, load_yaml
from hermes.domain.promotion import origin_path, overlay_path, parse_overlay_path, with_image_digest

__all__ = ["proven_rollback"]

Reader = Callable[[str], str | None]
_HISTORY = 200


def proven_rollback(repo: GitRepo, base: str, changed: Sequence[str], read_head: Reader) -> bool:
    """Todo arquivo alterado é overlay ou origem voltando a um estado que a base já teve?"""
    return bool(changed) and all(_seen_before(repo, base, p, read_head(p)) for p in changed)


def _seen_before(repo: GitRepo, base: str, path: str, text: str | None) -> bool:
    parsed = parse_overlay_path(path)
    if parsed is None:
        return False
    if path == origin_path(*parsed):
        return text is None or any(text == old for old in _versions(repo, base, path))
    return path == overlay_path(*parsed) and _only_old_images(repo, base, path, text)


def _versions(repo: GitRepo, base: str, path: str) -> list[str]:
    texts = (repo.read_file(sha, path) for sha in repo.file_history(base, path, _HISTORY))
    return [t for t in texts if t is not None]


def _only_old_images(repo: GitRepo, base: str, path: str, text: str | None) -> bool:
    head, current = _doc(text, path), _doc(repo.read_file(base, path), path)
    if head is None or current is None:
        return False
    if _rest(head) != _rest(current) or not _images(head):
        return False
    used = {i for t in _versions(repo, base, path) if (d := _doc(t, path)) for i in _images(d)}
    return _images(head) <= used


def _doc(text: str | None, path: str) -> dict[str, Any] | None:
    try:
        doc = load_yaml(text or "", path)
    except ContractError:
        return None
    return doc if isinstance(doc, dict) else None


def _rest(doc: dict[str, Any]) -> dict[str, Any]:
    """O overlay fora ``images``, com os campos que o Hermes completa ao regravar."""
    return {k: v for k, v in with_image_digest(doc, "", "").items() if k != "images"}


def _images(doc: dict[str, Any]) -> set[tuple[tuple[str, str], ...]]:
    """Cada entrada de ``images`` inteira (nome, digest e qualquer outro campo)."""
    found = doc.get("images") or []
    return {
        tuple(sorted((str(k), str(v)) for k, v in i.items())) for i in found if isinstance(i, dict)
    }
