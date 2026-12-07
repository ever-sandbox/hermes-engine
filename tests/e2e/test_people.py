"""Quatro olhos com três pessoas, e o que afrouxa o ciclo (GOV010)."""

import pytest

from tests.e2e.lab.example import API, code
from tests.e2e.lab.world import World

pytestmark = pytest.mark.e2e


def test_the_author_of_the_code_does_not_approve_production(world: World) -> None:
    world.ship("feat(loja-api): v2", code(API, "v2"), author="bia")
    run = world.deliver(world.number("hermes/candidata-prod-"), "caio")
    assert run.ok, run.log()
    number = world.number("hermes/promover-prod-")
    world.hub.review(number, "bia")
    run = world.ci(number, "opened")
    assert world.rules(run) == {"PRD001"}
    assert "bia" in run.log("politica", "relatorio") + str(world.report(run)["findings"])
    world.hub.review(number, "caio")
    run = world.ci(number)
    assert run.ok, run.log("politica", "relatorio")


def test_the_author_of_the_code_does_not_accept_the_candidate(world: World) -> None:
    world.ship("feat(loja-api): v2", code(API, "v2"), author="caio")
    number = world.number("hermes/candidata-prod-")
    world.hub.review(number, "caio")
    assert world.rules(world.ci(number, "opened")) == {"ACE001"}
    # Forçada para dentro (sem o check), a produção continua barrada: o aceite é reconferido.
    assert world.push(world.skip_queue(number)).ok
    production = world.number("hermes/promover-prod-")
    world.hub.review(production, "bia")
    assert world.rules(world.ci(production, "opened")) == {"REL002"}


def test_whoever_asks_for_the_promotion_does_not_approve_it(world: World) -> None:
    world.ship("feat(loja-api): v2", code(API, "v2"))
    world.hub.close(world.number("hermes/candidata-prod-"))
    run = world.dispatch("hermes-promover", "caio", ambiente="prod", target=API, motivo="agora")
    assert run.ok, run.log()
    number = world.number("hermes/candidata-prod-")
    world.hub.review(number, "caio")
    assert world.rules(world.ci(number, "opened")) == {"ACE001"}


def test_whoever_pushes_to_the_pr_does_not_approve_it(world: World) -> None:
    world.ship("feat(loja-api): v2", code(API, "v2"))
    run = world.deliver(world.number("hermes/candidata-prod-"), "caio")
    assert run.ok, run.log()
    pr = world.only("hermes/promover-prod-")
    world.hub.push(pr["branch"], {"README.md": "# nota\n"}, "chore: nota", "bia")
    world.hub.review(pr["number"], "bia")
    assert "PRD001" in world.rules(world.ci(pr["number"]))


def test_approval_of_an_older_commit_does_not_count(world: World) -> None:
    world.ship("feat(loja-api): v2", code(API, "v2"))
    pr = world.only("hermes/candidata-prod-")
    world.hub.review(pr["number"], "caio")
    world.hub.push(pr["branch"], {"README.md": "# outra\n"}, "chore: outra", "ana")
    assert "ACE001" in world.rules(world.ci(pr["number"]))


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("aprovadores: [bia, caio]", "aprovadores: [bia, caio, ana]"),
        ("- {nome: homolog, promove_de: dev, smoke: true}", "- {nome: homolog, promove_de: dev}"),
        ("posmortem_horas: 48", "posmortem_horas: 240"),
    ],
    ids=["aprovador-a-mais", "smoke-a-menos", "posmortem-mais-longo"],
)
def test_loosening_the_cycle_needs_the_org(world: World, old: str, new: str) -> None:
    text = world.hub.repo.read("refs/heads/main", "hermes.yml") or ""
    assert old in text
    files: dict[str, str | None] = {"hermes.yml": text.replace(old, new)}
    number = world.change("chore/ciclo", "chore: ciclo", files)
    assert world.rules(world.ci(number, "opened")) == {"GOV010"}
    world.hub.review(number, "caio")  # aprova produção, mas não é aprovador da org
    assert world.rules(world.ci(number)) == {"GOV010"}
    world.hub.review(number, "bia")
    run = world.ci(number)
    assert run.ok, run.log("politica", "relatorio")
