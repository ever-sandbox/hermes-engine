"""GOV010 e limite acumulado do modo dev (ADR 0030)."""

from collections.abc import Callable, Sequence
from datetime import date, timedelta
from typing import Any

import pytest

from hermes.adapters.yaml_loader import dump_yaml, load_yaml
from hermes.contracts.repo_config import HermesRepoConfig
from hermes.domain.dev_mode import (
    DevDeclaration,
    DevModeSources,
    effective_dev_mode,
    ruleset_approvals,
    used_days,
)
from hermes.domain.four_eyes import PrPeople
from hermes.services.approvals import APPROVAL_LABEL
from hermes.services.dev_history import api_history
from hermes.services.four_eyes import Eyes
from hermes.services.loosening import LooseningCheck, loosening_findings
from hermes.services.team_approvers import team_warning
from tests.unit.pr_fakes import PeopleFakes

BASE = """version: 2
produto: loja
ciclo:
  canais: [pull_request, merge_main, hotfix_pr]
  hotfix:
    declarantes: [dora]
    aprovadores: [lia]
    posmortem_horas: 48
    exigir_incidente: true
  entrega: {pausar: [homolog]}
  ambientes:
    - {nome: dev}
    - {nome: homolog, promove_de: dev, smoke: true}
    - {nome: prod, promove_de: homolog, producao: true, aprovadores: [lia, rui], aceite: [bia]}
seguranca: {nivel: silver}
alvos:
  smoke: {api: {porta: 8080, contem: ok}, web: {porta: 80}}
engine: {ref: hermes/v0.33.0}
modo_dev: {expira: 2026-12-10, motivo: projeto novo em adoção}
"""
Edit = Callable[[dict[str, Any]], object]


def _env(doc: dict[str, Any], name: str) -> dict[str, Any]:
    found: dict[str, Any] = next(e for e in doc["ciclo"]["ambientes"] if e["nome"] == name)
    return found


def _edited(edit: Edit, text: str = BASE) -> str:
    doc = load_yaml(text, "hermes.yml")
    edit(doc)
    changed = dump_yaml(doc)
    HermesRepoConfig.model_validate(load_yaml(changed, "hermes.yml"))
    return changed


class PRs(PeopleFakes):
    def __init__(self, reviews: Sequence[tuple[str, str]] = (), label: Sequence[str] = ()) -> None:
        self.reviews, self.label = list(reviews), list(label)

    def author_and_reviews(self, number: int) -> tuple[str, list[tuple[str, str]]]:
        return "ana", self.reviews

    def current_labelers(self, number: int, label: str) -> list[str]:
        assert label == APPROVAL_LABEL
        return self.label

    def is_team_member(self, org: str, team: str, user: str) -> bool:
        return (team, user) == ("plataforma", "zeca")


def _check(head: str | None, base: str | None = BASE, **over: Any) -> LooseningCheck:
    values: dict[str, Any] = {"targets": {"api", "web"}, "approvers": ("oto",), **over}
    return LooseningCheck(7, base, head, **values)


def _found(check: LooseningCheck, prs: Any = None) -> list[str]:
    return [f.message for f in loosening_findings(prs or PRs(), check)]


def _drop_homolog(doc: dict[str, Any]) -> None:
    doc["ciclo"]["entrega"]["pausar"] = []
    doc["ciclo"]["ambientes"].pop(1)
    _env(doc, "prod")["promove_de"] = "dev"


def _detour(doc: dict[str, Any]) -> None:
    """homolog passa a vir depois da produção: some do caminho sem sumir da lista."""
    envs = doc["ciclo"]["ambientes"]
    envs[1:] = [envs[2], envs[1]]
    envs[1]["promove_de"], envs[2]["promove_de"] = "dev", "prod"


