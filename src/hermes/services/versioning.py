"""SemVer de cada target a partir das tags e dos commits do git (ADR 0013)."""

from collections.abc import Sequence

from hermes.adapters.git import GitError, GitRepo
from hermes.contracts.report import VersionInfo
from hermes.domain.content_hash import DOCS_EXCLUDED, ROOT_EXCLUDED
from hermes.domain.targets import Target
from hermes.domain.versioning import (
    commit_level,
    latest_stable,
    max_level,
    next_version,
    release_tag,
    tag_prefix,
)

__all__ = ["target_paths", "target_versions"]

_ROOT_EXCLUDES = (".", *(f":(exclude){p}" for p in ROOT_EXCLUDED))


def target_paths(target: Target) -> tuple[str, ...]:
    """Caminhos que versionam o target: o mesmo que entra no hash de conteúdo (ADR 0016).

    O da raiz ignora infra e configuração do Hermes; todos ignoram a própria documentação.
    """
    if not target.path:
        return _ROOT_EXCLUDES
    return (target.path, *(f":(exclude){target.path}/{p}" for p in DOCS_EXCLUDED))


def target_versions(
    repo: GitRepo, head: str, targets: Sequence[Target], all_ids: Sequence[str]
) -> tuple[VersionInfo, ...]:
    """Versão de cada target; sem tags ou histórico legível, devolve vazio (só informativo)."""
    try:
        tags = repo.tags()
        return tuple(_version(repo, head, t, tags, all_ids) for t in targets)
    except GitError:
        return ()


def _version(
    repo: GitRepo, head: str, target: Target, tags: Sequence[str], all_ids: Sequence[str]
) -> VersionInfo:
    prefix = tag_prefix(target.id, not target.path)
    last = latest_stable(tags, prefix)
    since = release_tag(prefix, last) if last else None
    messages = repo.messages(since, head, target_paths(target))
    level = max_level(commit_level(m, target.id, all_ids) for m in messages)
    return VersionInfo(
        target=target.id,
        version=str(next_version(last, level)),
        previous=str(last) if last else None,
        level=level,
    )
