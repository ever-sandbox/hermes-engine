"""Leitura dos changelogs do Liquibase (ADR 0037): XML, YAML/JSON e SQL formatado."""

import pytest

from hermes.domain.changelog import (
    ChangelogError,
    Reference,
    parse_formatted_sql,
    parse_json,
    parse_xml,
    resolve_path,
)
from hermes.services.database_review import parse_changelog

ROOT = "infra/database/liquibase/loja-api"

XML = """<?xml version="1.0" encoding="UTF-8"?>
<databaseChangeLog xmlns="http://www.liquibase.org/xml/ns/dbchangelog">
  <include file="001-clientes.xml" relativeToChangelogFile="true"/>
  <include file="infra/database/liquibase/loja-api/002.xml"/>
  <includeAll path="../pedidos-api/scripts/" relativeToChangelogFile="true"/>
  <changeSet id="1" author="ana" labels="pos, carga" runOnChange="true">
    <comment>cria clientes</comment>
    <createTable tableName="clientes">
      <column name="id" type="bigint"/>
    </createTable>
    <sql>
      TRUNCATE   clientes_tmp
    </sql>
    <sqlFile path="sql/proc.sql" relativeToChangelogFile="true"/>
    <rollback><dropTable tableName="clientes"/></rollback>
  </changeSet>
  <changeSet id="2" author="bia">
    <validCheckSum>ANY</validCheckSum>
    <dropColumn tableName="clientes" columnName="cpf"/>
  </changeSet>
</databaseChangeLog>
"""


def test_xml_changesets_and_references() -> None:
    log = parse_xml(f"{ROOT}/changelog-master.xml", XML)
    assert log is not None
    first, second = log.changesets
    assert first.key == ("1", "ana")
    assert first.changes == ("createTable", "sql", "sqlFile")
    assert first.rollback
    assert first.labels == {"pos", "carga"}
    assert first.run_on_change
    assert first.sql == "TRUNCATE clientes_tmp"
    assert first.sql_files == (f"{ROOT}/sql/proc.sql",)
    assert second.pinned and not second.rollback
    assert log.references == (
        Reference("include", f"{ROOT}/001-clientes.xml"),
        Reference("include", f"{ROOT}/002.xml"),
        Reference("includeAll", "infra/database/liquibase/pedidos-api/scripts"),
        Reference("sqlFile", f"{ROOT}/sql/proc.sql"),
    )


def test_checksum_content_ignores_rollback_comment_and_spacing() -> None:
    path = f"{ROOT}/a.xml"
    base = parse_xml(path, XML)
    edited = XML.replace("cria clientes", "outro comentário").replace(
        '<rollback><dropTable tableName="clientes"/></rollback>', "<rollback/>"
    )
    respaced = edited.replace("TRUNCATE   clientes_tmp", "TRUNCATE clientes_tmp")
    changed = XML.replace('type="bigint"', 'type="int"')
    contents = [parse_xml(path, t) for t in (edited, respaced, changed)]
    assert base is not None and all(c is not None for c in contents)
    same, spaced, other = (c.changesets[0].content for c in contents if c is not None)
    assert same == spaced == base.changesets[0].content
    assert other != base.changesets[0].content


def test_xml_that_is_not_a_changelog_is_ignored() -> None:
    assert parse_xml(f"{ROOT}/pom.xml", "<project/>") is None


@pytest.mark.parametrize(
    "text",
    ["<databaseChangeLog>", '<!DOCTYPE x [<!ENTITY a "b">]><databaseChangeLog/>'],
)
def test_unreadable_xml_is_an_error(text: str) -> None:
    with pytest.raises(ChangelogError):
        parse_xml(f"{ROOT}/a.xml", text)


YAML = """
databaseChangeLog:
  - include:
      file: ../outro/x.yaml
      relativeToChangelogFile: true
  - changeSet:
      id: 10
      author: ana
      labels: pos
      changes:
        - addColumn:
            tableName: clientes
            columns:
              - column: {name: email, type: varchar(200)}
        - sql:
            sql: DROP VIEW v_clientes
  - changeSet:
      id: 11
      author: ana
      changes:
        - sql: "update clientes set ativo = true"
      rollback:
        - sql: "update clientes set ativo = null"
"""


def test_yaml_changelog() -> None:
    log = parse_changelog(f"{ROOT}/db.yaml", YAML)
    assert log is not None
    first, second = log.changesets
    assert first.key == ("10", "ana")
    assert first.changes == ("addColumn", "sql")
    assert first.labels == {"pos"}
    assert first.sql == "DROP VIEW v_clientes"
    assert not first.rollback and second.rollback
    assert second.sql == "update clientes set ativo = true"
    assert log.references == (Reference("include", "infra/database/liquibase/outro/x.yaml"),)


def test_yaml_and_json_errors() -> None:
    with pytest.raises(ChangelogError):
        parse_changelog(f"{ROOT}/db.yaml", "a: [")
    with pytest.raises(ChangelogError):
        parse_json(f"{ROOT}/db.json", "{")
    assert parse_changelog(f"{ROOT}/values.yaml", "a: 1\n") is None
    log = parse_json(f"{ROOT}/db.json", '{"databaseChangeLog": [{"changeSet": {"id": "1"}}]}')
    assert log is not None and log.changesets[0].changes == ()


SQL = """--liquibase formatted sql

--changeset ana:1 labels:pos runOnChange:true
--comment: limpa
TRUNCATE TABLE tmp;
--rollback SELECT 1;

--changeset bia:2
CREATE INDEX ix ON clientes (nome);
"""


def test_formatted_sql() -> None:
    log = parse_formatted_sql(f"{ROOT}/x.sql", SQL)
    assert log is not None
    first, second = log.changesets
    assert first.key == ("1", "ana")
    assert first.labels == {"pos"} and first.run_on_change and first.rollback
    assert first.sql == "TRUNCATE TABLE tmp;"
    assert second.key == ("2", "bia") and not second.rollback
    assert second.changes == ("sql",)


def test_plain_sql_is_not_a_changelog() -> None:
    assert parse_formatted_sql(f"{ROOT}/proc.sql", "CREATE PROCEDURE p() ...") is None


@pytest.mark.parametrize(
    ("ref", "relative", "expected"),
    [
        ("x.xml", True, f"{ROOT}/x.xml"),
        ("./a/../b.xml", True, f"{ROOT}/b.xml"),
        ("../../../../../../x.xml", True, "../../x.xml"),
        ("classpath:infra/database/liquibase/loja-api/y.xml", False, f"{ROOT}/y.xml"),
    ],
)
def test_resolve_path(ref: str, relative: bool, expected: str) -> None:
    assert resolve_path(f"{ROOT}/changelog-master.xml", ref, relative) == expected
