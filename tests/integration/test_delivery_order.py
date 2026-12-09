"""E6: push que falhou é retomado; execução antiga nunca regride nem substitui a mais nova."""

import copy
from collections.abc import Callable
from dataclasses import replace
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import pytest

from hermes.adapters.github import GitHubError
from hermes.services.catch_up import ABANDONED_AFTER, CatchUp, catch_up
from hermes.services.hotfix_pr import _targets
from hermes.services.planning import PlanPolicy, make_plan
from hermes.services.promote import promote
from tests.integration.delivery_world import TARGETS, World, new_world, overlay
from tests.integration.test_cli import git, write


@pytest.fixture
def world(tmp_path: Path) -> World:
    return new_world(tmp_path)


def _snapshot(world: World) -> dict[str, object]:
    return {
        p["head"]["ref"]: dict(world.hub.branches.get(p["head"]["ref"], {}))
        for p in world.hub.pulls
        if p["state"] == "open"
    }


# ---------------------------------------------------------------- retomada


def test_failed_push_is_resumed_by_the_next_one(world: World) -> None:
    world.push("fix: loja", loja="v2")  # a execução deste push morreu: nada rodou
    world.run(world.push("fix: web", web="v2"))
    world.merge(world.promotion("dev").number)
    assert world.deployed("dev")["loja"] == world.built("loja")
    assert world.deployed("dev")["web"] == world.built("web")


def test_plan_says_why_the_target_was_resumed(world: World) -> None:
    failed = world.push("fix: loja", loja="v2")
    plan = world.report(world.push("fix: web", web="v2")).plan
    found = {t.id: t for t in plan.targets}
    assert found["loja"].resumed
    assert "ainda não entregue em dev" in found["loja"].reasons[0]
    assert not found["web"].resumed
    assert not found["pix"].selected
    assert failed != world.tip


def test_a_promotion_merge_also_resumes_the_failed_push(world: World) -> None:
    world.run(world.push("fix: loja", loja="v2"))
    number = world.promotion("dev").number
    world.push("fix: web", web="v2")  # falhou
    world.deliver("dev", number)
    assert world.promotion("dev").targets == {"web"}
    assert world.promotion("homolog").targets == {"loja"}


def test_target_never_delivered_is_resumed(world: World) -> None:
    world.push("feat: novo", novo="v1")
    world.run(world.push("fix: web", web="v2"))
    assert world.promotion("dev").targets == {"novo", "web"}


def test_plan_does_not_resume_outside_a_publishing_push_or_in_a_frozen_environment(
    world: World,
) -> None:
    world.push("fix: loja", loja="v2")
    sha = world.push("fix: web", web="v2")
    base, today = world.repo.parents(sha)[0], date.today()
    plain = make_plan(world.repo, base, sha, today, PlanPolicy(trusted=True)).plan
    assert [t.id for t in plain.targets if t.selected] == ["web"]
    text = (world.root / "hermes.yml").read_text()
    frozen = text.replace("  ambientes:", "  entrega: {pausar: [dev]}\n  ambientes:")
    (world.root / "hermes.yml").write_text(frozen)
    world.push("chore: congela")
    sha = world.push("fix: pix", pix="v2")
    policy = PlanPolicy(trusted=True, resume=True)
    plan = make_plan(world.repo, world.repo.parents(sha)[0], sha, today, policy).plan
    assert [t.id for t in plan.targets if t.selected] == ["pix"]


def test_resumed_target_never_rides_a_hotfix_to_production(world: World) -> None:
    world.push("fix: loja", loja="v2")
    sha = world.push("fix: web", web="v2")
    report = world.report(sha)
    assert {a.target for a in report.artifacts} == {"loja", "web"}
    assert set(_targets(report, world.data(sha).state.tree, "prod")) == {"web"}  # type: ignore[union-attr]


# ---------------------------------------------------------------- ordem


def test_slow_run_of_an_older_push_does_not_touch_the_newer_promotion(world: World) -> None:
    old = world.push("fix: loja", loja="v2")
    new = world.push("fix: loja e web", loja="v3", web="v2")
    world.run(new)
    before = _snapshot(world)
    lines = world.run(old)
    assert _snapshot(world) == before
    assert any("de um commit mais novo" in line for line in lines)


def test_rerun_after_the_newer_promotion_merged_changes_nothing(world: World) -> None:
    old = world.push("fix: loja", loja="v2")
    new = world.push("fix: web", web="v2")
    world.run(new)
    world.merge(world.promotion("dev").number)
    deployed = world.deployed("dev")
    world.run(old)
    assert world.open("hermes/promover-dev-") == []
    assert world.deployed("dev") == deployed


