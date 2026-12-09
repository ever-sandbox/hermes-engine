"""Quem pediu a promoção continua sem poder aprová-la quando o PR é unido, completado ou refeito
(ADR 0028 e 0030)."""

import contextlib
import copy
from dataclasses import replace
from pathlib import Path

import pytest

from hermes.adapters.github import GitHubError
from tests.integration.delivery_world import World, new_world
from tests.integration.test_replacing_prs import _narrow_candidate, _two_waiting_for_homolog


@pytest.fixture
def world(tmp_path: Path) -> World:
    return new_world(tmp_path)


def _asked(world: World, family: str) -> set[str]:
    [pr] = world.open(family)
    return set(world.prs.requesters(pr.number))


HOMOLOG, CANDIDATE, PROD = (
    "hermes/promover-homolog-",
    "hermes/candidata-prod-",
    "hermes/promover-prod-",
)


def _note(world: World) -> None:
    (world.root / "nota.md").write_text(world.tip)
    world.push("docs: nota")


@pytest.mark.lento
def test_replacing_adds_up_everyone_who_asked(world: World) -> None:
    _two_waiting_for_homolog(world)
    world.dispatch("homolog", "loja", by="maria")
    _note(world)
    world.dispatch("homolog", "web", by="joao")
    assert _asked(world, HOMOLOG) == {"maria", "joao"}


@pytest.mark.lento
def test_the_chain_keeps_who_asked_for_the_pr_it_replaces(world: World) -> None:
    _two_waiting_for_homolog(world)
    world.dispatch("homolog", "loja", by="maria")
    world.run(world.push("fix: pix", pix="v2"))
    world.deliver("dev")
    assert world.promotion("homolog").targets == {"loja", "pix", "web"}
    assert _asked(world, HOMOLOG) == {"maria"}


def test_asking_again_on_the_same_commit_adds_the_second_person(world: World) -> None:
    """Nada a gravar nos arquivos: o rodapé entra mesmo assim."""
    _two_waiting_for_homolog(world)
    world.dispatch("homolog", by="maria")
    number = world.promotion("homolog").number
    world.dispatch("homolog", by="joao")
    assert world.promotion("homolog").number == number
    assert world.promotion("homolog").targets == {"loja", "web"}
    assert _asked(world, HOMOLOG) == {"maria", "joao"}


def test_asking_for_a_closed_pr_again_records_who_asks_now(world: World) -> None:
    """A branch do PR fechado sobrou com os arquivos: o pedido novo fica no commit."""
    _two_waiting_for_homolog(world)
    world.dispatch("homolog", by="maria")
    world.hub._pull(world.promotion("homolog").number)["state"] = "closed"
    world.dispatch("homolog", by="joao")
    assert _asked(world, HOMOLOG) == {"maria", "joao"}


@pytest.mark.lento
def test_open_pr_is_not_kept_if_it_would_hide_who_asked(world: World) -> None:
    _two_waiting_for_homolog(world)
    world.dispatch("homolog", by="maria")
    _note(world)
    world.dispatch("homolog", by="joao")
    assert _asked(world, HOMOLOG) == {"maria", "joao"}
    kept = world.promotion("homolog").number
    _note(world)
    world.dispatch("homolog", by="joao")
    assert world.promotion("homolog").number == kept


def test_candidate_keeps_who_asked_for_the_open_one_and_for_the_open_production(
    world: World,
) -> None:
    _note(world)
    world.dispatch("prod", "loja", by="maria")
    assert _asked(world, CANDIDATE) == {"maria"}
    [candidate] = world.open(CANDIDATE)
    world.run(world.merge(candidate.number))
    _note(world)
    world.dispatch("prod", "web", by="joao")
    assert _asked(world, CANDIDATE) == {"maria", "joao"}


@pytest.mark.lento
def test_production_keeps_who_asked_for_the_one_it_replaces(world: World) -> None:
    _note(world)
    world.dispatch("prod", by="maria")
    [candidate] = world.open(CANDIDATE)
    world.run(world.merge(candidate.number))
    _narrow_candidate(world)
    world.run(world.tip)
    assert "maria" in _asked(world, PROD)


