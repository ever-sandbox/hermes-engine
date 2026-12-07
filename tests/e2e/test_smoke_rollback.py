"""Smoke reprovado -> rollback automático -> quarentena -> segundo rollback."""

import re

import pytest

from tests.e2e.lab.example import API, WEB, code
from tests.e2e.lab.workflow import Run
from tests.e2e.lab.world import World

pytestmark = pytest.mark.e2e


def _broken(world: World, version: str) -> tuple[str, Run]:
    """Versão que reprova no smoke de dev: (digest, execução do merge em dev)."""
    world.commit(f"feat(loja-api): {version}", code(API, version, health="quebrado"))
    digest = world.in_pr(world.number("hermes/promover-dev-"), "dev")[API]
    return digest, world.deliver(world.number("hermes/promover-dev-"))


def test_failed_smoke_rolls_back_and_the_digest_stays_out(world: World) -> None:
    good = world.deployed("dev")[API]
    bad, run = _broken(world, "v2")
    assert run.ok, run.log()
    assert "resposta sem 'ok'" in run.log("entrega")
    assert not world.open("hermes/promover-homolog-")

    number = world.number("hermes/rollback-dev-")
    assert world.in_pr(number, "dev") == {API: good}
    assert world.hub.pull(number)["auto_merge"]
    assert world.ci(number, "opened").ok
    back = world.push(world.enter(number))
    assert back.ok, back.log()
    assert "cadeia de promoção suspensa" in back.log("entrega")
    assert world.deployed("dev")[API] == good
    assert not world.open(), "rollback não abre promoção"

    listed = world.cli("quarentena")
    assert bad[:19] in listed

    # Alguém tenta trazer o digest rejeitado de volta à mão.
    overlay = f"infra/kubernetes/kustomize/{API}/overlays/dev/kustomization.yaml"
    text = world.hub.repo.read("refs/heads/main", overlay) or ""
    again = world.change("fix/volta", "fix: volta a v2", {overlay: text.replace(good, bad)})
    assert "QUA001" in world.rules(world.ci(again, "opened"))
    world.hub.close(again)

    # Outra versão ruim: o segundo rollback pula o digest em quarentena.
    worse, run = _broken(world, "v3")
    assert run.ok, run.log()
    number = world.number("hermes/rollback-dev-")
    assert world.in_pr(number, "dev") == {API: good}
    assert world.push(world.skip_queue(number)).ok
    assert world.deployed("dev")[API] == good
    listed = world.cli("quarentena")
    assert bad[:19] in listed and worse[:19] in listed


def test_quarantine_is_released_only_by_an_approved_pr(world: World) -> None:
    _broken(world, "v2")
    assert world.push(world.skip_queue(world.number("hermes/rollback-dev-"))).ok
    listed = world.cli("quarentena")
    match = re.search(r"num PR próprio, (\S+):\n((?:    .*\n)+)", listed)
    assert match is not None, listed
    path = match[1]
    body = "".join(line[4:] + "\n" for line in match[2].splitlines())
    body = re.sub(r"motivo:.*(\n +.*)*", "motivo: falha era do ambiente, não da imagem", body)
    number = world.change("chore/libera", "chore: libera quarentena", {path: body})
    assert world.rules(world.ci(number, "opened")) == {"QUA003"}
    world.hub.review(number, "bia")
    run = world.ci(number)
    assert run.ok, run.log("politica", "relatorio")
    world.skip_queue(number)
    assert "nenhum digest em quarentena" in world.cli("quarentena")


def test_manual_rollback_of_production_waits_for_approval(world: World) -> None:
    before = world.deployed("prod")[API]
    world.ship("fix(loja-api): v2", code(API, "v2"))
    world.to_production()
    assert world.deployed("prod")[API] != before
    run = world.dispatch(
        "hermes-rollback", "ana", ambiente="prod", motivo="erro em produção", target=API, digest=""
    )
    assert run.ok, run.log()
    number = world.number("hermes/rollback-prod-")
    assert world.in_pr(number, "prod") == {API: before}
    assert not world.hub.pull(number)["auto_merge"]
    assert "PRD001" in world.rules(world.ci(number, "opened"))
    world.hub.review(number, "bia")
    run = world.ci(number)
    assert run.ok, run.log("politica", "relatorio")
    assert world.push(world.skip_queue(number)).ok
    assert world.deployed("prod")[API] == before


def test_smoke_checks_only_what_the_promotion_changed(world: World) -> None:
    """A promoção só do API não testa o WEB; o status do merge é a prova do smoke."""
    world.commit("feat(loja-api): v2", code(API, "v2"))
    run = world.deliver(world.number("hermes/promover-dev-"))
    assert run.ok, run.log()
    smoke = world.report(run)["smoke"]
    assert {(s["target"], s["environment"]) for s in smoke} == {(API, "dev")}
    assert world.hub.state["statuses"][run.sha][-1]["description"] == "entrega concluída"


@pytest.mark.parametrize(
    ("asked", "back"), [("", {API}), ("*", {API, WEB})], ids=["ultima-promocao", "todos"]
)
def test_manual_rollback_without_target_is_the_last_promotion(
    world: World, asked: str, back: set[str]
) -> None:
    before = world.deployed("dev")
    world.commit("feat: v2", {**code(API, "v2"), **code(WEB, "v2")})
    assert world.deliver(world.number("hermes/promover-dev-")).ok
    middle = world.deployed("dev")
    world.commit("feat(loja-api): v3", code(API, "v3"))
    assert world.deliver(world.number("hermes/promover-dev-")).ok
    run = world.dispatch(
        "hermes-rollback", "ana", ambiente="dev", motivo="voltar", target=asked, digest=""
    )
    assert run.ok, run.log()
    found = world.in_pr(world.number("hermes/rollback-dev-"), "dev")
    assert set(found) == back
    assert found[API] == middle[API]
    if WEB in back:
        assert found[WEB] == before[WEB]