def test_older_run_that_ends_first_delivers_only_what_is_still_current(world: World) -> None:
    old = world.push("fix: loja e web", loja="v2", web="v2")
    world.push("fix: web", web="v3")  # a execução deste ainda não terminou
    lines = world.run(old)
    found = world.promotion("dev")
    assert found.targets == {"loja"}
    assert any(line.startswith("⚠ web ficou de fora: o código mudou") for line in lines)
    world.run(world.tip)
    assert world.promotion("dev").targets == {"loja", "web"}


def test_older_run_never_redelivers_what_the_environment_already_has_newer(world: World) -> None:
    """Mesmo conteúdo reconstruído (cache perdido): o digest mais novo não volta atrás."""
    old = world.push("fix: loja", loja="v2")
    (world.root / "README.md").write_text("x")
    newer = world.push("docs: nota")
    report = world.report(newer)
    rebuilt = [
        a.model_copy(update={"digest": "sha256:" + "9" * 64}) if a.target == "loja" else a
        for a in report.artifacts
    ]
    data = replace(
        world.data(newer), report=SimpleNamespace(**{**vars(report), "artifacts": rebuilt})
    )
    world.sync()
    promote(world.prs, data.state.tree, data)  # type: ignore[union-attr,arg-type]
    world.merge(world.promotion("dev").number)
    lines = world.run(old)
    assert world.open("hermes/promover-dev-") == []
    assert any("que não é mais antigo" in line for line in lines)


def test_commit_outside_main_delivers_nothing(world: World) -> None:
    tip = world.tip
    git(world.root, "checkout", "-q", "-b", "outra", "HEAD~1")
    lost = world.push("fix: loja", loja="v9")
    git(world.root, "checkout", "-q", "main")
    lines = world.run(lost, tip)
    assert "não está no histórico" in lines[0]
    assert world.open("hermes/promover-dev-") == []


@pytest.mark.lento
def test_old_promotion_merge_does_not_open_the_next_step(world: World) -> None:
    world.run(world.push("fix: loja", loja="v2"))
    old = world.merge(world.promotion("dev").number)
    world.run(world.push("fix: web", web="v2"))
    world.merge(world.promotion("dev").number)
    lines = world.run(old)
    assert any("a próxima etapa é da execução dele" in line for line in lines)
    assert not world.open("hermes/promover-homolog-")


def test_branch_is_born_from_the_current_main(world: World) -> None:
    """A execução atrasada não escreve sobre a árvore velha: o PR nasce da ponta."""
    old = world.push("fix: loja", loja="v2")
    (world.root / "nota.md").write_text("x")
    world.push("docs: nota")
    world.run(old)
    assert "nota.md" in world.hub.branches[world.promotion("dev").branch]


# ---------------------------------------------------------------- concorrência e queda


def _build(world: World) -> str:
    world.run(world.push("fix: loja", loja="v2"))
    return world.push("fix: web", web="v2")


def _next_environment(world: World) -> str:
    world.run(world.push("fix: loja", loja="v2"))
    world.deliver("dev")
    world.run(world.push("fix: web", web="v2"))
    return world.merge(world.promotion("dev").number)


def _candidate(world: World) -> str:
    world.run(world.push("fix: loja", loja="v2"))
    world.deliver("dev")
    return world.merge(world.promotion("homolog").number)


def _production(world: World) -> str:
    return world.merge(world.open("hermes/candidata-prod-")[0].number)


def _rollback_with_open_promotion(world: World) -> str:
    world.run(world.push("fix: loja", loja="v2"))
    world.merge(world.promotion("dev").number)
    world.run(world.push("fix: web e pix", web="v2", pix="v2"))
    world.rollback("dev", "loja")
    return world.merge(world.open("hermes/rollback-dev-")[0].number)


def _promotion_with_open_rollback(world: World) -> str:
    world.run(world.push("fix: tudo", loja="v2", web="v2"))
    world.merge(world.promotion("dev").number)
    world.rollback("dev", "loja", "web")
    world.run(world.push("fix: web", web="v3"))
    return world.merge(world.promotion("dev").number)


def _open_targets(world: World) -> list[tuple[str, list[str]]]:
    return sorted(
        (p.branch, sorted(p.targets)) for p in world.open_any() if p.branch.startswith("hermes/")
    )


