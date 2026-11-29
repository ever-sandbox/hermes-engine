"""Hash de conteúdo de cada target a partir dos blobs do git (ver ``domain/content_hash``)."""

from collections.abc import Mapping, Sequence

from hermes.adapters.git import GitRepo
from hermes.domain.content_hash import closure, content_hash, in_root_target, in_target_content
from hermes.domain.targets import Target

__all__ = ["target_hashes"]


def target_hashes(
    repo: GitRepo, rev: str, targets: Sequence[Target], graph: Mapping[str, frozenset[str]]
) -> dict[str, str]:
    """Alvo -> hash dos arquivos dele e das dependências internas na revisão."""
    by_id = {t.id: t for t in targets}
    hashes: dict[str, str] = {}
    for target in targets:
        if not target.path:
            entries = [e for e in repo.tree_entries(rev, ()) if in_root_target(e[0])]
            hashes[target.id] = content_hash(entries)
            continue
        paths = tuple(sorted(by_id[i].path for i in closure(target.id, graph) if i in by_id))
        files = repo.tree_entries(rev, paths)
        hashes[target.id] = content_hash(e for e in files if in_target_content(e[0], paths))
    return hashes
