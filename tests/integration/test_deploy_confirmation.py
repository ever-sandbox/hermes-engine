"""E5: a promoção só segue quando o CD confirma a implantação (DPL001, ADR 0031).

Git real e a espera de verdade (``wait_deployment`` com ``MainLine``); falsos só o GitHub, o
relógio e o que o CD postou.
"""

import time
from dataclasses import dataclass, field, replace
from pathlib import Path

import pytest

from hermes.domain.deployments import Deployment
from hermes.domain.promotion import EnvSpec
from hermes.services.catch_up import CatchUp, catch_up
from hermes.services.deploy_confirmation import (
    Confirmation,
    DeployAsk,
    DeployWatch,
    MainLine,
    wait_deployment,
)
from hermes.services.promote import PromoteHooks, promote
from tests.integration.delivery_world import HERMES_YML, World, new_world
from tests.integration.test_cli import commit, write

CONFIRMED = HERMES_YML.replace(
    "ciclo:\n", "ciclo:\n  implantacao: {confirmar: true, prazo_minutos: 2}\n", 1
)


@dataclass
class Cd:
    """O que o CD postou no GitHub, e o relógio da espera."""

    posted: list[Deployment] = field(default_factory=list)
    reads: int = 0
    slept: float = 0.0
    started: float = field(default_factory=time.time)

    def post(self, env: str, sha: str, state: str | None) -> None:
        self.posted.append(Deployment(len(self.posted) + 1, sha, env, state))

    def read(self, names: object, wanted: object) -> list[Deployment]:
        self.reads += 1
        return [d for d in self.posted if d.environment in names and wanted(d.sha)]  # type: ignore[operator]

    def now(self) -> float:
        return self.started + self.slept

    def sleep(self, seconds: float) -> None:
        self.slept += seconds


def _confirm(world: World, cd: Cd, tip: str) -> object:
    line = MainLine(world.repo, tip)
    watch = DeployWatch(
        cd.read,
        line.covers,
        lambda c: float(world.repo.commit_time(c)),
        sleep=cd.sleep,
        now=cd.now,
    )

    def confirm(env: EnvSpec, sha: str, targets: tuple[str, ...]) -> Confirmation:
        return wait_deployment(watch, DeployAsk(env.name, sha, targets, env.deploy.minutes))

    return confirm


@pytest.fixture
def cd() -> Cd:
    return Cd()


@pytest.fixture
def world(tmp_path: Path, cd: Cd) -> World:
    found = new_world(tmp_path)
    write(found.root, "hermes.yml", CONFIRMED)
    commit(found.root, "chore: confirma a implantação")
    plain = found.hooks

    def hooks(tip: str) -> PromoteHooks:
        return replace(plain(tip), confirm=_confirm(found, cd, tip))  # type: ignore[arg-type]

    found.hooks = hooks  # type: ignore[method-assign]
    return found


def _merged_in_dev(world: World) -> str:
    world.run(world.push("fix: loja", loja="v2"))
    return world.merge(world.promotion("dev").number)


def test_without_deployment_waits_until_the_deadline_and_blocks(world: World, cd: Cd) -> None:
    lines = world.run(_merged_in_dev(world))
    assert any("DPL001 dev (loja)" in line and "2 min" in line for line in lines), lines
    assert not world.open("hermes/promover-homolog-")
    assert "loja@dev" not in world.smoked, "smoke só depois da confirmação"
    assert cd.reads > 2, "consulta de novo até o prazo"
    assert 0 < cd.slept <= 120
    assert any("/issues/" in path for _, path in world.hub.writes), "aviso no PR do merge"


def test_success_of_the_commit_goes_on(world: World, cd: Cd) -> None:
    merged = _merged_in_dev(world)
    cd.post("dev", merged, "success")
    lines = world.run(merged)
    assert any("implantação de" in line and "confirmada em dev" in line for line in lines)
    assert world.promotion("homolog").targets == {"loja"}
    assert "loja@dev" in world.smoked
    assert cd.slept == 0


@pytest.mark.parametrize("state", ["failure", "error"])
def test_failure_blocks_at_once(world: World, cd: Cd, state: str) -> None:
    merged = _merged_in_dev(world)
    cd.post("dev/loja", merged, state)
    lines = world.run(merged)
    assert any(f"DPL001 dev (loja): o CD informou '{state}'" in line for line in lines)
    assert not world.open("hermes/promover-homolog-")
    assert cd.slept == 0


