"""Job que morre no meio (SIGKILL) em cada etapa, e o que acontece depois."""

from collections.abc import Callable

import pytest

from tests.e2e.lab.example import API, PATHS, WEB, code
from tests.e2e.lab.workflow import Kill, Run
from tests.e2e.lab.world import World

pytestmark = pytest.mark.e2e

PULLS = r"POST /repos/acme/loja/pulls$"
REFS = r"POST /repos/acme/loja/git/refs$"
Death = Callable[[World], Kill]


def _tag(target: str, want: Callable[[str], bool]) -> Callable[[World], Callable[[], bool]]:
    def when(world: World) -> Callable[[], bool]:
        before = world.tags(target)
        return lambda: any(want(t) for t in world.tags(target) - before)

    return when


def _published(world: World) -> Kill:
    """O build já publicou a primeira imagem, mas não a segunda."""
    return Kill("build", _tag(API, lambda t: t.startswith("hash-"))(world))


def _signed(world: World) -> Kill:
    """Alguma assinatura já está no registry."""
    seen = [_tag(t, lambda t: t.endswith(".sig"))(world) for t in PATHS]
    return Kill("assinar", lambda: any(found() for found in seen))


BUILD: dict[str, Death] = {
    "politica-no-inicio": lambda w: Kill("politica", lambda: True),
    "testes-no-inicio": lambda w: Kill("testes", lambda: True),
    "build-no-inicio": lambda w: Kill("build", lambda: True),
    "build-entre-imagens": _published,
    "relatorio-no-inicio": lambda w: Kill("relatorio", lambda: True),
    "assinar-no-inicio": lambda w: Kill("assinar", lambda: True),
    "assinar-entre-imagens": _signed,
    "entrega-no-inicio": lambda w: Kill("entrega", lambda: True),
    "entrega-antes-da-branch": lambda w: w.die_at("entrega", REFS),
    "entrega-depois-da-branch": lambda w: w.die_at("entrega", REFS, after=True),
    "entrega-antes-do-PR": lambda w: w.die_at("entrega", PULLS),
    "entrega-depois-do-PR": lambda w: w.die_at("entrega", PULLS, after=True),
    "entrega-no-auto-merge": lambda w: w.die_at("entrega", "POST /graphql"),
    "entrega-no-status": lambda w: w.die_at("hermes-ci", "POST .*/statuses/"),
}


@pytest.mark.parametrize("death", BUILD.values(), ids=BUILD.keys())
def test_build_push_dies_and_is_rerun(world: World, death: Death) -> None:
    sha = world.commit("feat: v2", {**code(API, "v2"), **code(WEB, "v2")}, run=False)
    run = world.pushed(sha)
    world.execute(run, death(world))
    assert not run.ok, run.results
    world.rerun_failed(run)
    assert run.ok, run.log()
    assert world.hub.check(sha) == "success"
    number = world.number("hermes/promover-dev-")
    built = {a["target"]: a["digest"] for a in world.report(run)["artifacts"]}
    assert world.in_pr(number, "dev") == built and set(built) == set(PATHS)
    assert world.hub.pull(number)["auto_merge"]
    assert world.deliver(number).ok
    assert world.deployed("dev") == built


def _rerun(world: World, number: int, death: Death, approver: str = "") -> Run:
    """Entra o PR, a execução do merge morre e é reexecutada."""
    if approver:
        world.hub.review(number, approver)
    run = world.pushed(world.skip_queue(number))
    world.execute(run, death(world))
    assert run.results["entrega"] == "failure", run.results
    world.rerun_failed(run)
    assert run.ok, run.log()
    return run


LATER = {
    "antes": (
        lambda w: w.die_at("entrega", PULLS),
        lambda w: w.die_at("entrega", r"POST .*/releases$"),
    ),
    "depois": (
        lambda w: w.die_at("entrega", PULLS, after=True),
        lambda w: w.die_at("entrega", REFS, after=True),
    ),
}


