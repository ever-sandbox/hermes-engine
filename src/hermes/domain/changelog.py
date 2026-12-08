"""Leitura dos changelogs do Liquibase (ADR 0037): XML, YAML/JSON e SQL formatado.

Puro: recebe o texto (XML, SQL, JSON) ou a estrutura já carregada (YAML, pelo adapter) e devolve
os changeSets e as referências a outros arquivos (``include``, ``includeAll``, ``sqlFile``).

O ``content`` de um changeSet é o que o checksum do Liquibase enxerga: as mudanças, sem
``comment``, ``preConditions``, ``rollback``, ``validCheckSum`` e ``modifySql``, com os espaços
normalizados. Mudar só o rollback ou o comentário não muda o checksum.
"""

import json
import re
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from xml.etree import ElementTree as ET

__all__ = [
    "ChangeSet",
    "Changelog",
    "ChangelogError",
    "Reference",
    "parse_formatted_sql",
    "parse_json",
    "parse_xml",
    "parse_yaml_data",
    "resolve_path",
]

_META = frozenset({"comment", "preConditions", "rollback", "validCheckSum", "modifySql"})
"""Filhos de um changeSet que não são mudanças (e não entram no checksum)."""
_SPACES = re.compile(r"\s+")
_SQL_HEADER = re.compile(r"^--\s*liquibase\s+formatted\s+sql\b", re.IGNORECASE)
_SQL_CHANGESET = re.compile(r"^--\s*changeset\s+(?P<author>[^:\s]+):(?P<id>\S+)(?P<attrs>.*)$")
_SQL_ATTR = re.compile(r"(\w+):(\S+)")
_SQL_DIRECTIVE = re.compile(r"^--\s*(rollback|comment|precondition|validCheckSum)", re.IGNORECASE)


class ChangelogError(ValueError):
    """Arquivo que se diz changelog e não dá para ler; a mensagem diz o porquê."""


@dataclass(frozen=True)
class Reference:
    """Outro arquivo que o changelog usa, com o caminho resolvido a partir da raiz do repo."""

    kind: str
    path: str


@dataclass(frozen=True)
class ChangeSet:
    """Um changeSet: identidade (``id``, ``author``, arquivo) e o que ele muda."""

    id: str
    author: str
    path: str
    changes: tuple[str, ...]
    """Tipos de mudança (``createTable``, ``sql``...), na ordem do arquivo."""
    content: str
    rollback: bool
    labels: frozenset[str] = frozenset()
    sql: str = ""
    """SQL escrito no próprio changeSet (``sql`` ou corpo do SQL formatado)."""
    sql_files: tuple[str, ...] = ()
    """Arquivos de ``sqlFile``, resolvidos a partir da raiz do repo."""
    run_on_change: bool = False
    pinned: bool = False
    """Tem ``validCheckSum``: quem escreveu aceitou outro checksum de propósito."""

    @property
    def key(self) -> tuple[str, str]:
        """Identidade dentro do arquivo."""
        return self.id, self.author


@dataclass(frozen=True)
class Changelog:
    """Um arquivo de changelog."""

    path: str
    changesets: tuple[ChangeSet, ...] = ()
    references: tuple[Reference, ...] = ()


def resolve_path(changelog: str, ref: str, relative: bool) -> str:
    """Caminho do Liquibase a partir da raiz do repo (a raiz de busca é a do repositório).

    ``..`` que sobe além da raiz fica no começo do resultado (``../x``): está fora do repo.
    """
    ref = ref.strip().removeprefix("classpath:")
    if relative:
        ref = f"{changelog.rpartition('/')[0]}/{ref}"
    parts: list[str] = []
    for part in ref.split("/"):
        if part in {"", "."}:
            continue
        if part == ".." and parts and parts[-1] != "..":
            parts.pop()
        else:
            parts.append(part)
    return "/".join(parts)


def _truthy(value: object) -> bool:
    return str(value).strip().lower() == "true"


def _labels(value: object) -> frozenset[str]:
    if isinstance(value, list):
        value = ",".join(str(v) for v in value)
    return frozenset(s.strip() for s in str(value or "").split(",") if s.strip())


def _squash(text: str | None) -> str:
    return _SPACES.sub(" ", text or "").strip()


# ---------------------------------------------------------------- XML


def _local(tag: str) -> str:
    return tag.rpartition("}")[2]


def _canon_xml(el: ET.Element) -> object:
    attrs = sorted((_local(k), _squash(v)) for k, v in el.attrib.items())
    return [_local(el.tag), attrs, _squash(el.text), [_canon_xml(c) for c in el]]


def _xml_ref(changelog: str, el: ET.Element, attr: str) -> Reference:
    relative = _truthy(el.get("relativeToChangelogFile", "false"))
    return Reference(_local(el.tag), resolve_path(changelog, el.get(attr, ""), relative))


def _xml_changeset(path: str, el: ET.Element) -> ChangeSet:
    children = list(el)
    names = [_local(c.tag) for c in children]
    changes = [c for c in children if _local(c.tag) not in _META]
    sql = " ".join(_squash("".join(c.itertext())) for c in changes if _local(c.tag) == "sql")
    files = tuple(_xml_ref(path, c, "path").path for c in changes if _local(c.tag) == "sqlFile")
    return ChangeSet(
        id=el.get("id", ""),
        author=el.get("author", ""),
        path=path,
        changes=tuple(_local(c.tag) for c in changes),
        content=json.dumps([_canon_xml(c) for c in changes]),
        rollback="rollback" in names,
        labels=_labels(el.get("labels")),
        sql=sql,
        sql_files=files,
        run_on_change=_truthy(el.get("runOnChange", "false")),
        pinned="validCheckSum" in names,
    )