@pytest.mark.lento
@pytest.mark.parametrize(
    "scenario",
    [
        _build,
        _next_environment,
        _candidate,
        _production,
        _rollback_with_open_promotion,
        _promotion_with_open_rollback,
    ],
)
def test_crash_at_any_write_converges_on_rerun(
    world: World, scenario: Callable[[World], str]
) -> None:
    sha = scenario(world)
    saved = _save(world)
    world.run(sha)
    wanted, total = _open_targets(world), len(world.hub.writes) - len(saved["writes"])  # type: ignore[arg-type]
    assert total
    for step in range(1, total + 1):
        _restore(world, saved)
        world.hub.__dict__["fail_at"] = step
        try:
            world.run(sha)
        except GitHubError:
            world.hub.__dict__["fail_at"] = 0
            world.run(sha)
        world.hub.__dict__["fail_at"] = 0
        assert _open_targets(world) == wanted, f"queda na escrita {step}"


def test_auto_merge_is_asked_again_on_rerun(world: World) -> None:
    sha = _build(world)
    saved = _save(world)
    world.run(sha)
    _restore(world, saved)
    world.run(sha)
    world.hub.__dict__["writes"] = []
    world.run(sha)
    assert ("POST", "/graphql") in world.hub.writes


def _save(world: World) -> dict[str, object]:
    keep = {k: v for k, v in world.hub.__dict__.items() if k != "before_write"}
    return copy.deepcopy(keep)


def _restore(world: World, saved: dict[str, object]) -> None:
    world.hub.__dict__.update(copy.deepcopy(saved))
    world.hub.__dict__["writes"] = []


@pytest.mark.lento
@pytest.mark.parametrize("sees_the_newer_push", [True, False])
def test_two_runs_interleaved_at_any_write_end_with_one_complete_promotion(
    world: World, sees_the_newer_push: bool
) -> None:
    """A execução mais nova roda inteira no meio da mais antiga, em cada escrita dela (que pode ou
    não já ver o push mais novo)."""
    old = world.push("fix: loja", loja="v2")
    new = world.push("fix: web", web="v2")
    saved = _save(world)
    tip = new if sees_the_newer_push else old
    world.run(old, tip)
    total = len(world.hub.writes) - len(saved["writes"])  # type: ignore[arg-type]
    for step in range(1, total + 1):
        _restore(world, saved)
        world.hub.__dict__["before_write"] = _at(world, step, new)
        world.run(old, tip)
        world.hub.__dict__["before_write"] = None
        found = world.promotion("dev")
        assert found.targets == {"loja", "web"}, f"no meio da escrita {step}"
        assert found.commit == new[:7]


@pytest.mark.lento
def test_older_run_in_the_middle_of_the_newer_one_loses_nothing(world: World) -> None:
    old = world.push("fix: loja", loja="v2")
    new = world.push("fix: web", web="v2")
    saved = _save(world)
    world.run(new)
    total = len(world.hub.writes) - len(saved["writes"])  # type: ignore[arg-type]
    for step in range(1, total + 1):
        _restore(world, saved)
        world.hub.__dict__["before_write"] = _at(world, step, old)
        world.run(new)
        world.hub.__dict__["before_write"] = None
        found = world.promotion("dev")
        assert found.targets == {"loja", "web"}, f"no meio da escrita {step}"
        assert found.commit == new[:7]


def _at(world: World, step: int, sha: str):  # type: ignore[no-untyped-def]
    seen = [0]

    def hook(_method: str, _path: str) -> None:
        seen[0] += 1
        if seen[0] == step:
            world.hub.__dict__["before_write"] = None
            world.run(sha)

    return hook


@pytest.mark.lento
def test_on_demand_in_the_middle_of_the_chain_loses_nothing(world: World) -> None:
    """Promoção pedida (só web) enquanto a da cadeia ainda não abriu o PR dela."""
    for target in ("loja", "web"):
        world.run(world.push(f"fix: {target}", **{target: "v2"}))
        chain = world.merge(world.promotion("dev").number)
    world.push("fix: pix", pix="v2")
    world.dispatch("homolog", "web")
    assert world.promotion("homolog").targets == {"web"}
    world.run(chain)
    assert world.promotion("homolog").targets == {"loja", "web"}


# ---------------------------------------------------------------- etapa não terminada


def _merged_dev_without_run(world: World) -> str:
    world.run(world.push("fix: loja", loja="v2"))
    return world.merge(world.promotion("dev").number)


