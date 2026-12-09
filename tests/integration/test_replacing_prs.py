"""E1: um PR novo nunca descarta targets do PR que substitui."""

from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from hermes.domain.overlay_images import ImageRef
from hermes.domain.release import Candidate
from hermes.services.promote import promote
from tests.integration.delivery_world import World, new_world, overlay


@pytest.fixture
def world(tmp_path: Path) -> World:
    return new_world(tmp_path)


def test_new_build_carries_the_targets_of_the_promotion_it_replaces(world: World) -> None:
    world.run(world.push("fix: loja", loja="v2"))
    old = world.promotion("dev")
    assert old.targets == {"loja"}
    lines = world.run(world.push("fix: web", web="v2"))
    new = world.promotion("dev")
    assert new.targets == {"loja", "web"}
    assert f"PR #{old.number} fechado (substituído)" in lines
    world.merge(new.number)
    assert world.deployed("dev")["loja"] == world.built("loja")
    assert world.deployed("dev")["web"] == world.built("web")


def test_digests_come_from_the_build_never_from_the_old_branch(world: World) -> None:
    world.run(world.push("fix: loja", loja="v2"))
    old = world.promotion("dev")
    files = world.hub.branches[old.branch]
    path = overlay("loja", "dev")
    files[path] = files[path].replace(world.built("loja"), "sha256:" + "e" * 64)
    world.run(world.push("fix: web", web="v2"))
    world.merge(world.promotion("dev").number)
    assert world.deployed("dev")["loja"] == world.built("loja")


def test_reverted_target_leaves_with_the_reason_written(world: World) -> None:
    world.run(world.push("fix: loja", loja="v2"))
    old = world.promotion("dev")
    lines = world.run(world.push("revert: loja", loja="v1", web="v2"))
    new = world.promotion("dev")
    assert new.targets == {"web"}
    assert any(line.startswith("⚠ loja ficou de fora:") for line in lines)
    assert "Fora deste PR" in world.body(new.number)
    assert "`loja`" in world.body(new.number)
    assert old.number != new.number


def test_promotion_whose_content_left_main_is_closed(world: World) -> None:
    world.run(world.push("fix: loja", loja="v2"))
    world.run(world.push("revert: loja", loja="v1"))
    assert world.open("hermes/promover-dev-") == []


def test_deleted_target_leaves_with_the_reason_written(world: World) -> None:
    world.run(world.push("fix: loja", loja="v2"))
    lines = world.run(world.push("chore: sem loja", loja=None, web="v2"))
    assert world.promotion("dev").targets == {"web"}
    assert any(line.startswith("⚠ loja ficou de fora:") for line in lines)


def test_open_promotion_with_the_same_change_is_kept(world: World) -> None:
    """Um push que não muda a entrega não recomeça o CI nem derruba aprovação."""
    world.run(world.push("fix: loja", loja="v2"))
    old = world.promotion("dev")
    (world.root / "docs").mkdir()
    (world.root / "docs" / "a.md").write_text("x")
    lines = world.run(world.push("docs: nota"))
    assert world.promotion("dev").number == old.number
    assert any("mantido" in line for line in lines)


def _two_waiting_for_homolog(world: World) -> None:
    for target in ("loja", "web"):
        world.run(world.push(f"fix: {target}", **{target: "v2"}))
        world.merge(world.promotion("dev").number)


def test_on_demand_target_keeps_the_targets_already_waiting(world: World) -> None:
    world.run(world.push("fix: loja", loja="v2"))
    world.deliver("dev")
    assert world.promotion("homolog").targets == {"loja"}
    world.run(world.push("fix: web", web="v2"))
    world.merge(world.promotion("dev").number)  # a execução deste merge não terminou
    world.dispatch("homolog", "web")
    assert world.promotion("homolog").targets == {"loja", "web"}


def test_on_demand_twice_on_the_same_commit_adds_up(world: World) -> None:
    _two_waiting_for_homolog(world)
    world.dispatch("homolog", "web")
    assert world.promotion("homolog").targets == {"web"}
    world.dispatch("homolog", "loja")
    assert world.promotion("homolog").targets == {"loja", "web"}


def _candidates(world: World) -> list[frozenset[str]]:
    return [p.targets for p in world.open("hermes/candidata-prod-")]


def test_candidate_on_demand_keeps_the_targets_of_the_open_one(world: World) -> None:
    [first] = _candidates(world)
    assert first == {"loja", "pix", "web"}
    (world.root / "README.md").write_text("x")
    world.push("docs: leia-me")
    world.dispatch("prod", "web")
    assert _candidates(world) == [frozenset({"loja", "pix", "web"})]


