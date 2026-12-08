"""SemVer de cada target a partir das tags e dos commits do git (ADR 0013)."""

from collections.abc import Sequence
from dataclasses import dataclass

from hermes.adapters.git import GitError, GitRepo
from hermes.contracts.report import VersionInfo
from hermes.domain.content_hash import DOCS_EXCLUDED, ROOT_EXCLUDED
from hermes.domain.database import migration_folder
from hermes.domain.maintenance import LINE_PREFIX, VersionScope, main_version
from hermes.domain.targets import Target
from hermes.domain.versioning import (
    commit_level,
    content_level,
    latest_stable,
    next_version,
    release_tag,
    tag_prefix,
)

__all__ = ["PrPreview", "target_messages", "target_paths", "target_versions"]

_ROOT_EXCLUDES = (".", *(f":(exclude){p}" for p in ROOT_EXCLUDED))


@dataclass(frozen=True)
class PrPreview:
    """PR em avaliação (pull_request/fila de merge): a base e o título do PR.

    O squash usa o título do PR como mensagem do commit que entra na base. Por isso a prévia
    da versão conta o título no lugar dos commits da branch.
    """

    base_sha: str
    title: str


def target_paths(target: Target) -> tuple[str, ...]:
    """Caminhos que versionam o target: o mesmo que entra no hash de conteúdo (ADR 0016), com a
    pasta das migrações dele (ADR 0037).

    O da raiz ignora infra e configuração do Hermes; todos ignoram a própria documentação. No da
    raiz, a pasta das migrações (dentro de ``infra/``) fica de fora daqui: o git não reinclui o
    que um ``:(exclude)`` tirou, e ``target_messages`` a lê à parte.
    """
    if not target.path:
        return _ROOT_EXCLUDES
    docs = (f":(exclude){target.path}/{p}" for p in DOCS_EXCLUDED)
    return (target.path, migration_folder(target.id), *docs)


def target_messages(repo: GitRepo, since: str | None, head: str, target: Target) -> tuple[str, ...]:
    """Mensagens dos commits em ``since..head`` que mudam o target (código ou migrações)."""
    found = repo.messages(since, head, target_paths(target))
    if target.path:
        return found
    migrations = repo.messages(since, head, (migration_folder(target.id),))
    return tuple(dict.fromkeys((*found, *migrations)))


def target_versions(
    repo: GitRepo,
    head: str,
    targets: Sequence[Target],
    all_ids: Sequence[str],
    pr: PrPreview | None = None,
    lines: bool = False,
) -> tuple[VersionInfo, ...]:
    """Versão de cada target; sem tags ou histórico legível, devolve vazio (só informativo).

    Com ``pr``, a prévia é a do squash: commits da base desde a última tag mais o título do PR
    (se o PR toca o target). Sem ``pr`` (push), valem os commits até ``head``. Com ``lines``
    (linhas de manutenção ligadas, ADR 0026), as tags das linhas não são base da main.
    """
    try:
        scope = _scope(repo, pr.base_sha if pr else head) if lines else None
        tags = scope.merged if scope else repo.tags()
        ctx = _Context(tags, all_ids, pr, scope)
        return tuple(_version(repo, head, t, ctx) for t in targets)
    except GitError:
        return ()


def _scope(repo: GitRepo, rev: str) -> VersionScope:
    return VersionScope(repo.tags_merged(rev), repo.tags(), repo.remote_branches(LINE_PREFIX))


@dataclass(frozen=True)
class _Context:
    tags: Sequence[str]
    all_ids: Sequence[str]
    pr: PrPreview | None
    scope: VersionScope | None


def _messages(
    repo: GitRepo, head: str, since: str | None, target: Target, pr: PrPreview | None
) -> tuple[str, ...]:
    """Mensagens que versionam o target, como ficarão depois do squash do PR."""
    if pr is None:
        return target_messages(repo, since, head, target)
    on_base = target_messages(repo, since, pr.base_sha, target)
    touched = bool(target_messages(repo, pr.base_sha, head, target))
    return (pr.title, *on_base) if touched else on_base


def _version(repo: GitRepo, head: str, target: Target, ctx: _Context) -> VersionInfo:
    prefix = tag_prefix(target.id, not target.path)
    last = latest_stable(ctx.tags, prefix)
    since = release_tag(prefix, last) if last else None
    messages = _messages(repo, head, since, target, ctx.pr)
    level = content_level(commit_level(m, target.id, ctx.all_ids) for m in messages)
    version = next_version(last, level)
    if ctx.scope is not None:
        version = main_version(last, level, ctx.scope, prefix, version)
    return VersionInfo(
        target=target.id,
        version=str(version),
        previous=str(last) if last else None,
        level=level,
    )
