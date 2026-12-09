"""Notificações (ADR 0024): eventos ligados, card por evento, contratos e caixa de saída."""

from typing import Any

import pytest
from pydantic import ValidationError

from hermes.contracts.org_config import HermesOrgConfig
from hermes.contracts.repo_config import HermesRepoConfig
from hermes.domain.branding import Brand
from hermes.domain.notification_card import CARD_CONTENT_TYPE, adaptive_card, teams_message
from hermes.domain.notification_routing import Routing
from hermes.domain.notifications import (
    ALL_EVENTS,
    Notice,
    NoticeEvent,
    NoticePrefs,
    approval_pending,
    failure,
    hotfix_merged,
    hotfix_opened,
    promoted,
    released,
    rollback_done,
    rollback_opened,
    sample,
)
from hermes.services.notifications import deliver, prepare_outbox
from hermes.services.outbox import Outbox
from tests.unit.test_promotion import CONFIG

URL = "https://acme.example/webhook/segredo-123"
BRAND = Brand(
    org="acme", icon="https://acme.example/i.png", version="v9.9.9", run_url="https://ci/run/1"
)
ORG = """
version: 1
engine: {repo: acme/hermes-engine, ref: hermes/v0.1.0}
registry: ghcr.io/acme
aprovadores_padrao: [acme*plataforma]
"""

P = NoticeEvent.PROMOTED
F = NoticeEvent.FAILURE


def enabled_events(org: NoticePrefs, repo: NoticePrefs | None) -> frozenset[NoticeEvent]:
    return Routing(org, repo).route().events


def test_enabled_events_inherit_override_and_switch_off() -> None:
    assert enabled_events(NoticePrefs(), None) == ALL_EVENTS
    assert enabled_events(NoticePrefs(events=(P,)), None) == {P}
    assert enabled_events(NoticePrefs(events=(P,)), NoticePrefs()) == {P}
    assert enabled_events(NoticePrefs(events=(P,)), NoticePrefs(events=(F,))) == {F}
    assert enabled_events(NoticePrefs(on=False), NoticePrefs(events=(F,))) == frozenset()
    assert enabled_events(NoticePrefs(), NoticePrefs(on=False)) == frozenset()
    assert enabled_events(NoticePrefs(), NoticePrefs(events=())) == frozenset()


ALL_NOTICES = [
    approval_pending("prod", "promover prod", ["ana", "acme*sre"], "Promoção para produção"),
    promoted("homolog", [("apps-api", "apps-api v1.2.0")], ["ana"]),
    failure("build e gates na main", "plan: failure"),
    hotfix_opened(3, "prod", "INC-1", "bia", ["ana"]),
    hotfix_merged("prod", [("apps-api", "apps-api v1.2.1")]),
    rollback_opened("dev", "smoke falhou", ["apps-api"]),
    rollback_done("dev"),
    released("prod", [("apps-api", "apps-api v1.2.0", "https://gh/rel/1")]),
    sample(),
]


@pytest.mark.parametrize("notice", ALL_NOTICES, ids=lambda n: f"{n.event}-{n.title}")
def test_card_for_every_event(notice: Notice) -> None:
    message = teams_message(
        adaptive_card(BRAND, notice.with_link("Abrir PR", "https://gh/pr/9"), "acme/loja")
    )
    assert message["type"] == "message"
    attachment = message["attachments"][0]
    assert attachment["contentType"] == CARD_CONTENT_TYPE
    card = attachment["content"]
    assert card["type"] == "AdaptiveCard"
    assert card["version"] == "1.4"
    header = card["body"][0]["columns"]
    assert header[0]["items"][0]["url"] == BRAND.icon
    assert header[1]["items"][0]["text"] == f"Hermes · {notice.title}"
    assert header[1]["items"][1]["text"] == "acme"
    facts = next(b for b in card["body"] if b["type"] == "FactSet")["facts"]
    assert facts[0] == {"title": "Repositório", "value": "acme/loja"}
    titles = [a["title"] for a in card["actions"]]
    assert "Abrir PR" in titles
    assert titles[-1] == "Ver execução"
    assert "evento" not in card["body"][-1]["text"]  # o enum cru não aparece para o leitor


def test_card_facts_skip_empty_and_cut_long_values() -> None:
    notice = promoted("dev", [("x", "x" * 500)], [])
    labels = [label for label, _ in notice.shown_facts()]
    assert labels == ["Ambiente", "Versões"]
    assert len(dict(notice.shown_facts())["Versões"]) == 300


def test_card_without_icon_or_links() -> None:
    card = adaptive_card(Brand(), rollback_done("dev"), "")
    assert len(card["body"][0]["columns"]) == 1
    assert "actions" not in card
    assert all(b["type"] != "FactSet" or b["facts"][0]["title"] == "Ambiente" for b in card["body"])


def test_release_buttons_are_limited() -> None:
    many = [(f"t{i}", f"t{i} v1.0.0", f"https://gh/rel/{i}") for i in range(9)]
    notice = released("prod", many)
    assert len(notice.shown_links()) == 4
    assert "t8 v1.0.0" in dict(notice.shown_facts())["Versões"]


