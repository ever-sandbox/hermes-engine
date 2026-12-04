"""Execuções fora de ordem: pushes próximos, push perdido e reexecução antiga."""

import pytest

from tests.e2e.lab.example import API, WEB, code
from tests.e2e.lab.world import World

pytestmark = pytest.mark.e2e


def _land(world: World, title: str, files: dict[str, str | None]) -> str:
    return world.commit(title, files, run=False)


@pytest.mark.parametrize("order", [(0, 1), (1, 0)], ids=["na-ordem", "invertida"])
def test_two_close_pushes_lose_no_target(world: World, order: tuple[int, int]) -> None:
    before = world.deployed("dev")
    shas = (
        _land(world, "feat(loja-api): v2", code(API, "v2")),
        _land(world, "feat(loja-web): v2", code(WEB, "v2")),
    )
    runs = [world.pushed(sha) for sha in shas]
    built: dict[str, str] = {}
    for index in order:
        run = world.execute(runs[index])
        assert run.ok, run.log()
        found = world.report(run)["artifacts"]
        built |= {a["target"]: a["digest"] for a in found}
    number = world.number("hermes/promover-dev-")
    assert world.in_pr(number, "dev") == built
    assert set(built) == set(before)
    run = world.deliver(number)
    assert run.ok, run.log()
    assert world.deployed("dev") == built


def test_overlapping_pushes_one_dies_before_delivering(world: World) -> None:
    """O primeiro push constrói e morre na entrega; o segundo leva os dois targets."""
    first = world.pushed(_land(world, "feat(loja-api): v2", code(API, "v2")))
    second = world.pushed(_land(world, "feat(loja-web): v2", code(WEB, "v2")))
    dead = world.execute(first, world.die_at("entrega", "POST .*/git/"))
    assert dead.results["entrega"] == "failure"
    assert world.hub.check(first.sha) == "failure"
    run = world.execute(second)
    assert run.ok, run.log()
    assert set(world.in_pr(world.number("hermes/promover-dev-"), "dev")) == {API, WEB}


def test_lost_push_is_resumed_by_the_next_one(world: World) -> None:
    lost = _land(world, "feat(loja-api): v2", code(API, "v2"))
    run = world.push(_land(world, "docs: leia-me", {"README.md": "# loja 2\n"}))
    assert run.ok, run.log()
    moved = world.in_pr(world.number("hermes/promover-dev-"), "dev")
    assert set(moved) == {API}
    assert world.deployed("dev")[API] != moved[API]
    assert lost[:7] not in world.only("hermes/promover-dev-")["branch"]


def test_old_run_reexecuted_does_not_regress(world: World) -> None:
    old = world.pushed(_land(world, "feat(loja-api): v2", code(API, "v2")))
    assert world.execute(old).ok
    merged = world.pushed(world.skip_queue(world.number("hermes/promover-dev-")))
    assert world.execute(merged).ok
    world.ship("feat(loja-api): v3", code(API, "v3"))
    state = {env: world.deployed(env) for env in ("dev", "homolog", "prod")}
    opened = {p["number"] for p in world.open()}

    for run in (old, merged):
        again = world.execute(run)
        assert again.ok, again.log()
    assert {p["number"] for p in world.open()} == opened
    assert {env: world.deployed(env) for env in state} == state
    assert "mudou depois deste commit" in merged.log("entrega")


def test_old_manual_rollback_reexecuted_is_refused(world: World) -> None:
    world.commit("feat(loja-api): v2", code(API, "v2"))
    assert world.deliver(world.number("hermes/promover-dev-")).ok
    asked = world.dispatch(
        "hermes-rollback", "ana", ambiente="dev", motivo="voltar a v1", target=API, digest=""
    )
    assert asked.ok, asked.log()
    assert world.push(world.skip_queue(world.number("hermes/rollback-dev-"))).ok
    now = world.deployed("dev")
    again = world.execute(asked)
    assert again.results["rollback"] == "failure"
    assert "dispare o hermes-rollback de novo" in again.log()
    assert world.deployed("dev") == now and not world.open("hermes/rollback-")
