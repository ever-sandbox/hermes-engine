"""Regras de banco no PR (ADR 0037): DB001 a DB005, sem banco nem cluster.

Puro: recebe os changelogs do PR (no ancestral comum e no head) e devolve os achados.

- **DB001** changeSet alterado: um changeSet que já existia mudou o que o checksum enxerga.
- **DB002** sem rollback: changeSet novo com mudança que o Liquibase não desfaz sozinho.
- **DB003** destrutivo: apaga ou troca tipo fora do label ``pos`` (roda antes da aplicação nova).
- **DB004** fora da pasta: o changelog de um target usa arquivo de fora da pasta dele.
- **DB005** ilegível: arquivo de changelog que o Hermes (e o Liquibase) não consegue ler.
- **DB006** sem imagem base: target com migrações e sem ``banco.imagem_base``; a imagem de
  migração não é construída nem promovida (aviso, em qualquer evento).

Entram em ``warn`` e viram ``block`` por decisão da org (``banco.regras``), como as TBD.
DB001 a DB004 têm waiver repo-wide no ``.hermes/waivers.yml`` (``DATABASE_WAIVERS``).
"""

import re
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass, field, replace

from hermes.domain.changelog import Changelog, ChangeSet
from hermes.domain.database import LIQUIBASE_ROOT, folder_owner
from hermes.domain.findings import Finding, FindingClass, Severity
from hermes.domain.trunk import TrunkMode

__all__ = [
    "AUTO_ROLLBACK",
    "DATABASE_WAIVERS",
    "DESTRUCTIVE",
    "POST_LABEL",
    "ChangelogChange",
    "DatabaseReview",
    "database_findings",
    "missing_base_image",
    "sql_file_refs",
]

AUTO_ROLLBACK = frozenset(
    {
        "addColumn",
        "addDefaultValue",
        "addForeignKeyConstraint",
        "addLookupTable",
        "addNotNullConstraint",
        "addPrimaryKey",
        "addUniqueConstraint",
        "createIndex",
        "createSequence",
        "createTable",
        "createView",
        "dropNotNullConstraint",
        "empty",
        "output",
        "renameColumn",
        "renameSequence",
        "renameTable",
        "renameView",
        "tagDatabase",
    }
)
"""Mudanças que o Liquibase (edição aberta) desfaz sozinho. Qualquer outra (``sql``,
``sqlFile``, ``dropTable``, ``dropColumn``, ``delete``, ``update``, ``loadData``...) exige
``rollback`` escrito."""

DESTRUCTIVE = frozenset({"dropTable", "dropColumn", "modifyDataType"})
_DESTRUCTIVE_SQL = re.compile(r"\b(?:DROP|TRUNCATE)\b", re.IGNORECASE)
POST_LABEL = "pos"
"""Label dos changeSets que rodam depois da aplicação nova no ar (Job ``PostSync``)."""

DATABASE_WAIVERS = {
    "changeset-alterado": "DB001",
    "sem-rollback": "DB002",
    "destrutivo": "DB003",
    "fora-da-pasta": "DB004",
}
"""Nome do waiver (``regra`` no ``.hermes/waivers.yml``) -> regra que ele dispensa."""


@dataclass(frozen=True)
class ChangelogChange:
    """Um changelog que o PR mexeu: como era no ancestral comum e como fica."""

    path: str
    before: Changelog | None
    after: Changelog | None
    """``None``: apagado, ou não é changelog (XML/SQL comum)."""
    error: str | None = None
    """O head não dá para ler (DB005)."""


@dataclass(frozen=True)
class DatabaseReview:
    """Os fatos do PR que as regras olham."""

    changes: tuple[ChangelogChange, ...] = ()
    catalog: tuple[Changelog, ...] = ()
    """Changelogs do head nas pastas tocadas (quem usa cada ``sqlFile``)."""
    sql_texts: Mapping[str, str] = field(default_factory=dict)
    """Texto no head dos arquivos de ``sqlFile`` (DB003 olha o SQL deles)."""
    changed_sql: tuple[str, ...] = ()
    """Arquivos SQL comuns que já existiam e o PR mudou."""