LOOSER: list[tuple[str, Edit]] = [
    ("prod deixa de ser produção", lambda d: _env(d, "prod").update(producao=False, aceite=[])),
    ("amplia os aprovadores de prod", lambda d: _env(d, "prod").update(aprovadores=["lia", "eva"])),
    ("amplia os aprovadores de prod", lambda d: _env(d, "prod").update(aprovadores=[])),
    ("amplia quem aceita", lambda d: _env(d, "prod").update(aceite=[])),
    ("remove o ambiente homolog", _drop_homolog),
    ("tira um ambiente do caminho até prod", _detour),
    ("desliga o smoke de homolog", lambda d: _env(d, "homolog").update(smoke=False)),
    ("remove o smoke de api", lambda d: d["alvos"]["smoke"].pop("api")),
    ("deixa de conferir a resposta", lambda d: d["alvos"]["smoke"]["api"].pop("contem")),
    ("descongela homolog", lambda d: d["ciclo"]["entrega"].update(pausar=[])),
    ("amplia os declarantes", lambda d: d["ciclo"]["hotfix"].update(declarantes=["dora", "eva"])),
    ("amplia os aprovadores de hotfix", lambda d: d["ciclo"]["hotfix"].update(aprovadores=["eva"])),
    ("prazo do pós-mortem", lambda d: d["ciclo"]["hotfix"].update(posmortem_horas=72)),
    ("exigir incidente", lambda d: d["ciclo"]["hotfix"].update(exigir_incidente=False)),
    ("liga as linhas", lambda d: d["ciclo"].update(linhas_de_manutencao=True)),
    ("renova o modo dev", lambda d: d["modo_dev"].update(expira=date(2026, 12, 11))),
]


@pytest.mark.parametrize(("what", "edit"), LOOSER, ids=[w for w, _ in LOOSER])
def test_loosening_waits_for_an_org_approver(what: str, edit: Edit) -> None:
    (found,) = loosening_findings(PRs(), _check(_edited(edit)))  # type: ignore[arg-type]
    assert (found.rule_id, found.severity.value, found.waivable) == ("GOV010", "block", False)
    assert what in found.message
    assert "oto" in found.message


def _off(doc: dict[str, Any]) -> None:
    doc["ciclo"]["canais"].remove("hotfix_pr")


def test_turning_on_what_was_off_is_loosening() -> None:
    off = _edited(_off)  # o bloco sem o canal não vale: ligar o canal é ligar o hotfix
    assert "liga o hotfix" in _found(_check(BASE, off))[0]
    without = _edited(lambda d: d.pop("modo_dev"))
    assert "liga o modo dev" in _found(_check(BASE, without))[0]
    silent = _edited(lambda d: d["modo_dev"].update(autoaprovacao=False))
    assert "liga o modo dev" in _found(_check(BASE, silent))[0]


def _stage(doc: dict[str, Any]) -> None:
    doc["ciclo"]["ambientes"].insert(2, {"nome": "stage", "promove_de": "homolog"})
    _env(doc, "prod")["promove_de"] = "stage"


TIGHTER: list[Edit] = [
    lambda d: _env(d, "prod").update(aprovadores=["lia"]),
    lambda d: d.pop("modo_dev"),
    lambda d: d["modo_dev"].update(expira=date(2026, 12, 1)),
    lambda d: d["ciclo"].pop("hotfix") and _off(d),
    lambda d: d["ciclo"]["hotfix"].update(posmortem_horas=24),
    lambda d: d["ciclo"]["entrega"].update(pausar=["homolog", "prod"]),
    lambda d: _env(d, "dev").update(smoke=True, automatico=True),
    lambda d: d["alvos"]["smoke"].update(nova={"porta": 1}),
    _stage,
    lambda d: d.update(produto="outra"),
]


@pytest.mark.parametrize("edit", TIGHTER)
def test_tightening_asks_nothing(edit: Edit) -> None:
    assert _found(_check(_edited(edit))) == []


def test_smoke_of_a_target_that_is_gone_may_go() -> None:
    head = _edited(lambda d: d["alvos"]["smoke"].pop("api"))
    assert _found(_check(head, targets={"web"})) == []


def test_org_defaults_are_the_effective_list() -> None:
    empty = _edited(lambda d: _env(d, "prod").update(aprovadores=[], aceite=[]))
    same = _edited(lambda d: _env(d, "prod").update(aprovadores=["oto"], aceite=[]))
    assert _found(_check(same, empty)) == _found(_check(empty, same)) == []
    on = _edited(lambda d: d["ciclo"].update(linhas_de_manutencao=True))
    assert _found(_check(on, lines=True)) == []


def test_empty_list_without_an_org_is_anyone() -> None:
    anyone = _edited(lambda d: _env(d, "prod").update(aprovadores=[], aceite=["bia"]))
    assert "amplia os aprovadores" in _found(_check(anyone, approvers=()))[0]
    assert _found(_check(BASE, anyone, approvers=())) == []


def test_adoption_and_unreadable_files_are_for_other_rules() -> None:
    assert _found(_check(BASE, None)) == []
    assert _found(_check("a: [")) == []
    assert _found(_check(None)) == []


HEAD = _edited(lambda d: _env(d, "prod").update(producao=False, aceite=[]))