def test_candidate_on_demand_also_keeps_the_open_production(world: World) -> None:
    [candidate] = world.open("hermes/candidata-prod-")
    world.run(world.merge(candidate.number))
    assert world.promotion("prod").targets == {"loja", "pix", "web"}
    (world.root / "README.md").write_text("x")
    world.push("docs: leia-me")
    world.dispatch("prod", "web")
    assert _candidates(world) == [frozenset({"loja", "pix", "web"})]


def _narrow_candidate(world: World) -> int:
    """Candidata 2 só com ``web`` novo (a versão anterior à correção abria assim)."""
    from hermes.adapters.yaml_loader import dump_yaml  # noqa: PLC0415

    world.run(world.push("fix: web", web="v2"))
    world.deliver("dev")
    world.merge(world.promotion("homolog").number)
    digest = world.deployed("homolog")["web"]
    doc = Candidate(2, "homolog", "prod", world.tip, {"web": ImageRef("ghcr.io/acme/web", digest)})
    (world.root / "infra/releases/candidata-2.yaml").write_text(dump_yaml(doc.to_doc()))
    number = world.hub.add_pull("hermes/candidata-prod-0000000", title="candidata")["number"]
    sha = world.push("hermes: candidata 2 para prod")
    branch = "hermes/candidata-prod-0000000"
    world.hub.bases[branch] = {}
    world.hub.final[branch] = {"infra/releases/candidata-2.yaml": "x"}
    pr = world.hub._pull(number)
    pr.update(state="closed", merged=True, merged_at="x", merge_commit_sha=sha)
    world.hub.by_commit[sha] = [pr]
    return int(number)


@pytest.mark.lento
def test_production_carries_what_the_open_one_had_by_its_accepted_candidate(world: World) -> None:
    [candidate] = world.open("hermes/candidata-prod-")
    world.run(world.merge(candidate.number))
    old = world.promotion("prod")
    _narrow_candidate(world)
    world.run(world.tip)
    new = world.promotion("prod")
    assert new.number != old.number
    assert new.targets == {"loja", "pix", "web"}
    records = sorted(p for p in new.files if "aceite" in p)
    assert records == [
        "infra/releases/aceite-candidata-1.yaml",
        "infra/releases/aceite-candidata-2.yaml",
    ]


@pytest.mark.lento
def test_production_does_not_carry_without_a_valid_acceptance(world: World) -> None:
    [candidate] = world.open("hermes/candidata-prod-")
    world.run(world.merge(candidate.number))
    old = world.promotion("prod")
    record = "infra/releases/aceite-candidata-1.yaml"
    files = world.hub.branches[old.branch]
    files[record] = files[record].replace(f"pr: {candidate.number}", "pr: 1")
    _narrow_candidate(world)
    lines = world.run(world.tip)
    new = world.promotion("prod")
    assert new.targets == {"web"}
    assert "⚠ loja ficou de fora: não está em candidata aceita para prod" in lines
    assert "`loja`" in world.body(new.number)


def test_production_releases_every_candidate_it_carries(world: World) -> None:
    from hermes.domain.promotion import EnvSpec  # noqa: PLC0415
    from hermes.services.promote import _release  # noqa: PLC0415

    done: list[int] = []
    hooks = replace(world.hooks(world.tip), release=lambda _e, n: done.append(n) or [])  # type: ignore[func-returns-value]
    changed = [f"infra/releases/aceite-candidata-{n}.yaml" for n in (1, 2)]
    data = replace(world.data(world.tip), changed=changed)
    _release(data, hooks, EnvSpec("prod", "homolog", False, True, ()), frozenset())
    assert done == [1, 2]


def test_build_without_a_pending_target_of_the_open_promotion_changes_nothing(
    world: World,
) -> None:
    """Se o build não trouxe um target ainda pendente, ele não pode sumir: nada é substituído."""
    world.run(world.push("fix: loja", loja="v2"))
    old = world.promotion("dev")
    data = world.data(world.push("fix: web", web="v2"))
    kept = tuple(a for a in data.report.artifacts if a.target == "web")  # type: ignore[union-attr]
    report = SimpleNamespace(**{**vars(data.report), "artifacts": kept})
    world.sync()
    tree = data.state.tree  # type: ignore[union-attr]
    lines = promote(world.prs, tree, replace(data, report=report))  # type: ignore[arg-type]
    assert world.promotion("dev").number == old.number
    assert any("este build não trouxe loja" in line for line in lines)