def _severity(mode: TrunkMode) -> Severity:
    return Severity.BLOCK if mode is TrunkMode.BLOCK else Severity.WARN


def _note(mode: TrunkMode) -> str:
    if mode is TrunkMode.BLOCK:
        return ""
    return " (aviso: ainda não reprova; a org decide quando passa a bloquear)"


def _finding(rule: str, mode: TrunkMode, message: str, fix: str, where: str) -> Finding:
    return Finding(
        rule, _severity(mode), FindingClass.POLICY, message + _note(mode), fix, location=where
    )


def _name(cs: ChangeSet) -> str:
    return f"changeSet {cs.id} de {cs.author}"


def _changed(mode: TrunkMode, cs: ChangeSet, why: str = "") -> Finding:
    message = (
        f"{_name(cs)} já existia e mudou de conteúdo{why}. O Liquibase guarda o checksum de "
        "cada changeSet aplicado: com outro conteúdo, a implantação para com 'checksum "
        "mismatch' em todo ambiente onde ele já rodou"
    )
    fix = (
        "Desfaça a alteração e escreva a correção num changeSet novo (id novo). Script que deve "
        'rodar de novo quando muda (view, procedure)? Use runOnChange="true". Planejado? Peça o '
        "waiver 'changeset-alterado'."
    )
    return _finding("DB001", mode, message, fix, f"{cs.path} ({cs.id})")


def _no_rollback(mode: TrunkMode, cs: ChangeSet) -> Finding | None:
    manual = sorted({c for c in cs.changes if c not in AUTO_ROLLBACK})
    if cs.rollback or not manual:
        return None
    message = (
        f"{_name(cs)} sem rollback: o Liquibase não desfaz sozinho {', '.join(manual)}, e o "
        "rollback-to-tag de um hotfix pararia nele"
    )
    fix = (
        "Escreva como desfazer: <rollback> no XML, 'rollback:' no YAML ou '--rollback' no SQL "
        "formatado. Não há o que desfazer? Declare o rollback vazio (<rollback/>). Excepcional? "
        "Peça o waiver 'sem-rollback'."
    )
    return _finding("DB002", mode, message, fix, f"{cs.path} ({cs.id})")


def _destroys(cs: ChangeSet, sql_texts: Mapping[str, str]) -> list[str]:
    found = sorted({c for c in cs.changes if c in DESTRUCTIVE})
    texts = [cs.sql, *(sql_texts.get(f, "") for f in cs.sql_files)]
    words = sorted({m.upper() for t in texts for m in _DESTRUCTIVE_SQL.findall(t)})
    return found + [f"SQL com {w}" for w in words]


def _destructive(mode: TrunkMode, cs: ChangeSet, sql_texts: Mapping[str, str]) -> Finding | None:
    what = _destroys(cs, sql_texts)
    if not what or POST_LABEL in cs.labels:
        return None
    message = (
        f"{_name(cs)} é destrutivo ({', '.join(what)}) e roda antes da aplicação nova: a versão "
        "que está no ar ainda lê o que ele apaga, e voltar a aplicação não desfaz o banco. "
        "Precisa da aprovação de alguém do time de banco (CODEOWNERS em infra/database/)"
    )
    fix = (
        "Expandir e contrair: nesta versão, só acrescente; apague na versão seguinte, num "
        f'changeSet com labels="{POST_LABEL}" (roda depois que a aplicação nova está no ar). '
        "Com a aprovação do time de banco, peça o waiver 'destrutivo'."
    )
    return _finding("DB003", mode, message, fix, f"{cs.path} ({cs.id})")


def _outside(mode: TrunkMode, log: Changelog) -> Iterator[Finding]:
    owner = folder_owner(log.path)
    if owner is None:
        return
    folder = f"{LIQUIBASE_ROOT}{owner}/"
    for ref in log.references:
        if folder_owner(ref.path) == owner:
            continue
        other = folder_owner(ref.path)
        where = f"da pasta do target {other}" if other else "de fora das pastas de target"
        message = (
            f"{log.path} usa ({ref.kind}) {ref.path}, {where}: a imagem de migração de {owner} "
            f"leva só {folder}, e num banco compartilhado cada target é dono dos seus objetos"
        )
        fix = (
            f"Traga o arquivo para {folder} (com changeSets de id novo) ou faça a mudança no "
            "target dono dela. Planejado? Peça o waiver 'fora-da-pasta'."
        )
        yield _finding("DB004", mode, message, fix, log.path)


