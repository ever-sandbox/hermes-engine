"""Branches ``hermes/*`` de PRs já fechados não se acumulam (GOV-BR-004)."""

from pathlib import Path

import pytest

from tests.integration.delivery_world import World, new_world


@pytest.fixture
def world(tmp_path: Path) -> World:
    return new_world(tmp_path)


def test_superseded_promotion_takes_its_branch_along(world: World) -> None:
    world.run(world.push("fix: loja", loja="v2"))
    old = world.promotion("dev")
    world.run(world.push("fix: web", web="v2"))
    new = world.promotion("dev")
    assert old.branch not in world.hub.branches
    assert new.branch in world.hub.branches


def test_branches_left_by_closed_prs_are_deleted_on_the_next_delivery(world: World) -> None:
    """PR fechado à mão (ou por uma versão sem a limpeza) deixou a branch: a próxima entrega
    do mesmo destino apaga; a do PR aberto, a sem PR e a de outro destino ficam."""
    world.run(world.push("fix: loja", loja="v2"))
    old = world.promotion("dev")
    world.hub._pull(old.number)["state"] = "closed"
    assert old.branch in world.hub.branches
    world.hub.branches["hermes/promover-dev-1234567"] = {}  # execução que ainda vai abrir o PR
    world.hub.branches["hermes/promover-dev-eu-7654321"] = {}  # outro ambiente
    world.hub.add_pull("hermes/promover-dev-eu-7654321", state="closed")
    lines = world.run(world.push("fix: web", web="v2"))
    new = world.promotion("dev")
    assert old.branch not in world.hub.branches
    assert f"branches de PRs fechados apagadas: {old.branch}" in lines
    assert new.branch in world.hub.branches
    assert "hermes/promover-dev-1234567" in world.hub.branches
    assert "hermes/promover-dev-eu-7654321" in world.hub.branches


def test_nothing_to_delete_says_nothing(world: World) -> None:
    lines = world.run(world.push("fix: loja", loja="v2"))
    assert not any("apagadas" in line for line in lines)