@pytest.mark.lento
def test_step_of_a_failed_run_is_done_by_the_next_one(world: World) -> None:
    failed = _merged_dev_without_run(world)
    world.hub.states[failed] = "failure"
    lines = world.run(world.push("fix: web", web="v2"))
    assert world.promotion("homolog").targets == {"loja"}
    assert "loja@dev" in world.smoked
    assert any(f"retomada de {failed[:7]}" in line for line in lines)


@pytest.mark.parametrize("state", ["success", "pending", None])
def test_step_of_a_run_that_ended_or_is_running_is_not_redone(
    world: World, state: str | None
) -> None:
    world.hub.states[_merged_dev_without_run(world)] = state
    world.run(world.push("fix: web", web="v2"))
    assert not world.open("hermes/promover-homolog-")


def test_step_is_redone_when_the_run_vanished(world: World) -> None:
    merged = _merged_dev_without_run(world)
    sha = world.push("fix: web", web="v2")
    data = world.data(sha)
    later = world.repo.commit_time(merged) + ABANDONED_AFTER + 1
    tree, hooks = data.state.tree, world.hooks(world.tip)  # type: ignore[union-attr]
    ask = CatchUp(lambda _: None, lambda: later)
    catch_up(world.prs, tree, data, hooks, ask)
    assert world.promotion("homolog").targets == {"loja"}


def test_step_rejected_by_someone_is_not_reopened(world: World) -> None:
    failed = _merged_dev_without_run(world)
    world.run(failed)
    number = world.promotion("homolog").number
    world.hub._pull(number)["state"] = "closed"
    world.hub.states[failed] = "failure"
    world.run(world.push("fix: web", web="v2"))
    assert not world.open("hermes/promover-homolog-")


def test_candidate_whose_run_failed_opens_production_later(world: World) -> None:
    [candidate] = world.open("hermes/candidata-prod-")
    failed = world.merge(candidate.number)
    world.hub.states[failed] = "error"
    world.run(world.push("fix: web", web="v2"))
    assert world.promotion("prod").targets == {"loja", "pix", "web"}
    assert overlay("loja", "prod") in world.promotion("prod").files


def test_release_whose_run_died_after_the_git_tag_is_finished_later(world: World) -> None:
    """A tag Git é o primeiro passo da liberação; sem o Release, a etapa não terminou."""
    [candidate] = world.open("hermes/candidata-prod-")
    world.run(world.merge(candidate.number))
    failed = world.merge(world.promotion("prod").number)
    world.hub.states[failed] = "failure"
    for target in TARGETS:
        git(world.root, "tag", f"{target}/v1.0.0", failed)
    write(world.root, "nota.md", "nota")
    sha = world.push("docs: nota")
    world.sync()
    done: list[int] = []
    data = world.data(sha)
    hooks = replace(
        world.hooks(world.tip),
        release=lambda _e, n: [str(done.append(n))],  # type: ignore[func-returns-value]
    )
    ask = CatchUp(lambda c: world.prs.check_state(c, "Hermes CI"))
    catch_up(world.prs, data.state.tree, data, hooks, ask)  # type: ignore[union-attr]
    assert done


def test_release_of_an_overtaken_production_is_not_tagged(world: World) -> None:
    """A produção mudou (rollback, por exemplo) antes de a execução atrasada liberar a versão."""
    [candidate] = world.open("hermes/candidata-prod-")
    world.run(world.merge(candidate.number))
    late = world.merge(world.promotion("prod").number)
    path = world.root / overlay("loja", "prod")
    path.write_text(path.read_text() + "namePrefix: a-\n")
    world.push("chore: loja em prod")
    done: list[int] = []
    data = world.data(late)
    hooks = replace(
        world.hooks(world.tip),
        release=lambda _e, n: [str(done.append(n))],  # type: ignore[func-returns-value]
    )
    world.sync()
    lines = promote(world.prs, data.state.tree, data, hooks)  # type: ignore[union-attr]
    assert done == []
    assert any("loja já mudou num commit mais novo" in line for line in lines)


def test_old_run_does_not_open_a_hotfix_after_production_changed(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    opened: list[str] = []
    monkeypatch.setattr("hermes.services.promote.open_hotfix", lambda *_: [str(opened.append("x"))])
    old = world.push("fix: loja", loja="v2")
    world.run(old)
    assert opened == ["x"]
    write(world.root, overlay("loja", "prod"), "images: []\n")
    world.push("hermes: hotfix 1 para prod (abc1234)")
    world.run(old)
    assert opened == ["x"]