def test_promotion_that_appears_during_the_run_is_carried_too(world: World) -> None:
    _two_waiting_for_homolog(world)
    branch = f"hermes/promover-homolog-{world.repo.parents(world.tip)[0][:7]}"
    path = overlay("loja", "homolog")

    def other_run(method: str, api: str) -> None:
        if method == "POST" and api.endswith("/pulls"):
            hub = world.hub
            hub.__dict__["before_write"] = None
            hub.branches[branch] = {**hub.main, path: hub.main[overlay("loja", "dev")]}
            hub.bases[branch] = dict(hub.main)
            hub.add_pull(branch, title="x")

    world.hub.__dict__["before_write"] = other_run
    world.dispatch("homolog", "web")
    assert world.promotion("homolog").targets == {"loja", "web"}


def test_production_does_not_carry_when_the_acceptance_was_withdrawn(world: World) -> None:
    [candidate] = world.open("hermes/candidata-prod-")
    world.run(world.merge(candidate.number))
    _narrow_candidate(world)
    world.hub.unapproved.add(candidate.number)
    world.run(world.tip)
    assert world.promotion("prod").targets == {"web"}


def test_old_candidate_does_not_replace_what_a_newer_one_takes(world: World) -> None:
    """A execução da candidata 1 atrasou e a 2 (só web) já está na main."""
    [candidate] = world.open("hermes/candidata-prod-")
    late = world.merge(candidate.number)
    _narrow_candidate(world)
    newest = world.tip
    world.run(newest)
    assert world.promotion("prod").targets == {"web"}
    world.run(late)
    found = world.promotion("prod")
    assert found.targets == {"loja", "pix", "web"}
    world.merge(found.number)
    assert world.deployed("prod")["web"] == world.deployed("homolog")["web"]


def test_old_candidate_alone_leaves_the_newer_target_out(world: World) -> None:
    [candidate] = world.open("hermes/candidata-prod-")
    late = world.merge(candidate.number)
    _narrow_candidate(world)  # a execução da candidata 2 ainda não rodou
    lines = world.run(late)
    assert any("web ficou de fora: há uma candidata mais nova" in line for line in lines)
    assert world.promotion("prod").targets == {"loja", "pix"}
    world.run(world.tip)
    found = world.promotion("prod")
    assert found.targets == {"loja", "pix", "web"}
    world.merge(found.number)
    assert world.deployed("prod")["web"] == world.deployed("homolog")["web"]


def test_older_production_never_brings_back_a_digest_a_newer_candidate_replaced(
    world: World,
) -> None:
    """A produção da candidata 1 ainda aberta tem ``web`` velho; a 2 já entrou em produção."""
    [candidate] = world.open("hermes/candidata-prod-")
    late = world.merge(candidate.number)
    world.run(late)
    old = world.promotion("prod")
    _narrow_candidate(world)
    world.sync()
    newest = world.deployed("homolog")["web"]
    path = world.root / overlay("web", "prod")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"images:\n- name: ghcr.io/acme/web\n  digest: {newest}\n")
    world.push("hermes: promover prod com a candidata 2 (abc1234)")
    assert "web" in old.targets
    world.run(late)
    wanted = world.promotion("prod")
    assert wanted.targets == {"loja", "pix"}


def test_open_promotion_edited_by_hand_is_not_kept(world: World) -> None:
    world.run(world.push("fix: loja", loja="v2"))
    old = world.promotion("dev")
    files, path = world.hub.branches[old.branch], overlay("loja", "dev")
    files[path] = files[path].replace(world.built("loja"), "sha256:" + "e" * 64)
    (world.root / "nota.md").write_text("x")
    world.run(world.push("docs: nota"))
    found = world.promotion("dev")
    assert found.number != old.number
    assert world.built("loja") in (found.files[path] or "")


def test_open_promotion_with_an_extra_file_is_not_kept(world: World) -> None:
    world.run(world.push("fix: loja", loja="v2"))
    old = world.promotion("dev")
    world.hub.branches[old.branch]["apps/backend/loja/extra.java"] = "x"
    (world.root / "nota.md").write_text("x")
    world.run(world.push("docs: nota"))
    found = world.promotion("dev")
    assert found.number != old.number
    assert "apps/backend/loja/extra.java" not in found.paths
