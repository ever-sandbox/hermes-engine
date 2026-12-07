"""Org com o ``.github`` privado: a App Hermes Leitura lê antes do código do PR (``hermes
leitura``) e cada job a usa só para a org."""

import pytest

from tests.e2e.lab.example import API, code, org_text
from tests.e2e.lab.world import READER, World

pytestmark = pytest.mark.e2e


def _private(world: World, approvers: str = "[bia]") -> None:
    text = org_text(world.registry).replace(
        "aprovadores_padrao: [bia]", f"aprovadores_padrao: {approvers}"
    )
    world.hub.publish_org(text)
    world.hub.org_private = True


def test_private_org_is_read_by_the_reader_app_and_the_token_dies(world: World) -> None:
    _private(world)
    world.reader = True
    number = world.change("feat/v2", "feat(loja-api): v2", code(API, "v2"))
    run = world.ci(number, "opened")
    assert run.ok, run.log()
    assert "hermes-org.yml: lido" in run.log("politica", "relatorio")
    run = world.push(world.enter(number))
    assert run.ok, run.log()
    assert world.number("hermes/promover-dev-")
    assert world.live_tokens(READER) == [], "token de leitura que sobrou depois dos jobs"


def test_private_org_without_the_reader_app_fails_closed(world: World) -> None:
    _private(world)
    number = world.change("feat/v2", "feat(loja-api): v2", code(API, "v2"))
    run = world.ci(number, "opened")
    assert run.results["politica"] == "failure"
    assert "Hermes Leitura" in run.log("politica", "relatorio")
    assert world.hub.check(world.hub.head_sha(world.hub.pull(number))) == "failure"


def test_team_approver_is_known_through_the_reader_app(world: World) -> None:
    """GOV010 pede um aprovador da org, que é um time: só a App Hermes Leitura sabe quem é."""
    _private(world, "[acme*plataforma]")
    world.hub.teams = {"plataforma": ["caio"]}
    world.reader = True
    text = world.hub.repo.read("refs/heads/main", "hermes.yml") or ""
    files: dict[str, str | None] = {
        "hermes.yml": text.replace("posmortem_horas: 48", "posmortem_horas: 240")
    }
    number = world.change("chore/ciclo", "chore: ciclo", files)
    assert world.rules(world.ci(number, "opened")) == {"GOV010"}
    world.hub.review(number, "bia")  # não é do time
    assert world.rules(world.ci(number)) == {"GOV010"}
    world.hub.review(number, "caio")
    run = world.ci(number)
    assert run.ok, run.log("politica", "relatorio")
