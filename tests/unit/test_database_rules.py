"""Regras de banco no PR e política do bloco ``banco`` (ADR 0037)."""

from datetime import date

import pytest

from hermes.contracts.org_config import HermesOrgConfig
from hermes.contracts.repo_config import HermesRepoConfig
from hermes.domain.changelog import Changelog, ChangeSet, Reference
from hermes.domain.database import (
    DatabasePolicy,
    DatabasePrefs,
    DbMode,
    TargetDbPrefs,
    database_loosened,
    database_targets,
    folder_owner,
    resolve_database,
    target_database,
)
from hermes.domain.database_rules import (
    DATABASE_WAIVERS,
    ChangelogChange,
    DatabaseReview,
    database_findings,
)
from hermes.domain.findings import Severity
from hermes.domain.governance import WaiverEntry
from hermes.domain.loosening import CycleView, loosened
from hermes.domain.trunk import TrunkMode
from hermes.domain.waiving import waive_named

LOJA = "infra/database/liquibase/loja-api"
PATH = f"{LOJA}/changelog-master.xml"


def _cs(cid: str = "1", **over: object) -> ChangeSet:
    base: dict[str, object] = {
        "id": cid,
        "author": "ana",
        "path": PATH,
        "changes": ("createTable",),
        "content": "c",
        "rollback": False,
    }
    return ChangeSet(**{**base, **over})  # type: ignore[arg-type]


def _review(
    before: tuple[ChangeSet, ...] | None, after: tuple[ChangeSet, ...], **over: object
) -> DatabaseReview:
    old = Changelog(PATH, before) if before is not None else None
    change = ChangelogChange(PATH, old, Changelog(PATH, after))
    return DatabaseReview(**{"changes": (change,), **over})  # type: ignore[arg-type]


def _rules(review: DatabaseReview, mode: TrunkMode = TrunkMode.WARN) -> dict[str, Severity]:
    return {f.rule_id: f.severity for f in database_findings(mode, review)}


def test_new_auto_rollback_changeset_is_clean() -> None:
    assert _rules(_review(None, (_cs(),))) == {}


def test_changed_changeset_is_db001_unless_run_on_change_or_pinned() -> None:
    assert _rules(_review((_cs(),), (_cs(content="outro"),))) == {"DB001": Severity.WARN}
    assert _rules(_review((_cs(),), (_cs(content="x", run_on_change=True),))) == {}
    assert _rules(_review((_cs(),), (_cs(content="x", pinned=True),))) == {}
    assert _rules(_review((_cs(),), (_cs(rollback=True),))) == {}  # só o rollback mudou


def test_block_mode_and_off() -> None:
    review = _review((_cs(),), (_cs(content="outro"),))
    assert _rules(review, TrunkMode.BLOCK) == {"DB001": Severity.BLOCK}
    assert _rules(review, TrunkMode.OFF) == {}
    warn = database_findings(TrunkMode.WARN, review)[0]
    assert "aviso: ainda não reprova" in warn.message
    assert "checksum" in warn.message and "changeset-alterado" in warn.fix
    assert warn.location == f"{PATH} (1)"


@pytest.mark.parametrize("kind", ["sql", "sqlFile", "dropTable", "update", "loadData", "delete"])
def test_manual_rollback_changes_need_rollback(kind: str) -> None:
    found = database_findings(TrunkMode.WARN, _review(None, (_cs(changes=(kind,)),)))
    assert [f.rule_id for f in found if f.rule_id == "DB002"] == ["DB002"]
    db002 = next(f for f in found if f.rule_id == "DB002")
    assert kind in db002.message and "<rollback/>" in db002.fix


def test_rollback_written_satisfies_db002() -> None:
    assert "DB002" not in _rules(_review(None, (_cs(changes=("sql",), rollback=True),)))