def test_org_and_repo_contracts() -> None:
    from hermes.adapters.yaml_loader import parse_contract  # noqa: PLC0415

    assert parse_contract(ORG, "org", HermesOrgConfig).notificacoes.teams.eventos is None
    text = ORG + "notificacoes:\n  teams:\n    eventos: [falha, aprovacao_pendente]\n"
    teams = parse_contract(text, "org", HermesOrgConfig).notificacoes.teams
    assert teams.prefs() == NoticePrefs(True, (F, NoticeEvent.APPROVAL_PENDING))
    with pytest.raises(ValidationError):
        HermesOrgConfig.model_validate(
            {
                **parse_contract(ORG, "org", HermesOrgConfig).model_dump(),
                "notificacoes": {"teams": {"eventos": ["deploy"]}},
            }
        )
    with pytest.raises(ValidationError):  # a URL nunca vai no YAML
        HermesOrgConfig.model_validate(
            {
                **parse_contract(ORG, "org", HermesOrgConfig).model_dump(),
                "notificacoes": {"teams": {"webhook": URL}},
            }
        )
    repo = CONFIG.model_copy(update={"notificacoes": None})
    assert repo.notificacoes is None
    raw: dict[str, Any] = CONFIG.model_dump(mode="json")
    raw["notificacoes"] = {"teams": {"ligado": False}}
    assert HermesRepoConfig.model_validate(raw).notificacoes is not None


def _repo(teams: dict[str, Any] | None) -> HermesRepoConfig:
    raw: dict[str, Any] = CONFIG.model_dump(mode="json")
    if teams is not None:
        raw["notificacoes"] = {"teams": teams}
    return HermesRepoConfig.model_validate(raw)


def test_without_secret_notifications_are_off_with_a_log_line() -> None:
    outbox, notes = prepare_outbox({}, ORG, "org", _repo(None))
    assert outbox.events == frozenset()
    assert not outbox.channels
    assert notes == [
        "notificações do Teams desligadas: secret HERMES_TEAMS_WEBHOOK (ou HERMES_TEAMS_CANAIS)"
        " não configurado"
    ]
    outbox.add(sample())
    assert outbox.notices == []
    assert deliver(outbox, BRAND, "acme/loja") == []


def test_secret_must_be_https_and_is_never_shown() -> None:
    outbox, notes = prepare_outbox({"HERMES_TEAMS_WEBHOOK": "http://x/segredo"}, None, "org", None)
    assert not outbox.channels
    assert notes[0].startswith("⚠ HERMES_TEAMS_WEBHOOK não é uma URL https")
    assert all("segredo" not in note for note in notes)


def test_with_secret_repo_list_wins_and_switch_off_is_silent() -> None:
    env = {"HERMES_TEAMS_WEBHOOK": URL}
    outbox, notes = prepare_outbox(env, ORG, "org", _repo({"eventos": ["falha"]}))
    assert outbox.events == {F}
    assert set(outbox.channels) == {"padrao"}
    assert notes == []
    off, notes = prepare_outbox(env, ORG, "org", _repo({"ligado": False}))
    assert (off.events, off.channels, notes) == (frozenset(), {}, [])
    org_off = ORG + "notificacoes:\n  teams:\n    ligado: false\n"
    off, notes = prepare_outbox({}, org_off, "org", _repo({"eventos": ["falha"]}))
    assert (off.events, notes) == (frozenset(), [])


def test_deliver_reports_each_notice_and_failure_is_a_warning() -> None:
    sent: list[Any] = []

    def send(message: Any) -> str | None:
        sent.append(message)
        return None if len(sent) == 1 else "webhook do Teams respondeu HTTP 500"

    outbox = Outbox(ALL_EVENTS, {"padrao": send})
    outbox.add(sample())
    outbox.add(failure("main", "plan: failure"))
    lines = deliver(outbox, BRAND, "acme/loja")
    assert lines == [
        "aviso 'promovido' enviado ao Teams",
        "⚠ aviso 'falha' não enviado ao Teams: webhook do Teams respondeu HTTP 500",
    ]
    assert outbox.notices == []
    assert sent[0]["attachments"][0]["content"]["body"][1]["text"].startswith("Se você")


def test_outbox_only_keeps_enabled_events() -> None:
    outbox = Outbox(frozenset({F}))
    outbox.add(sample())
    outbox.add(failure("main", "x"))
    assert [n.event for n in outbox.notices] == [F]
    assert not outbox.wants(P)


def test_main_failure_names_the_commit_and_how_to_unlock() -> None:
    """ADR 0035: com a main vermelha só entram fix/revert; o aviso já diz qual revert fazer."""
    notice = failure("build e gates na main", "1 gate falhou", (), ("a" * 40, "feat: quebra (#7)"))
    facts = dict(notice.facts)
    assert facts["Commit"] == "aaaaaaa feat: quebra (#7)"
    assert facts["Para destravar"].startswith("git revert aaaaaaa num PR 'revert: ...'")
    assert "Commit" not in dict(failure("smoke", "x").facts)