def test_who_pushed_to_the_replaced_candidate_still_cannot_approve(world: World) -> None:
    [old] = world.open(CANDIDATE)
    world.hub.pushers[old.branch] = ["eva"]
    _note(world)
    world.dispatch("prod", by="maria")
    assert _asked(world, CANDIDATE) == {"maria", "eva"}


def test_unreadable_people_stop_the_replacement_of_a_candidate(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    [old] = world.open(CANDIDATE)

    def fail(_branch: str) -> None:
        raise GitHubError("indisponível")

    monkeypatch.setattr(world.hub.__class__, "_activity", lambda _self, b: fail(b))
    _note(world)
    with pytest.raises(GitHubError):
        world.dispatch("prod", by="maria")
    assert [p.number for p in world.open(CANDIDATE)] == [old.number]


@pytest.mark.lento
def test_rebuilt_promotion_and_rollback_keep_who_asked(world: World) -> None:
    world.run(world.push("fix: web", web="v2"))
    world.deliver("dev")
    world.deliver("homolog")
    world.run(world.push("fix: loja", loja="v2"))
    world.merge(world.promotion("dev").number)
    world.dispatch("homolog", by="maria")
    world.rollback("homolog", "web", by="joao")
    [back] = world.open("hermes/rollback-homolog-")
    assert _asked(world, "hermes/rollback-homolog-") == {"joao"}
    world.run(world.merge(back.number))
    assert _asked(world, HOMOLOG) == {"maria"}


@pytest.mark.lento
def test_trimmed_rollback_keeps_who_asked(world: World) -> None:
    world.run(world.push("fix: tudo", loja="v2", web="v2"))
    world.merge(world.promotion("dev").number)
    world.rollback("dev", "loja", "web", by="joao")
    world.run(world.push("fix: web", web="v3"))
    world.run(world.merge(world.promotion("dev").number))
    assert _asked(world, "hermes/rollback-dev-") == {"joao"}


def test_second_rollback_request_adds_the_second_person(world: World) -> None:
    world.run(world.push("fix: loja", loja="v2"))
    world.merge(world.promotion("dev").number)
    world.rollback("dev", "loja", by="maria")
    world.rollback("dev", "loja", by="joao")
    assert _asked(world, "hermes/rollback-dev-") == {"maria", "joao"}


@pytest.mark.lento
def test_crash_at_any_write_never_loses_who_asked(world: World) -> None:
    _two_waiting_for_homolog(world)
    world.dispatch("homolog", "loja", by="maria")
    _note(world)
    saved = copy.deepcopy(world.hub.__dict__)
    start = len(world.hub.writes)
    world.dispatch("homolog", "web", by="joao")
    total = len(world.hub.writes) - start
    for step in range(1, total + 1):
        world.hub.__dict__.update(copy.deepcopy(saved))
        world.hub.__dict__["fail_at"] = start + step
        with contextlib.suppress(GitHubError):  # revisão e limpeza da branch velha só avisam
            world.dispatch("homolog", "web", by="joao")
        world.hub.__dict__["fail_at"] = 0
        world.dispatch("homolog", "web", by="joao")
        assert _asked(world, HOMOLOG) == {"maria", "joao"}, f"queda na escrita {step}"
        assert world.promotion("homolog").targets == {"loja", "web"}


def test_rewritten_branch_cites_who_is_asking_now(world: World) -> None:
    _two_waiting_for_homolog(world)
    world.dispatch("homolog", by="maria")
    pr = world.promotion("homolog")
    prs = replace(world.prs, requested_by=("joao", "joao"))
    prs.rewrite_branch(pr.branch, world.tip, pr.files, "m\n\nPedido-por: maria")
    assert world.hub.commit_messages(pr.number) == ["m\n\nPedido-por: maria\n\nPedido-por: joao"]
