"""Hotfix: registro, regras de declaração, pós-mortem e edição do registro (ADR 0020)."""

from datetime import UTC, datetime, timedelta

from hermes.adapters.yaml_loader import dump_yaml, load_yaml
from hermes.domain.freeze import PrIdentity
from hermes.domain.hotfix import (
    HotfixRecord,
    HotfixTarget,
    hotfix_branch,
    incident_key,
    is_hermes_hotfix,
    is_hotfix_commit,
    next_hotfix_number,
    overdue_records,
    parse_record_path,
    record_path,
)
from hermes.domain.hotfix_rules import (
    config_finding,
    declaration_findings,
    overdue_finding,
    record_edit_finding,
)

D1 = "sha256:" + "1" * 64
MERGED = datetime(2026, 11, 20, 10, 0, tzinfo=UTC)


def record(number: int = 1, url: str = "", pr: int = 42) -> HotfixRecord:
    return HotfixRecord.create(
        number,
        MERGED,
        48,
        incident="INC-123",
        declarant="dora",
        pr=pr,
        reason="fix(api): corrige login [INC-123]",
        environment="prod",
        commit="c" * 40,
        targets={"apps-api": HotfixTarget("ghcr.io/acme/api", D1, "1.2.4")},
        posmortem_url=url,
    )


def test_record_round_trip_and_deadline() -> None:
    original = record()
    doc = load_yaml(dump_yaml(original.to_doc()), "r")
    assert doc["posmortem_ate"] == "2026-11-22T10:00:00Z"
    assert doc["posmortem_url"] == ""
    assert doc["alvos"]["apps-api"] == {
        "imagem": "ghcr.io/acme/api",
        "digest": D1,
        "versao": "1.2.4",
    }
    assert HotfixRecord.from_doc(doc) == original


def test_paths_numbers_and_names() -> None:
    assert record_path(3) == ".hermes/hotfix/3.yml"
    assert parse_record_path(".hermes/hotfix/3.yml") == 3
    assert parse_record_path(".hermes/hotfix/03.yml") is None
    assert parse_record_path(".hermes/waivers.yml") is None
    assert next_hotfix_number([record_path(1), record_path(4), "x"]) == 5
    assert next_hotfix_number([record_path(1)], taken=[2]) == 3
    assert hotfix_branch(2, "a" * 40) == "hermes/hotfix-2-aaaaaaa"
    assert incident_key("fix(api): corrige [INC-123]") == "INC-123"
    assert incident_key("fix(api): corrige INC-123") is None
    assert incident_key("fix: [inc-1]") is None


def test_hermes_hotfix_needs_title_and_branch() -> None:
    title = "hermes: hotfix 2 para prod (aaaaaaa)"
    assert is_hermes_hotfix(PrIdentity(1, title, "hermes/hotfix-2-aaaaaaa"))
    assert not is_hermes_hotfix(PrIdentity(1, title, "hotfix/x"))
    assert not is_hermes_hotfix(PrIdentity(1, "fix: x", "hermes/hotfix-2-aaaaaaa"))
    assert is_hotfix_commit(title)
    assert is_hotfix_commit("chore(hermes): hotfix 2 para prod")
    assert not is_hotfix_commit("fix(api): hotfix do login")


def test_overdue_only_without_url_after_deadline() -> None:
    late = MERGED + timedelta(hours=49)
    assert record().overdue(late)
    assert not record().overdue(MERGED + timedelta(hours=47))
    assert not record(url="https://wiki.example/pm/1").overdue(late)
    assert overdue_records([record(2), record(1, url="https://x.example"), record(3)], late) == [
        record(2),
        record(3),
    ]


def _rules(title: str, declarant: bool = True, required: bool = True) -> list[str]:
    found = declaration_findings(title, "dora", ("acme*plantao",), declarant, required)
    return [f.rule_id for f in found]


def test_declaration_rules() -> None:
    assert _rules("fix(api): corrige login [INC-123]") == []
    assert _rules("fix(api): corrige login [INC-123]", declarant=False) == ["HOT002"]
    assert _rules("fix(api): corrige login") == ["HOT003"]
    assert _rules("fix(api): corrige login", required=False) == []
    assert _rules("feat(api): nova tela [INC-1]") == ["HOT004"]
    assert _rules("fix(api)!: muda contrato [INC-1]") == ["HOT004"]
    found = declaration_findings("fix: x", "eva", ("dora",), False, True)
    assert "@eva não pode declarar hotfix (declarantes: dora)" in found[0].message
    assert all(f.finding_class.value == "policy" and not f.waivable for f in found)


def test_overdue_finding_blocks_only_new_hotfix() -> None:
    assert overdue_finding([], block=True) is None
    blocking = overdue_finding([record()], block=True)
    warning = overdue_finding([record()], block=False)
    assert blocking is not None and warning is not None
    assert (blocking.rule_id, blocking.severity.value) == ("HOT005", "block")
    assert warning.severity.value == "warn"
    assert "INC-123" in warning.message
    assert "Nenhum hotfix novo" in blocking.message


def test_record_edit_only_fills_posmortem_url() -> None:
    base = record().to_doc()
    filled = {**base, "posmortem_url": "https://wiki.example/pm/1"}
    path = record_path(1)
    assert record_edit_finding(path, base, filled) is None
    assert record_edit_finding(path, base, {**filled, "declarante": "eva"}) is not None
    assert (
        record_edit_finding(path, base, {**base, "posmortem_url": "http://x.example"}) is not None
    )
    assert record_edit_finding(path, base, {**base, "posmortem_url": "https://"}) is not None
    assert record_edit_finding(path, filled, {**filled, "posmortem_url": "https://o.example"})
    assert record_edit_finding(path, None, filled) is not None  # criado à mão
    found = record_edit_finding(path, base, None)  # apagado
    assert found is not None and found.rule_id == "HOT007"


def test_config_finding_warns_when_policy_has_no_effect() -> None:
    assert config_finding(False, False, True) is None
    assert config_finding(True, True, True) is None
    channel = config_finding(True, False, True)
    assert channel is not None and channel.rule_id == "HOT009"
    assert "hotfix_pr" in channel.message
    prod = config_finding(True, True, False)
    assert prod is not None and "produção" in prod.message