def test_only_an_org_approver_who_is_not_the_author_counts() -> None:
    def ok(*reviews: str, **over: Any) -> bool:
        prs = PRs([(u, "APPROVED") for u in reviews])
        return _found(_check(HEAD, **over), prs) == []

    assert ok("oto")
    assert ok("zeca", approvers=("acme*plataforma",))
    assert not ok("lia")  # aprovadora do repositório, não da org
    assert not ok("ana")  # autora do PR
    assert not ok("ana", approvers=("ana",))
    assert ok("lia", approvers=())  # sem org (ADR 0005): qualquer revisor que não o autor
    pushed = PRs([("oto", "APPROVED")])
    pushed.people = PrPeople(pushers=frozenset({"oto"}))
    assert _found(_check(HEAD, eyes=Eyes()), pushed) != []


def test_only_the_dev_mode_of_the_org_lets_the_author_approve() -> None:
    labeled = PRs(label=["ana"])
    assert _found(_check(HEAD), labeled) != []
    assert _found(_check(HEAD, org_dev_mode=True), labeled) == []
    assert _found(_check(HEAD, org_dev_mode=True)) != []  # sem a etiqueta, nem a org libera


def test_team_of_the_org_needs_the_reader_app() -> None:
    config = HermesRepoConfig.model_validate(load_yaml(BASE, "x"))
    check = _check(HEAD, approvers=("acme*plataforma",))
    found = loosening_findings(PRs(), check)  # type: ignore[arg-type]
    assert [f.rule_id for f in team_warning(config, found, False, check.approvers)] == ["APR001"]
    assert team_warning(config, found, True, check.approvers) == []
    assert team_warning(config, [], False, check.approvers) == []


# ------------------------------------------------------------------- total acumulado

START = date(2026, 1, 1)


def _day(n: int) -> date:
    return START + timedelta(days=n)


def test_used_days_survive_renewal_and_toggling() -> None:
    renewed = [DevDeclaration(_day(0), _day(89)), DevDeclaration(_day(80), _day(160))]
    assert used_days(renewed, _day(150)) == 151
    off = [*renewed, DevDeclaration(_day(100), None)]
    assert used_days(off, _day(150)) == 101
    again = [*off, DevDeclaration(_day(140), _day(200))]
    assert used_days(again, _day(150)) == 112
    expired = [DevDeclaration(_day(0), _day(9))]
    assert used_days(expired, _day(150)) == 10
    flips = [DevDeclaration(_day(n // 2), _day(50) if n % 2 == 0 else None) for n in range(20)]
    assert used_days(flips, _day(150)) == 10  # ligado de manhã e desligado à noite conta o dia
    assert used_days([], _day(1)) == 0


def test_declaration_beyond_the_window_only_counts_the_window() -> None:
    too_long = [DevDeclaration(_day(0), _day(300))]
    assert used_days(too_long, _day(150)) == 0  # ainda ignorado (DEV003)
    assert used_days(too_long, _day(215)) == 6


def test_exhausted_repo_dev_mode_is_ignored_and_only_the_org_extends() -> None:
    today = _day(150)

    def codes(**over: Any) -> tuple[bool, list[str]]:
        values: dict[str, Any] = {"repo": _day(180), "repo_allowed": True, **over}
        active, found = effective_dev_mode(DevModeSources(**values), today)
        return active, [f.rule_id for f in found]

    assert codes(repo_used=180) == (True, ["DEV001"])
    assert codes(repo_used=181) == (False, ["DEV005"])
    assert codes(repo_used=181, repo_limit=200) == (True, ["DEV001"])
    assert codes(repo_used=999, org=_day(160)) == (True, ["DEV001"])
    assert ruleset_approvals(1, _day(180), True, today) == (0, _day(180))
    assert ruleset_approvals(1, _day(180), True, today, True) == (1, None)


def test_history_from_the_api_is_oldest_first() -> None:
    class Api:
        def get_all(self, path: str) -> list[Any]:
            assert path == "/repos/acme/loja/commits?path=hermes.yml"
            return [
                {"sha": s, "commit": {"committer": {"date": f"2026-0{n}-01T23:30:00-03:00"}}}
                for s, n in (("new", 2), ("old", 1))
            ]

        def get(self, path: str) -> Any:
            import base64  # noqa: PLC0415

            text = BASE if path.endswith("ref=new") else "antigo: [não vale"
            return {"content": base64.b64encode(text.encode()).decode()}

    assert api_history(Api(), "acme/loja") == [  # type: ignore[arg-type]
        DevDeclaration(date(2026, 1, 2), None),
        DevDeclaration(date(2026, 2, 2), date(2026, 12, 10)),
    ]