def parse_xml(path: str, text: str) -> Changelog | None:
    """Changelog XML; ``None`` se o XML não é um ``databaseChangeLog``."""
    if "<!DOCTYPE" in text or "<!ENTITY" in text:
        msg = "DOCTYPE/ENTITY não são aceitos no changelog"
        raise ChangelogError(msg)
    try:
        # Sem DOCTYPE não há entidade a expandir: o XML não busca nada fora do texto.
        root = ET.fromstring(text)  # noqa: S314
    except ET.ParseError as exc:
        msg = f"XML inválido: {exc}"
        raise ChangelogError(msg) from exc
    if _local(root.tag) != "databaseChangeLog":
        return None
    changesets, refs = [], []
    for el in root:
        name = _local(el.tag)
        if name == "changeSet":
            changesets.append(_xml_changeset(path, el))
        elif name in {"include", "includeAll"}:
            refs.append(_xml_ref(path, el, "file" if name == "include" else "path"))
    sql_refs = [Reference("sqlFile", f) for cs in changesets for f in cs.sql_files]
    return Changelog(path, tuple(changesets), tuple(refs + sql_refs))


# ---------------------------------------------------------------- YAML / JSON


def _canon_data(value: object) -> object:
    if isinstance(value, Mapping):
        return {str(k): _canon_data(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_canon_data(v) for v in value]
    return _squash(value) if isinstance(value, str) else value


def _items(value: object) -> Iterator[tuple[str, object]]:
    """Lista de ``{tipo: corpo}`` (forma de ``changes`` e de ``databaseChangeLog``)."""
    for item in value if isinstance(value, list) else ():
        if isinstance(item, Mapping):
            yield from ((str(k), v) for k, v in item.items())


def _field(body: object, name: str) -> object:
    return body.get(name) if isinstance(body, Mapping) else None


def _data_ref(changelog: str, kind: str, body: object, attr: str) -> Reference:
    relative = _truthy(_field(body, "relativeToChangelogFile"))
    return Reference(kind, resolve_path(changelog, str(_field(body, attr) or ""), relative))


def _data_sql(kind: str, body: object) -> str:
    if kind != "sql":
        return ""
    return _squash(str(body if isinstance(body, str) else _field(body, "sql") or ""))


def _data_changeset(path: str, body: object) -> ChangeSet:
    changes = [(k, v) for k, v in _items(_field(body, "changes"))]
    files = tuple(_data_ref(path, k, v, "path").path for k, v in changes if k == "sqlFile")
    return ChangeSet(
        id=str(_field(body, "id") or ""),
        author=str(_field(body, "author") or ""),
        path=path,
        changes=tuple(k for k, _ in changes),
        content=json.dumps(_canon_data(_field(body, "changes") or []), sort_keys=True),
        rollback=isinstance(body, Mapping) and "rollback" in body,
        labels=_labels(_field(body, "labels")),
        sql=" ".join(s for s in (_data_sql(k, v) for k, v in changes) if s),
        sql_files=files,
        run_on_change=_truthy(_field(body, "runOnChange")),
        pinned=_field(body, "validCheckSum") is not None,
    )


def parse_yaml_data(path: str, data: object) -> Changelog | None:
    """Changelog YAML/JSON já carregado; ``None`` se não tem ``databaseChangeLog``."""
    entries = _field(data, "databaseChangeLog")
    if not isinstance(entries, list):
        return None
    changesets, refs = [], []
    for kind, body in _items(entries):
        if kind == "changeSet":
            changesets.append(_data_changeset(path, body))
        elif kind in {"include", "includeAll"}:
            refs.append(_data_ref(path, kind, body, "file" if kind == "include" else "path"))
    sql_refs = [Reference("sqlFile", f) for cs in changesets for f in cs.sql_files]
    return Changelog(path, tuple(changesets), tuple(refs + sql_refs))


def parse_json(path: str, text: str) -> Changelog | None:
    """Changelog JSON (mesma forma do YAML)."""
    try:
        data = json.loads(text)
    except ValueError as exc:
        msg = f"JSON inválido: {exc}"
        raise ChangelogError(msg) from exc
    return parse_yaml_data(path, data)


# ---------------------------------------------------------------- SQL formatado


def _sql_changeset(path: str, header: re.Match[str], body: Sequence[str]) -> ChangeSet:
    attrs = dict(_SQL_ATTR.findall(header["attrs"]))
    directives = [line for line in body if _SQL_DIRECTIVE.match(line.strip())]
    sql = _squash("\n".join(line for line in body if line not in directives))
    return ChangeSet(
        id=header["id"],
        author=header["author"],
        path=path,
        changes=("sql",) if sql else (),
        content=sql,
        rollback=any(d.strip()[2:].strip().lower().startswith("rollback") for d in directives),
        labels=_labels(attrs.get("labels") or attrs.get("label")),
        sql=sql,
        run_on_change=_truthy(attrs.get("runOnChange")),
        pinned=any("validchecksum" in d.lower() for d in directives),
    )


def parse_formatted_sql(path: str, text: str) -> Changelog | None:
    """SQL formatado (``--liquibase formatted sql``); ``None`` se é SQL comum."""
    lines = text.splitlines()
    first = next((line for line in lines if line.strip()), "")
    if not _SQL_HEADER.match(first.strip()):
        return None
    changesets: list[ChangeSet] = []
    header: re.Match[str] | None = None
    body: list[str] = []
    for line in lines:
        found = _SQL_CHANGESET.match(line.strip())
        if found is None:
            body.append(line)
            continue
        if header is not None:
            changesets.append(_sql_changeset(path, header, body))
        header, body = found, []
    if header is not None:
        changesets.append(_sql_changeset(path, header, body))
    return Changelog(path, tuple(changesets))
