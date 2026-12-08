"""Fatos das regras de banco (ADR 0037): os changelogs que o PR mexeu, lidos pelo git.

Compara o ancestral comum (``base...head``) com o head, só em ``infra/database/liquibase/``.
Tudo aqui é leitura; as regras ficam em ``domain/database_rules``.
"""

from collections.abc import Iterable

from hermes.adapters.git import GitRepo
from hermes.adapters.yaml_loader import ContractError, load_all_yaml
from hermes.domain.changelog import (
    Changelog,
    ChangelogError,
    parse_formatted_sql,
    parse_json,
    parse_xml,
    parse_yaml_data,
)
from hermes.domain.database import LIQUIBASE_ROOT, folder_owner
from hermes.domain.database_rules import ChangelogChange, DatabaseReview, sql_file_refs

__all__ = ["database_review", "parse_changelog"]

_EXTENSIONS = (".xml", ".yaml", ".yml", ".json", ".sql")


def parse_changelog(path: str, text: str) -> Changelog | None:
    """Changelog pela extensão; ``None`` se o arquivo não é changelog (XML ou SQL comum)."""
    if path.endswith(".xml"):
        return parse_xml(path, text)
    if path.endswith(".json"):
        return parse_json(path, text)
    if path.endswith(".sql"):
        return parse_formatted_sql(path, text)
    try:
        documents = load_all_yaml(text, path)
    except ContractError as exc:
        raise ChangelogError(str(exc)) from exc
    return parse_yaml_data(path, documents[0] if documents else None)


def _parsed(path: str, text: str | None) -> tuple[Changelog | None, str | None]:
    """(changelog, erro) de um texto (``None``: o arquivo não existe na revisão)."""
    if text is None:
        return None, None
    try:
        return parse_changelog(path, text), None
    except ChangelogError as exc:
        return None, str(exc)


def _catalog(
    repo: GitRepo, head: str, owners: Iterable[str], known: dict[str, Changelog]
) -> tuple[Changelog, ...]:
    """Changelogs do head nas pastas dos targets tocados (os já lidos são reaproveitados)."""
    folders = tuple(f"{LIQUIBASE_ROOT}{owner}/" for owner in owners)
    found: list[Changelog] = []
    for path in repo.list_files(head):
        if not path.startswith(folders) or not path.endswith(_EXTENSIONS):
            continue
        log = known.get(path) or _parsed(path, repo.read_file(head, path))[0]
        if log is not None:
            found.append(log)
    return tuple(found)


def database_review(repo: GitRepo, base: str, head: str) -> DatabaseReview:
    """Os changelogs do PR no ancestral comum e no head, e os SQL que eles usam."""
    changed = [
        p
        for p in repo.changed_files(base, head)
        if p.startswith(LIQUIBASE_ROOT) and p.endswith(_EXTENSIONS)
    ]
    if not changed:
        return DatabaseReview()
    fork = repo.merge_base(base, head)
    changes: list[ChangelogChange] = []
    plain_sql: list[str] = []
    for path in changed:
        old, new = repo.read_file(fork, path), repo.read_file(head, path)
        after, error = _parsed(path, new)
        before = _parsed(path, old)[0]
        plain = after is None and error is None and path.endswith(".sql")
        if plain and old is not None and new is not None:
            plain_sql.append(path)  # SQL comum: só conta se um changeSet o usa por sqlFile
        if before or after or error:
            changes.append(ChangelogChange(path, before, after, error))
    known = {c.path: c.after for c in changes if c.after is not None}
    owners = {o for o in map(folder_owner, changed) if o}
    catalog = _catalog(repo, head, owners, known) if plain_sql else tuple(known.values())
    texts = {p: repo.read_file(head, p) for p in sql_file_refs(known.values())}
    return DatabaseReview(
        tuple(changes),
        catalog,
        {p: t for p, t in texts.items() if t is not None},
        tuple(plain_sql),
    )
