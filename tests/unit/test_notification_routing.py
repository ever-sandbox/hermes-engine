"""Canais por contexto (ADR 0025): herança org → repo → target, um card por canal, secrets."""

import json
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from hermes.adapters.teams import channels_from_env
from hermes.adapters.worktree import Worktree
from hermes.adapters.yaml_loader import parse_contract
from hermes.contracts.org_config import HermesOrgConfig
from hermes.contracts.repo_config import HermesRepoConfig
from hermes.domain.branding import Brand
from hermes.domain.notification_routing import Routing, target_key, unknown_target_keys
from hermes.domain.notifications import (
    ALL_EVENTS,
    NoticeEvent,
    NoticePrefs,
    failure,
    promoted,
    released,
    sample,
)
from hermes.entrypoints.cli import main
from hermes.services.notifications import deliver, prepare_outbox
from hermes.services.outbox import Outbox
from hermes.services.validation import validate_worktree
from tests.unit.test_promotion import CONFIG

E = NoticeEvent
URL = "https://acme.example/webhook/segredo-padrao"
LOJA = "https://acme.example/webhook/segredo-loja"
ORG = """
version: 1
engine: {repo: acme/hermes-engine, ref: hermes/v0.1.0}
registry: ghcr.io/acme
aprovadores_padrao: [acme*plataforma]
notificacoes:
  teams:
    canal: plataforma
    eventos: [aprovacao_pendente, promovido, falha]
"""
BRAND = Brand(org="acme")


def _repo(teams: dict[str, Any]) -> HermesRepoConfig:
    raw: dict[str, Any] = CONFIG.model_dump(mode="json")
    raw["notificacoes"] = {"teams": teams}
    return HermesRepoConfig.model_validate(raw)


def _env(**channels: str) -> dict[str, str]:
    return {"HERMES_TEAMS_WEBHOOK": URL, "HERMES_TEAMS_CANAIS": json.dumps(channels)}


def test_target_key_prefers_exact_id_then_longest_context() -> None:
    keys = ["loja", "loja-api", "pagamentos"]
    assert target_key("loja-api", keys) == "loja-api"
    assert target_key("loja-worker", keys) == "loja"
    assert target_key("lojas-api", keys) is None
    assert target_key("pagamentos", keys) == "pagamentos"
    assert unknown_target_keys(["loja", "estoque", "loja-api"], {"loja-api", "loja-web"}) == [
        "estoque"
    ]


def test_inheritance_is_field_by_field_org_repo_target() -> None:
    org = NoticePrefs(events=(E.FAILURE, E.PROMOTED), channel="plataforma")
    repo = NoticePrefs(channel="loja")
    targets = {
        "loja": NoticePrefs(events=(E.FAILURE,)),
        "loja-api": NoticePrefs(channel="squad-api"),
        "loja-legado": NoticePrefs(on=False),
    }
    routing = Routing(org, repo, targets)
    assert routing.route() == routing.route("outro")
    assert routing.route().channel == "loja"
    assert routing.route().events == {E.FAILURE, E.PROMOTED}
    worker = routing.route("loja-worker")  # contexto "loja": eventos dele, canal do repo
    assert (worker.channel, worker.events) == ("loja", {E.FAILURE})
    api = routing.route("loja-api")  # ID exato: canal dele, eventos herdados da org
    assert (api.channel, api.events) == ("squad-api", {E.FAILURE, E.PROMOTED})
    assert routing.route("loja-legado").events == frozenset()
    assert Routing(NoticePrefs(on=False), repo, targets).events() == frozenset()
    assert Routing().route().channel == "padrao"


def test_notice_touching_targets_in_two_channels_becomes_two_cards() -> None:
    routing = Routing(
        NoticePrefs(),
        NoticePrefs(channel="loja"),
        {"pagamentos": NoticePrefs(channel="squad-pag", events=(E.FAILURE,))},
    )
    notice = promoted(
        "prod",
        [("loja-api", "loja-api v1.0.0"), ("loja-web", "loja-web v2.0.0"), ("pagamentos-api", "x")],
        ["ana"],
    )
    ((channel, card),) = routing.split(notice)  # pagamentos não quer "promovido"
    assert channel == "loja"
    assert card.targets == ("loja-api", "loja-web")
    fail = failure("smoke em prod", "smoke falhou", ["loja-api", "pagamentos-api", "loja-web"])
    parts = routing.split(fail)
    assert [(c, n.targets) for c, n in parts] == [
        ("loja", ("loja-api", "loja-web")),
        ("squad-pag", ("pagamentos-api",)),
    ]
    assert dict(parts[1][1].shown_facts())["Targets"] == "pagamentos-api"
    repo_wide = failure("build e gates na main", "plan: failure")
    assert routing.split(repo_wide) == [("loja", repo_wide)]


def test_release_buttons_follow_their_target() -> None:
    notice = released(
        "prod", [("loja-api", "loja-api v1.0.0", "https://gh/1"), ("pag", "pag v1", "https://gh/2")]
    )
    only = notice.only({"pag"})
    assert only.shown_links() == (("Release pag v1", "https://gh/2"),)
    assert dict(only.shown_facts())["Versões"] == "pag v1"