@pytest.mark.parametrize("moment", LATER)
def test_every_later_stage_dies_once_and_the_delivery_ends(world: World, moment: str) -> None:
    opening, releasing = LATER[moment]
    world.commit("feat(loja-api): v2", code(API, "v2"))
    _rerun(world, world.number("hermes/promover-dev-"), opening)
    _rerun(world, world.number("hermes/promover-homolog-"), opening)
    _rerun(world, world.number("hermes/candidata-prod-"), opening, "caio")
    wanted = world.deployed("homolog")[API]
    assert world.digest(API, "v0.2.0-rc.2") == wanted
    _rerun(world, world.number("hermes/promover-prod-"), releasing, "bia")
    assert world.deployed("prod")[API] == wanted
    assert world.git_tags() >= {"loja-api/v0.2.0"}
    assert world.digest(API, "v0.2.0") == wanted
    released = [r["tag_name"] for r in world.hub.state["releases"]]
    assert released.count("loja-api/v0.2.0") == 1
    assert not world.open()


@pytest.mark.parametrize("stage", ["dev", "homolog", "candidata", "prod"])
def test_dead_stage_is_resumed_by_the_next_push(world: World, stage: str) -> None:
    """Ninguém reexecuta: a execução seguinte, de outro assunto, termina a etapa."""
    steps = [("dev", ""), ("homolog", ""), ("candidata", "caio"), ("prod", "bia")]
    prefix = {"candidata": "hermes/candidata-prod-"}
    world.commit("feat(loja-api): v2", code(API, "v2"))
    for name, approver in steps:
        number = world.number(prefix.get(name, f"hermes/promover-{name}-"))
        if name != stage:
            assert world.deliver(number, approver or None).ok
            continue
        if approver:
            world.hub.review(number, approver)
        pattern = r"POST .*/releases$" if name == "prod" else REFS
        dead = world.push(world.skip_queue(number), world.die_at("entrega", pattern))
        assert dead.results["entrega"] == "failure"
        break
    run = world.push(world.commit("docs: nota", {"README.md": "# nota\n"}, run=False))
    assert run.ok, run.log()
    assert "retomada de" in run.log("entrega")
    following = {"dev": "promover-homolog-", "homolog": "candidata-prod-"}
    following |= {"candidata": "promover-prod-"}
    if stage == "prod":
        assert [r["tag_name"] for r in world.hub.state["releases"]].count("loja-api/v0.2.0") == 1
    else:
        assert world.number(f"hermes/{following[stage]}")


def test_dead_rollback_is_finished_by_the_rerun(world: World) -> None:
    good = world.deployed("dev")[API]
    world.commit("feat(loja-api): ruim", code(API, "v2", health="quebrado"))
    _rerun(world, world.number("hermes/promover-dev-"), lambda w: w.die_at("entrega", PULLS))
    number = world.number("hermes/rollback-dev-")
    assert world.in_pr(number, "dev") == {API: good}
    assert world.hub.pull(number)["auto_merge"]


_NO_AUTO_MERGE = pytest.mark.xfail(
    strict=True,
    reason=(
        "Defeito: a retomada (catch_up._done) dá a etapa por feita quando o PR de rollback existe, "
        "mesmo sem auto-merge. Se o job morre entre abrir o PR e ligar o auto-merge e ninguém o "
        "reexecuta, o rollback do ambiente automático fica parado até alguém mergear à mão. "
        "Corrigir exige ler o estado do auto-merge do PR e religá-lo na retomada."
    ),
)


@pytest.mark.parametrize("kind", ["promocao", pytest.param("rollback", marks=_NO_AUTO_MERGE)])
def test_pr_left_without_auto_merge_is_resumed_by_the_next_push(world: World, kind: str) -> None:
    """O job morre entre abrir o PR e ligar o auto-merge, e ninguém o reexecuta."""
    health = "quebrado" if kind == "rollback" else "ok"
    sha = world.commit("feat(loja-api): v2", code(API, "v2", health=health), run=False)
    run = world.pushed(sha)
    if kind == "rollback":
        assert world.execute(run).ok
        run = world.pushed(world.skip_queue(world.number("hermes/promover-dev-")))
    world.execute(run, world.die_at("entrega", "POST /graphql"))
    assert run.results["entrega"] == "failure"
    prefix = "hermes/rollback-dev-" if kind == "rollback" else "hermes/promover-dev-"
    number = world.number(prefix)
    assert not world.hub.pull(number)["auto_merge"]
    following = world.push(world.commit("docs: nota", {"README.md": "# nota\n"}, run=False))
    assert following.ok, following.log()
    assert world.hub.pull(world.number(prefix))["auto_merge"], following.log("entrega")