@pytest.mark.parametrize(
    ("over", "what"),
    [
        ({"changes": ("dropColumn",)}, "dropColumn"),
        ({"changes": ("modifyDataType",)}, "modifyDataType"),
        ({"changes": ("sql",), "sql": "alter table t drop column x"}, "SQL com DROP"),
        ({"changes": ("sql",), "sql": "truncate t"}, "SQL com TRUNCATE"),
    ],
)
def test_destructive_outside_pos_is_db003(over: dict[str, object], what: str) -> None:
    cs = _cs(rollback=True, **over)
    found = database_findings(TrunkMode.WARN, _review(None, (cs,)))
    assert [f.rule_id for f in found] == ["DB003"]
    assert what in found[0].message
    assert "time de banco" in found[0].message and 'labels="pos"' in found[0].fix
    assert _rules(_review(None, (_cs(rollback=True, labels=frozenset({"pos"}), **over),))) == {}


def test_destructive_sql_file_is_read_from_head() -> None:
    sql = f"{LOJA}/sql/limpa.sql"
    cs = _cs(changes=("sqlFile",), rollback=True, sql_files=(sql,))
    review = _review(None, (cs,), sql_texts={sql: "DROP TABLE antiga;"})
    assert _rules(review) == {"DB003": Severity.WARN}


def test_reference_outside_target_folder_is_db004() -> None:
    log = Changelog(
        PATH,
        (),
        (
            Reference("include", f"{LOJA}/001.xml"),
            Reference("include", "infra/database/liquibase/pedidos-api/001.xml"),
            Reference("sqlFile", "scripts/comum.sql"),
        ),
    )
    review = DatabaseReview((ChangelogChange(PATH, None, log),))
    found = database_findings(TrunkMode.WARN, review)
    assert [f.rule_id for f in found] == ["DB004", "DB004"]
    assert "da pasta do target pedidos-api" in found[0].message
    assert "de fora das pastas de target" in found[1].message


def test_unreadable_changelog_is_db005_and_not_waivable() -> None:
    review = DatabaseReview((ChangelogChange(PATH, None, None, "XML inválido"),))
    found = database_findings(TrunkMode.BLOCK, review)
    assert [(f.rule_id, f.severity, f.waivable) for f in found] == [
        ("DB005", Severity.BLOCK, False)
    ]


def test_changed_sql_file_used_by_applied_changeset_is_db001() -> None:
    sql = f"{LOJA}/sql/proc.sql"
    old = _cs(changes=("sqlFile",), sql_files=(sql,))
    untouched = Changelog(f"{LOJA}/002.xml", (old,))
    review = DatabaseReview(catalog=(untouched,), changed_sql=(sql,))
    found = database_findings(TrunkMode.WARN, review)
    assert [f.rule_id for f in found] == ["DB001"]
    assert "proc.sql" in found[0].message
    replayed = Changelog(f"{LOJA}/002.xml", (_cs(sql_files=(sql,), run_on_change=True),))
    assert (
        database_findings(TrunkMode.WARN, DatabaseReview(catalog=(replayed,), changed_sql=(sql,)))
        == []
    )


def test_sql_file_of_new_changeset_is_free_to_change() -> None:
    sql = f"{LOJA}/sql/novo.sql"
    new = _cs("9", changes=("sqlFile",), sql_files=(sql,), rollback=True)
    review = _review((), (new,), catalog=(Changelog(PATH, (new,)),), changed_sql=(sql,))
    assert _rules(review) == {}


def _waiver(rule: str, target: str | None = None) -> WaiverEntry:
    return WaiverEntry(rule, target, "ana", date(2026, 1, 1), date(2026, 2, 1))


def test_waivers_by_name_are_repo_wide() -> None:
    found = database_findings(TrunkMode.BLOCK, _review((_cs(),), (_cs(content="x"),)))
    waived = waive_named(found, [_waiver("changeset-alterado")], DATABASE_WAIVERS)
    assert waived[0].severity is Severity.INFO
    assert waived[0].message.startswith("dispensado por waiver de ana")
    scoped = waive_named(found, [_waiver("changeset-alterado", "api")], DATABASE_WAIVERS)
    assert scoped[0].severity is Severity.BLOCK
    assert set(DATABASE_WAIVERS.values()) == {"DB001", "DB002", "DB003", "DB004"}