def _unreadable(mode: TrunkMode, change: ChangelogChange) -> Finding:
    message = f"{change.path} não pôde ser lido como changelog do Liquibase: {change.error}"
    fix = (
        "Corrija o arquivo: o Liquibase também o recusaria na implantação, e as regras DB001 a "
        "DB004 não o avaliam enquanto isso."
    )
    return replace(_finding("DB005", mode, message, fix, change.path), waivable=False)


def _changesets(mode: TrunkMode, change: ChangelogChange, sql: Mapping[str, str]) -> list[Finding]:
    """DB001 a DB003 dos changeSets novos ou alterados de um changelog."""
    old = {cs.key: cs for cs in (change.before.changesets if change.before else ())}
    found: list[Finding | None] = []
    for cs in change.after.changesets if change.after else ():
        prior = old.get(cs.key)
        if prior is not None and prior.content == cs.content:
            continue
        if prior is None:
            found.append(_no_rollback(mode, cs))
        elif not (cs.run_on_change or cs.pinned):
            found.append(_changed(mode, cs))
        found.append(_destructive(mode, cs, sql))
    return [f for f in found if f is not None]


def _existing(review: DatabaseReview) -> Iterator[ChangeSet]:
    """ChangeSets do head que já existiam no ancestral comum."""
    touched = {c.path: c for c in review.changes}
    for log in review.catalog:
        change = touched.get(log.path)
        if change is None:
            yield from log.changesets  # o PR não mexeu no arquivo
            continue
        before = {cs.key for cs in (change.before.changesets if change.before else ())}
        yield from (cs for cs in log.changesets if cs.key in before)


def _sql_files(mode: TrunkMode, review: DatabaseReview) -> Iterator[Finding]:
    """DB001 de um ``sqlFile`` alterado que um changeSet já aplicado usa."""
    changed = set(review.changed_sql)
    for cs in _existing(review):
        hit = sorted(changed.intersection(cs.sql_files))
        if hit and not (cs.run_on_change or cs.pinned):
            yield _changed(mode, cs, f" (o PR muda {', '.join(hit)}, que ele roda por sqlFile)")


def database_findings(mode: TrunkMode, review: DatabaseReview) -> list[Finding]:
    """DB001 a DB005 do PR."""
    if mode is TrunkMode.OFF:
        return []
    found: list[Finding] = []
    for change in review.changes:
        if change.error is not None:
            found.append(_unreadable(mode, change))
            continue
        found += _changesets(mode, change, review.sql_texts)
        found += _outside(mode, change.after) if change.after else ()
    return [*found, *_sql_files(mode, review)]


def sql_file_refs(logs: Iterable[Changelog]) -> frozenset[str]:
    """Arquivos de ``sqlFile`` usados pelos changelogs."""
    return frozenset(r.path for log in logs for r in log.references if r.kind == "sqlFile")


def missing_base_image(targets: Iterable[str]) -> list[Finding]:
    """DB006: targets com migrações que ficam sem imagem de migração (falta a imagem base)."""
    names = sorted(targets)
    if not names:
        return []
    message = (
        f"target(s) com migrações em {LIQUIBASE_ROOT} sem imagem de migração: "
        f"{', '.join(names)}. Falta banco.imagem_base: sem ela, o build não constrói "
        "<registry>/<target>-banco e a promoção leva só a aplicação (o Job do banco fica com a "
        "imagem antiga, ou sem imagem)."
    )
    fix = (
        "Defina banco.imagem_base no hermes-org.yml (vale para todos os repositórios) ou no "
        "hermes.yml, com a hermes-liquibase publicada pelo Hermes ou um espelho que o cluster "
        "alcança, por exemplo `imagem_base: ghcr.io/acme/hermes-liquibase:0.42.0`. Target que "
        "não deve rodar migração: banco.alvos.<target>.modo: desligado."
    )
    return [Finding("DB006", Severity.WARN, FindingClass.POLICY, message, fix, "hermes.yml")]
