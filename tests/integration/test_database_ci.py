"""``hermes ci`` num PR com changelogs do Liquibase (ADR 0037): git real, regras DB."""

import json
from datetime import date, timedelta
from pathlib import Path

import pytest

from hermes.adapters.git import GitRepo
from hermes.contracts.report import HermesReport
from hermes.domain.findings import ExitCode, Severity
from hermes.entrypoints import event_context, live_pr, platform_commands, tokens
from hermes.entrypoints.cli import main
from tests.integration.test_cli import commit, git, write
from tests.integration.test_live_pr import HERMES_YML, SLUG
from tests.integration.test_trunk_ci import Api, _branch, _ci, _on_main

LOJA = "infra/database/liquibase/loja-api"
MASTER = f"{LOJA}/changelog-master.xml"


def _changelog(*changesets: str, includes: str = "") -> str:
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<databaseChangeLog xmlns="http://www.liquibase.org/xml/ns/dbchangelog">\n'
        f"{includes}{''.join(changesets)}</databaseChangeLog>\n"
    )


CLIENTES = (
    '<changeSet id="1" author="ana"><createTable tableName="clientes">'
    '<column name="id" type="bigint"/></createTable></changeSet>\n'
)


@pytest.fixture
def api(monkeypatch: pytest.MonkeyPatch) -> Api:
    found = Api()
    for module in (event_context, live_pr, platform_commands, tokens):
        monkeypatch.setattr(module, "client_from_env", lambda *_: found)
    return found


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    git(root, "init", "-q", "-b", "main")
    for key, value in (("user.email", "d@example.com"), ("user.name", "d")):
        git(root, "config", key, value)
    write(root, "hermes.yml", HERMES_YML)
    write(root, MASTER, _changelog(CLIENTES))
    commit(root, "chore: base")
    for key, text in {
        "GITHUB_REPOSITORY": SLUG,
        "GITHUB_TOKEN": "t",
        "GITHUB_ACTIONS": "true",
        "HERMES_SEM_ORG": "true",
    }.items():
        monkeypatch.setenv(key, text)
    return root


def _db(report: HermesReport) -> dict[str, Severity]:
    return {f.rule_id: f.severity for f in report.findings if f.rule_id.startswith("DB")}


def _run(
    api: Api, root: Path, monkeypatch: pytest.MonkeyPatch, files: dict[str, str]
) -> HermesReport:
    _branch(root, "feat/banco", files)
    return _ci(api, root, monkeypatch, "feat: banco", "feat/banco")