def test_policy_org_repo_target() -> None:
    org = DatabasePrefs(DbMode.APPLY, 20, (("homolog", "hml"), ("prod", "prd")), TrunkMode.BLOCK)
    repo = DatabasePrefs(timeout_min=30, contexts=(("prod", "producao"),))
    policy = resolve_database(org, None, repo)
    assert policy == DatabasePolicy(
        "liquibase", DbMode.APPLY, 30, (("homolog", "hml"), ("prod", "producao")), TrunkMode.BLOCK
    )
    target = target_database(policy, "loja-api")
    assert target.changelog == f"{LOJA}/changelog-master.xml"
    assert target.credentials == "loja-api-banco"
    assert (target.context("homolog"), target.context("dev")) == ("hml", "dev")
    own = TargetDbPrefs("db/x.yaml", "s", DbMode.PLAN, 5, (("dev", "d"),))
    custom = target_database(policy, "loja-api", own)
    assert (custom.changelog, custom.credentials, custom.mode, custom.timeout_min) == (
        "db/x.yaml",
        "s",
        DbMode.PLAN,
        5,
    )
    assert custom.context("dev") == "d" and custom.context("homolog") == "hml"


def test_defaults_are_plan_and_warn() -> None:
    assert resolve_database() == DatabasePolicy()
    assert DatabasePolicy().mode is DbMode.PLAN and DatabasePolicy().rules is TrunkMode.WARN


def test_targets_from_folders_and_config() -> None:
    files = [f"{LOJA}/changelog-master.xml", "infra/database/liquibase/README.md", "api/x.cs"]
    prefs = {"pedidos-api": TargetDbPrefs(), "velho": TargetDbPrefs(mode=DbMode.OFF)}
    found = database_targets(DatabasePolicy(), files, prefs)
    assert [t.target for t in found] == ["loja-api", "pedidos-api"]
    assert folder_owner("infra/database/liquibase/x.xml") is None


def test_loosening_rules_is_gov010() -> None:
    block = DatabasePolicy(rules=TrunkMode.BLOCK)
    assert database_loosened(block, DatabasePolicy()) == ["banco.regras de block para warn"]
    assert database_loosened(DatabasePolicy(), block) == []
    changes = loosened(CycleView(database=block), CycleView(), ())
    assert changes == ["banco.regras de block para warn"]


def test_contracts_accept_the_banco_block() -> None:
    repo = HermesRepoConfig.model_validate(
        {
            "version": 2,
            "produto": "loja",
            "ciclo": {"ambientes": [{"nome": "dev"}]},
            "seguranca": {"nivel": "wood"},
            "engine": {"ref": "hermes/v1.0.0"},
            "banco": {
                "ferramenta": "liquibase",
                "modo": "aplicar",
                "timeout_min": 15,
                "contextos": {"dev": "dev", "homolog": "hml"},
                "regras": "block",
                "alvos": {"loja-api": {"changelog": f"{LOJA}/m.xml", "segredo": "loja-banco"}},
            },
        }
    )
    assert repo.banco is not None
    assert repo.banco.prefs() == DatabasePrefs(
        DbMode.APPLY, 15, (("dev", "dev"), ("homolog", "hml")), TrunkMode.BLOCK
    )
    assert repo.banco.target_prefs()["loja-api"].credentials == "loja-banco"
    org = HermesOrgConfig.model_validate(
        {
            "version": 1,
            "engine": {"repo": "acme/hermes-engine", "ref": "hermes/v1.0.0"},
            "registry": "ghcr.io/acme",
            "aprovadores_padrao": ["ana"],
            "banco": {"regras": "warn"},
        }
    )
    assert org.banco.prefs().rules is TrunkMode.WARN
