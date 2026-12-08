"""Hash de conteúdo de cada target a partir dos blobs do git (ver ``domain/content_hash``)."""

from collections.abc import Collection, Mapping, Sequence

from hermes.adapters.git import GitRepo
from hermes.domain.content_hash import (
    closure,
    content_hash,
    in_root_target,
    in_target_content,
    is_shared_input,
    outside_targets,
)
from hermes.domain.database import migration_folder
from hermes.domain.targets import Target

__all__ = ["target_hashes"]


def target_hashes(
    repo: GitRepo,
    rev: str,
    targets: Sequence[Target],
    graph: Mapping[str, frozenset[str]],
    only: Collection[str] | None = None,
) -> dict[str, str]:
    """Alvo -> hash dos arquivos dele, das dependências internas, das entradas compartilhadas
    do build (``is_shared_input``) e das migrações dele (``infra/database/liquibase/<alvo>/``)
    na revisão. ``only`` limita os alvos calculados."""
    every = repo.tree_entries(rev, ())
    loose = [e for e in every if outside_targets(e[0], targets)]
    by_id = {t.id: t for t in targets}
    hashes: dict[str, str] = {}
    for target in targets:
        if only is not None and target.id not in only:
            continue
        # As migrações do target (ADR 0037) são conteúdo dele: mudar só elas é versão nova.
        migrations = [e for e in every if e[0].startswith(migration_folder(target.id))]
        if not target.path:
            entries = [e for e in every if in_root_target(e[0])]
            hashes[target.id] = content_hash([*entries, *migrations])
            continue
        owners = frozenset(i for i in closure(target.id, graph) if i in by_id)
        paths = tuple(sorted(by_id[i].path for i in owners))
        files = [e for e in repo.tree_entries(rev, paths) if in_target_content(e[0], paths)]
        shared = [e for e in loose if is_shared_input(e[0], owners, targets)]
        hashes[target.id] = content_hash([*files, *shared, *migrations])
    return hashes
