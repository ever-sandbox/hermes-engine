"""O smoke e o rollback automático só alcançam o que a promoção mudou (ADR 0010)."""

from pathlib import Path

import pytest

from hermes.domain.quarantine import Rejected
from hermes.services.quarantine import load_quarantine
from hermes.services.rollback import ALL_TARGETS
from tests.integration.delivery_world import World, new_world


@pytest.fixture
def world(tmp_path: Path) -> World:
    return new_world(tmp_path)


def _merged(world: World, target: str, text: str = "v2") -> str:
    """Promoção do target mergeada em dev; a execução do merge ainda não rodou."""
    world.run(world.push(f"fix: {target} {text}", **{target: text}))
    return world.merge(world.promotion("dev").number)


def _rejected(world: World) -> list[Rejected]:
    return list(load_quarantine(world.repo, world.tip).active)


@pytest.mark.lento
def test_unstable_target_of_someone_else_is_not_tested_nor_reverted(world: World) -> None:
    world.run(_merged(world, "loja"))
    world.broken = {world.deployed("dev")["loja"], world.deployed("dev")["web"]}
    world.smoked.clear()
    world.run(_merged(world, "pix"))
    assert world.smoked == ["pix@dev"]
    assert not world.open("hermes/rollback-dev-")
    assert world.promotion("homolog").targets == {"loja", "pix"}


def test_promotion_whose_run_failed_is_tested_by_the_next_one(world: World) -> None:
    """Sem isto, a próxima promoção levaria adiante um target que ninguém testou."""
    _merged(world, "loja")
    world.broken = {world.deployed("dev")["loja"]}
    world.smoked.clear()
    world.run(_merged(world, "pix"))
    assert world.smoked == ["loja@dev", "pix@dev"]
    [back] = world.open("hermes/rollback-dev-")
    assert back.targets == {"loja"}
    assert not world.open("hermes/promover-homolog-")


@pytest.mark.lento
def test_a_later_promotion_that_finished_is_enough(world: World) -> None:
    _merged(world, "loja")
    world.run(_merged(world, "pix"))
    world.smoked.clear()
    world.run(_merged(world, "web"))
    assert world.smoked == ["web@dev"]


@pytest.mark.lento
def test_merge_of_a_rollback_proves_nothing_about_the_others(world: World) -> None:
    """A execução dele só testa o que voltou."""
    world.run(_merged(world, "web"))
    _merged(world, "loja")
    world.rollback("dev", "web")
    world.run(world.merge(world.open("hermes/rollback-dev-")[0].number))
    world.smoked.clear()
    world.run(_merged(world, "pix"))
    assert world.smoked == ["loja@dev", "pix@dev"]


def test_target_that_the_next_environment_already_has_is_not_tested(world: World) -> None:
    world.done.clear()
    world.smoked.clear()
    world.run(_merged(world, "pix"))
    assert world.smoked == ["pix@dev"]


@pytest.mark.lento
def test_target_with_an_open_rollback_stays_and_the_others_go_on(world: World) -> None:
    sha = _merged(world, "loja")
    world.broken = {world.deployed("dev")["loja"]}
    world.run(sha)
    assert world.open("hermes/rollback-dev-")
    lines = world.run(_merged(world, "pix"))
    assert world.promotion("homolog").targets == {"pix"}
    assert any("loja" in line and "rollback aberto em dev" in line for line in lines)


@pytest.mark.lento
def test_overtaken_run_still_tests_what_it_changed(world: World) -> None:
    sha = _merged(world, "loja")
    world.broken = {world.deployed("dev")["loja"]}
    _merged(world, "pix")
    world.smoked.clear()
    lines = world.run(sha)
    assert world.smoked == ["loja@dev"]
    [back] = world.open("hermes/rollback-dev-")
    assert back.targets == {"loja"}
    assert not any("próxima etapa" in line for line in lines)


@pytest.mark.lento
def test_restored_version_that_fails_stays_without_a_cascade(world: World) -> None:
    first = world.deployed("dev")["loja"]
    world.run(_merged(world, "loja"))
    world.deliver("homolog")
    world.rollback("dev", "loja")
    world.merge(world.open("hermes/rollback-dev-")[0].number)
    world.broken = {first}
    world.smoked.clear()
    lines = world.run(_merged(world, "pix"))
    assert world.smoked == ["loja@dev", "pix@dev"]
    assert not world.open("hermes/rollback-dev-")
    assert world.promotion("homolog").targets == {"pix"}
    assert any("a versão restaurada falhou no smoke de dev" in line for line in lines)


# ---------------------------------------------------------------- rollback sem target


def _back(world: World, *targets: str) -> set[str]:
    world.rollback("dev", *targets)
    [found] = world.open("hermes/rollback-dev-")
    world.run(world.merge(found.number))
    return set(found.targets)


@pytest.mark.lento
def test_rollback_without_target_undoes_the_last_promotion(world: World) -> None:
    world.run(world.push("fix: loja e web", loja="v2", web="v2"))
    world.run(world.merge(world.promotion("dev").number))
    world.run(_merged(world, "pix"))
    assert _back(world) == {"pix"}
    assert {r.target for r in _rejected(world)} == {"pix"}
    assert _back(world) == {"loja", "web"}  # a anterior ainda em vigor; o rollback não conta


@pytest.mark.lento
def test_rollback_of_every_target_is_explicit(world: World) -> None:
    world.run(_merged(world, "loja"))
    world.run(_merged(world, "pix"))
    assert _back(world, ALL_TARGETS) == {"loja", "pix"}  # web não tem para onde voltar


def test_edit_that_keeps_the_digest_is_not_a_promotion(world: World) -> None:
    world.run(_merged(world, "pix"))
    path = world.root / "infra/kubernetes/kustomize/web/overlays/dev/kustomization.yaml"
    path.write_text(path.read_text() + "replicas: []\n")
    world.push("chore: réplicas")
    assert _back(world) == {"pix"}