def test_older_commit_does_not_count(world: World, cd: Cd) -> None:
    merged = _merged_in_dev(world)
    cd.post("dev", world.repo.parents(merged)[0], "success")
    lines = world.run(merged)
    assert any("DPL001" in line for line in lines)
    assert not world.open("hermes/promover-homolog-")


def test_descendant_on_main_counts(world: World, cd: Cd) -> None:
    merged = _merged_in_dev(world)
    write(world.root, "nota.md", "nota")
    later = world.push("docs: nota")
    cd.post("dev", later, "success")
    world.run(merged, tip=later)
    assert world.promotion("homolog").targets == {"loja"}


@pytest.mark.lento
def test_every_target_needs_its_own_confirmation(world: World, cd: Cd) -> None:
    world.run(world.push("fix: loja e web", loja="v2", web="v2"))
    merged = world.merge(world.promotion("dev").number)
    cd.post("dev/loja", merged, "success")
    lines = world.run(merged)
    assert any("DPL001 dev (loja, web)" in line for line in lines)
    cd.post("dev/web", merged, "success")
    world.hub.states[merged] = "failure"
    lines = world.run(world.push("fix: pix", pix="v2"))
    assert world.promotion("homolog").targets == {"loja", "web"}, lines


def test_production_without_confirmation_has_no_release(world: World, cd: Cd) -> None:
    [candidate] = world.open("hermes/candidata-prod-")
    world.run(world.merge(candidate.number))
    merged = world.merge(world.promotion("prod").number)
    done: list[int] = []
    data = world.data(merged)
    hooks = replace(
        world.hooks(world.tip),
        release=lambda _e, n: [str(done.append(n))],  # type: ignore[func-returns-value]
    )
    lines = promote(world.prs, data.state.tree, data, hooks)  # type: ignore[union-attr]
    assert done == []
    assert any("DPL001 prod" in line for line in lines)
    cd.post("prod", merged, "success")
    promote(world.prs, data.state.tree, data, hooks)  # type: ignore[union-attr]
    assert done


def test_catch_up_of_an_old_commit_looks_once(world: World, cd: Cd) -> None:
    """A retomada não espera de novo o prazo inteiro: ele conta do merge."""
    merged = _merged_in_dev(world)
    world.hub.states[merged] = "failure"
    sha = world.push("fix: web", web="v2")
    data = world.data(sha)
    cd.started = world.repo.commit_time(merged) + 3600.0
    hooks = world.hooks(world.tip)
    ask = CatchUp(lambda c: world.prs.check_state(c, "Hermes CI"))
    lines = catch_up(world.prs, data.state.tree, data, hooks, ask)  # type: ignore[union-attr]
    assert any("DPL001" in line for line in lines)
    assert (cd.reads, cd.slept) == (1, 0)
    cd.post("dev", sha, "success")
    catch_up(world.prs, data.state.tree, data, hooks, ask)  # type: ignore[union-attr]
    assert world.promotion("homolog").targets == {"loja"}


def test_turned_off_keeps_the_old_behaviour(tmp_path: Path, cd: Cd) -> None:
    world = new_world(tmp_path)
    plain = world.hooks
    world.hooks = lambda tip: replace(plain(tip), confirm=_confirm(world, cd, tip))  # type: ignore[method-assign, arg-type]
    world.run(world.push("fix: loja", loja="v2"))
    world.deliver("dev")
    assert world.promotion("homolog").targets == {"loja"}
    assert cd.reads == 0


def test_rollback_is_smoked_only_after_the_confirmation(world: World, cd: Cd) -> None:
    merged = _merged_in_dev(world)
    cd.post("dev", merged, "success")
    world.run(merged)
    world.rollback("dev", "loja")
    back = world.merge(world.open("hermes/rollback-dev-")[0].number)
    world.smoked.clear()
    lines = world.run(back)
    assert any("DPL001 dev (loja)" in line for line in lines), lines
    assert world.smoked == []
    cd.post("dev", back, "success")
    world.run(back)
    assert world.smoked == ["loja@dev"]
