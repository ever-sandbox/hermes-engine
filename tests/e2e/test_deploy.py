"""A promoção só segue quando o CD confirma a implantação pelo GitHub Deployments (ADR 0031)."""

import threading

import pytest

from tests.e2e.lab.example import API, WEB, code
from tests.e2e.lab.world import World

pytestmark = pytest.mark.e2e


def _confirmed(world: World, minutes: int) -> int:
    """Liga a confirmação no hermes.yml da main; devolve o número do PR de dev do build novo."""
    text = world.hub.repo.read("refs/heads/main", "hermes.yml") or ""
    rule = f"ciclo:\n  implantacao: {{confirmar: true, prazo_minutos: {minutes}}}\n"
    files = {"hermes.yml": text.replace("ciclo:\n", rule)}
    world.commit("chore: confirma a implantação", files, run=False)
    world.commit("feat(loja-api): v2", code(API, "v2"))
    return world.number("hermes/promover-dev-")


def test_the_cd_confirms_and_the_chain_goes_on(world: World) -> None:
    sha = world.skip_queue(_confirmed(world, 5))
    asked = threading.Event()

    def cd(route: str) -> None:
        """O CD sincroniza quando o Hermes começa a esperar, e termina segundos depois."""
        if route.startswith("/deployments") and not asked.is_set():
            asked.set()
            world.deploy(f"dev/{API}", "in_progress")
            threading.Timer(2, world.deploy, (f"dev/{API}", "success")).start()

    world.api.on_read = cd
    run = world.push(sha)
    assert run.ok, run.log()
    assert asked.is_set()
    log = run.log("entrega")
    assert f"confirmada em dev ({API})" in log, log
    assert log.index("confirmada em dev") < log.index(f"smoke {API}@dev")
    assert world.open("hermes/promover-homolog-")


def test_without_confirmation_nothing_goes_on_until_the_cd_answers(world: World) -> None:
    number = _confirmed(world, 1)
    sha = world.skip_queue(number)
    run = world.push(sha)
    assert run.results["entrega"] == "failure", run.log()
    log = run.log("entrega")
    assert "DPL001 dev" in log, log
    assert f"smoke {API}@dev" not in log
    assert not world.open("hermes/promover-homolog-")
    assert world.hub.check(sha) == "failure"
    comments = world.hub.state["comments"].get(str(number), [])
    assert any("DPL001" in c["body"] for c in comments)

    # O CD aplica a main depois; o push seguinte retoma a etapa (ADR 0028).
    world.deploy("dev", "success")
    world.commit("feat(loja-web): v2", code(WEB, "v2"))
    assert world.hub.check(sha) == "failure"
    homolog = world.only("hermes/promover-homolog-")
    assert API in world.in_pr(int(homolog["number"]), "homolog")