def test_contracts_org_has_channel_repo_has_targets() -> None:
    org = parse_contract(ORG, "org", HermesOrgConfig).notificacoes.teams
    assert org.prefs() == NoticePrefs(
        True, (E.APPROVAL_PENDING, E.PROMOTED, E.FAILURE), "plataforma"
    )
    with pytest.raises(ValidationError):  # org não aceita targets
        HermesOrgConfig.model_validate(
            {
                **parse_contract(ORG, "org", HermesOrgConfig).model_dump(),
                "notificacoes": {"teams": {"targets": {"loja": {"canal": "x"}}}},
            }
        )
    repo = _repo({"canal": "loja", "targets": {"loja-api": {"canal": "squad-api"}}})
    assert repo.notificacoes is not None
    assert repo.notificacoes.teams.targets["loja-api"].canal == "squad-api"
    with pytest.raises(ValidationError):  # canal é nome, nunca URL
        _repo({"canal": URL})
    with pytest.raises(ValidationError):  # target não aceita targets
        _repo({"targets": {"loja": {"targets": {}}}})


def test_channels_from_env_never_shows_urls() -> None:
    channels, notes = channels_from_env(_env(loja=LOJA))
    assert set(channels) == {"padrao", "loja"}
    assert notes == []
    channels, notes = channels_from_env({"HERMES_TEAMS_CANAIS": "{nao é json " + LOJA})
    assert channels == {}
    assert notes[0].startswith("⚠ HERMES_TEAMS_CANAIS não é um JSON")
    bad = {"Loja Grande": LOJA, "pag": "http://acme.example/segredo", "web": 3, LOJA: LOJA}
    channels, notes = channels_from_env({"HERMES_TEAMS_CANAIS": json.dumps(bad)})
    assert channels == {}
    assert len(notes) == 4
    assert all("segredo" not in note for note in notes)
    assert "segredo" not in repr(channels_from_env(_env(loja=LOJA)))
    channels, _ = channels_from_env({"HERMES_TEAMS_CANAIS": json.dumps({"padrao": LOJA})})
    assert set(channels) == {"padrao"}  # sem HERMES_TEAMS_WEBHOOK, vale o padrao do JSON


def test_prepare_outbox_routes_by_target_and_delivers_one_card_per_channel() -> None:
    repo = _repo({"targets": {"loja": {"canal": "loja", "eventos": ["falha", "promovido"]}}})
    outbox, notes = prepare_outbox(_env(loja=LOJA), ORG, "org", repo)
    assert notes == []
    assert outbox.events == {E.APPROVAL_PENDING, E.PROMOTED, E.FAILURE}
    sent: dict[str, list[Any]] = {"plataforma": [], "loja": [], "padrao": []}
    outbox.channels = {name: sent[name].append for name in ("loja", "padrao")}  # type: ignore[misc]
    outbox.add(failure("smoke em dev", "x", ["loja-api", "pagamentos-api"]))
    lines = deliver(outbox, BRAND, "acme/loja")
    assert lines == [
        "aviso 'falha' enviado ao Teams (canal loja)",
        "⚠ canal plataforma sem webhook em HERMES_TEAMS_CANAIS; usando o padrao",
        "aviso 'falha' enviado ao Teams",
    ]
    assert len(sent["loja"]) == 1
    assert len(sent["padrao"]) == 1


def test_channel_without_webhook_and_no_default_is_a_warning_once() -> None:
    sent: list[Any] = []
    outbox = Outbox(ALL_EVENTS, {"loja": sent.append}, Routing(NoticePrefs(channel="pag")))  # type: ignore[dict-item]
    outbox.add(sample())
    outbox.add(failure("main", "x"))
    lines = deliver(outbox, BRAND, "acme/loja")
    assert lines == ["⚠ canal pag sem webhook em HERMES_TEAMS_CANAIS; aviso não enviado"]
    assert sent == []


def test_cfg013_target_key_must_exist(tmp_path: Path) -> None:
    (tmp_path / "apps/backend/loja/api").mkdir(parents=True)
    (tmp_path / "apps/backend/loja/api/pom.xml").write_text("<project/>")
    raw = CONFIG.model_dump(mode="json", exclude_none=True)
    raw["notificacoes"] = {"teams": {"targets": {"loja": {"canal": "x"}, "estoque": {}}}}
    (tmp_path / "hermes.yml").write_text(json.dumps(raw))
    findings = validate_worktree(Worktree(tmp_path), None, date(2026, 1, 1))
    (found,) = [f for f in findings if f.rule_id == "CFG013"]
    assert "estoque" in found.message
    assert "loja-api" in found.fix


def test_cli_test_channel_and_target(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    sent: list[Any] = []

    class Response:
        status = 202

        def __enter__(self) -> "Response":
            return self

        def __exit__(self, *args: object) -> None:
            return None

    def urlopen(request: Any, timeout: float) -> Response:
        sent.append(request.full_url)
        return Response()

    for name, value in _env(loja=LOJA).items():
        monkeypatch.setenv(name, value)
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    monkeypatch.setattr("urllib.request.urlopen", urlopen)
    assert main(["notificar", "teste", "--canal", "loja"]) == 0
    assert sent == [LOJA]
    assert main(["notificar", "teste", "--canal", "pag"]) == 2
    raw = CONFIG.model_dump(mode="json", exclude_none=True)
    raw["notificacoes"] = {"teams": {"targets": {"loja": {"canal": "loja"}}}}
    (tmp_path / "hermes.yml").write_text(json.dumps(raw))
    args = ["notificar", "teste", "--hermes-yml", str(tmp_path / "hermes.yml")]
    assert main([*args, "--target", "loja-api"]) == 0
    assert main([*args, "--target", "outro-api"]) == 0
    assert sent == [LOJA, LOJA, URL]
    out = capsys.readouterr()
    assert "canal loja (target loja-api)" in out.out
    assert "canal pag sem webhook" in out.err
    assert "segredo" not in out.out + out.err