def test_changed_changeset_warns_without_failing(
    api: Api, repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    edited = CLIENTES.replace("bigint", "int")
    report = _run(api, repo, monkeypatch, {MASTER: _changelog(edited)})
    assert _db(report) == {"DB001": Severity.WARN}
    assert report.exit_code is ExitCode.PASS
    db001 = next(f for f in report.findings if f.rule_id == "DB001")
    assert db001.location == f"{MASTER} (1)"


def test_block_mode_from_the_base_fails_destructive_change(
    api: Api, repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _on_main(repo, "hermes.yml", HERMES_YML + "banco: {regras: block}\n", "chore: banco block")
    drop = (
        '<changeSet id="2" author="ana">'
        '<dropColumn tableName="clientes" columnName="cpf"/></changeSet>\n'
    )
    report = _run(api, repo, monkeypatch, {MASTER: _changelog(CLIENTES, drop)})
    assert _db(report) == {"DB002": Severity.BLOCK, "DB003": Severity.BLOCK}
    assert report.exit_code is ExitCode.BLOCKED_BY_POLICY


def test_post_label_with_rollback_passes(
    api: Api, repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sql = (
        "--liquibase formatted sql\n\n--changeset ana:3 labels:pos\nDROP TABLE antiga;\n"
        "--rollback CREATE TABLE antiga (id int);\n"
    )
    report = _run(api, repo, monkeypatch, {f"{LOJA}/003-contrai.sql": sql})
    assert _db(report) == {}


def test_the_pr_cannot_loosen_its_own_rules(
    api: Api, repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _on_main(repo, "hermes.yml", HERMES_YML + "banco: {regras: block}\n", "chore: banco block")
    edited = CLIENTES.replace("bigint", "int")
    files = {MASTER: _changelog(edited), "hermes.yml": HERMES_YML + "banco: {regras: warn}\n"}
    report = _run(api, repo, monkeypatch, files)
    assert _db(report) == {"DB001": Severity.BLOCK}
    gov = next(f for f in report.findings if f.rule_id == "GOV010")
    assert "banco.regras de block para warn" in gov.message


def test_waiver_on_the_base_turns_destructive_into_info(
    api: Api, repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    today = date.today()
    waivers = (
        "version: 1\nwaivers:\n  - regra: destrutivo\n    dono: ana\n"
        "    justificativa: tabela morta aprovada pelo time de banco\n"
        f"    criado: {today}\n    expira: {today + timedelta(days=30)}\n"
    )
    _on_main(repo, ".hermes/waivers.yml", waivers, "chore: waiver")
    yaml = (
        "databaseChangeLog:\n  - changeSet:\n      id: 4\n      author: ana\n"
        "      changes:\n        - dropTable: {tableName: antiga}\n"
        "      rollback:\n        - sql: {sql: create table antiga (id int)}\n"
    )
    report = _run(api, repo, monkeypatch, {f"{LOJA}/004.yaml": yaml})
    assert _db(report) == {"DB003": Severity.INFO}


def test_include_from_another_target_and_unreadable_file(
    api: Api, repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    include = '<include file="../pedidos-api/001.xml" relativeToChangelogFile="true"/>\n'
    files = {
        MASTER: _changelog(CLIENTES, includes=include),
        f"{LOJA}/005.xml": "<databaseChangeLog>",
    }
    report = _run(api, repo, monkeypatch, files)
    assert _db(report) == {"DB004": Severity.WARN, "DB005": Severity.WARN}
    db004 = next(f for f in report.findings if f.rule_id == "DB004")
    assert "infra/database/liquibase/pedidos-api/001.xml" in db004.message


def test_changed_sql_file_of_an_applied_changeset(
    api: Api, repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = (
        '<changeSet id="6" author="ana"><sqlFile path="sql/proc.sql" '
        'relativeToChangelogFile="true"/><rollback/></changeSet>\n'
    )
    _on_main(repo, MASTER, _changelog(CLIENTES, run), "feat: proc")
    _on_main(repo, f"{LOJA}/sql/proc.sql", "create procedure p() begin end;\n", "feat: sql")
    report = _run(api, repo, monkeypatch, {f"{LOJA}/sql/proc.sql": "create procedure p() x;\n"})
    assert _db(report) == {"DB001": Severity.WARN}


def test_rules_off_skip_everything(api: Api, repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _on_main(repo, "hermes.yml", HERMES_YML + "banco: {regras: desligado}\n", "chore: off")
    report = _run(api, repo, monkeypatch, {MASTER: _changelog(CLIENTES.replace("ana", "bia"))})
    assert _db(report) == {}


def _deployable(repo: Path) -> None:
    _on_main(repo, "apps/backend/loja-api/Dockerfile", "FROM scratch\n", "feat: loja-api")
    _on_main(repo, "apps/backend/loja-api/Api.csproj", "<Project/>\n", "feat: loja-api")


def test_target_with_migrations_and_no_base_image_warns_db006(
    api: Api, repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Target implantável com migrações e sem banco.imagem_base: aviso, não reprova."""
    _deployable(repo)
    report = _run(api, repo, monkeypatch, {"apps/backend/loja-api/x.txt": "x\n"})
    db006 = next(f for f in report.findings if f.rule_id == "DB006")
    assert db006.severity is Severity.WARN  # aviso: nunca reprova sozinho
    assert "loja-api" in db006.message


def test_base_image_from_the_repo_silences_db006(
    api: Api, repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    banco = "banco: {imagem_base: 'ghcr.io/acme/hermes-liquibase:0.42.0'}\n"
    _on_main(repo, "hermes.yml", HERMES_YML + banco, "chore: imagem base")
    _deployable(repo)
    report = _run(api, repo, monkeypatch, {"apps/backend/loja-api/x.txt": "x\n"})
    assert "DB006" not in {f.rule_id for f in report.findings}


def test_push_that_turns_on_the_base_image_uses_its_own_hermes_yml(
    api: Api, repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No push, vale o hermes.yml do commit empurrado (já revisado), não o do anterior: o
    merge que liga banco.imagem_base já tem imagem de migração (sem DB006)."""
    _deployable(repo)
    before = GitRepo(repo).resolve("main")
    banco = "banco: {imagem_base: 'ghcr.io/acme/hermes-liquibase:0.42.0'}\n"
    head = _on_main(repo, "hermes.yml", HERMES_YML + banco, "chore: imagem base")
    event = repo.parent / "event.json"
    payload = {"ref": "refs/heads/main", "before": before, "repository": {"default_branch": "main"}}
    event.write_text(json.dumps(payload))
    monkeypatch.setenv("GITHUB_EVENT_NAME", "push")
    monkeypatch.setenv("GITHUB_EVENT_PATH", str(event))
    monkeypatch.setenv("GITHUB_SHA", head)
    path = repo.parent / "r.json"
    main(["ci", "--repo", str(repo), "--report", str(path)])
    report = HermesReport.model_validate_json(path.read_text())
    assert "DB006" not in {f.rule_id for f in report.findings}
