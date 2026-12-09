"""E2: digest rejeitado por rollback não volta em silêncio."""

from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from hermes.domain.findings import ExitCode
from hermes.domain.quarantine import Rejected
from hermes.services.promote import PromoteInput, SmokeUnavailableError, promote
from hermes.services.quarantine import load_quarantine
from hermes.services.rollback import ALL_TARGETS, RollbackRequest, rollback_problem
from hermes.services.smoke import SmokeResult
from tests.integration.delivery_world import World, new_world, overlay
from tests.integration.test_cli import commit, git, write


@pytest.fixture
def world(tmp_path: Path) -> World:
    return new_world(tmp_path)


def _promoted(world: World, text: str, target: str = "loja") -> str:
    """Leva uma versão de ``target`` até dev; devolve o digest."""
    world.run(world.push(f"fix: {target} {text}", **{target: text}))
    world.merge(world.promotion("dev").number)
    return world.deployed("dev")[target]


def _rolled_back(world: World, env: str = "dev", *targets: str) -> str:
    world.rollback(env, *(targets or ("loja",)))
    [pr] = world.open(f"hermes/rollback-{env}-")
    return world.merge(pr.number)


def _active(world: World) -> list[Rejected]:
    return list(load_quarantine(world.repo, world.tip).active)


# ---------------------------------------------------------------- registro


def test_rollback_puts_the_digest_in_quarantine_with_its_build(world: World) -> None:
    bad = _promoted(world, "v2")
    sha = _rolled_back(world)
    [found] = _active(world)
    assert (found.target, found.env, found.digest, found.rollback) == ("loja", "dev", bad, sha)
    assert found.built is not None


def test_promotion_back_to_an_old_digest_is_not_a_rollback(world: World) -> None:
    """Revert de código: com o cache, dev volta a um digest antigo por uma promoção."""
    _promoted(world, "v2")
    _promoted(world, "v1")
    assert _active(world) == []


def test_hand_made_return_to_an_old_digest_is_a_rollback(world: World) -> None:
    path = world.root / overlay("loja", "dev")
    good = path.read_text()
    bad = _promoted(world, "v2")
    path.write_text(good)
    commit(world.root, "chore: volta loja à mão")
    assert [r.digest for r in _active(world)] == [bad]


def test_forged_rollback_title_with_a_new_digest_quarantines_nothing(world: World) -> None:
    path = world.root / overlay("loja", "dev")
    text = path.read_text().replace(world.deployed("dev")["loja"], "sha256:" + "a" * 64)
    path.write_text(text)
    commit(world.root, "hermes: rollback dev (abc1234)")
    assert _active(world) == []


def test_removing_and_restoring_the_overlay_does_not_clear_the_quarantine(world: World) -> None:
    bad = _promoted(world, "v2")
    _rolled_back(world)
    path = world.root / overlay("loja", "dev")
    good = path.read_text()
    path.unlink()
    commit(world.root, "chore: tira o overlay")
    path.write_text(good)
    commit(world.root, "chore: devolve o overlay")
    assert [r.digest for r in _active(world)] == [bad]


@pytest.mark.lento
def test_quarantine_survives_a_long_history(world: World) -> None:
    bad = _promoted(world, "v2")
    _rolled_back(world)
    for n in range(30):
        (world.root / overlay("loja", "dev")).write_text(
            f"images:\n- name: ghcr.io/acme/loja\n  digest: sha256:{n:064x}\n"
        )
        commit(world.root, f"hermes: promover dev ({n:07x})")
    assert bad in {r.digest for r in _active(world)}


def test_shallow_clone_is_refused(world: World, tmp_path: Path) -> None:
    from hermes.adapters.git import GitError, GitRepo  # noqa: PLC0415

    shallow = tmp_path / "raso"
    git(world.root, "clone", "-q", "--depth", "1", f"file://{world.root}", str(shallow))
    with pytest.raises(GitError, match="raso"):
        load_quarantine(GitRepo(shallow), "HEAD")


# ---------------------------------------------------------------- rollback


@pytest.mark.lento
def test_second_rollback_does_not_return_to_the_rejected_digest(world: World) -> None:
    first = world.deployed("dev")["loja"]
    good = _promoted(world, "v2")
    _promoted(world, "v3")
    _rolled_back(world)
    assert world.deployed("dev")["loja"] == good
    _rolled_back(world)
    assert world.deployed("dev")["loja"] == first
    assert world.rollback("dev", "loja") == [
        "rollback de dev: nenhum digest anterior não rejeitado no histórico"
    ]


def test_rollback_of_one_target_leaves_the_others(world: World) -> None:
    _promoted(world, "v2")
    web = _promoted(world, "v2", "web")
    _rolled_back(world, "dev", "loja")
    assert world.deployed("dev")["web"] == web


def test_rollback_says_which_target_has_nowhere_to_go(world: World) -> None:
    _promoted(world, "v2")
    lines = world.rollback("dev", ALL_TARGETS)
    assert "⚠ web: sem digest anterior não rejeitado para voltar" in lines


def test_rollback_to_a_chosen_digest(world: World) -> None:
    first = world.deployed("dev")["loja"]
    _promoted(world, "v2")
    _promoted(world, "v3")
    world.rollback("dev", "loja", digest=first)
    world.merge(world.open("hermes/rollback-dev-")[0].number)
    assert world.deployed("dev")["loja"] == first


def _problem(world: World, digest: str | None, *targets: str) -> str:
    from hermes.services.promote import env_specs  # noqa: PLC0415

    env = env_specs(world.config)[0]
    found = load_quarantine(world.repo, world.tip)
    req = RollbackRequest(env, targets, "x", world.tip, "main", quarantine=found, digest=digest)
    return rollback_problem(world.repo, world.tip, req) or ""


def test_chosen_digest_is_checked(world: World) -> None:
    bad = _promoted(world, "v2")
    _rolled_back(world)
    now = world.deployed("dev")["loja"]
    assert "quarentena" in _problem(world, bad, "loja")
    assert "já está neste digest" in _problem(world, now, "loja")
    assert "nunca usou" in _problem(world, "sha256:" + "c" * 64, "loja")
    assert "valor completo" in _problem(world, "sha256:abc", "loja")
    assert "exatamente um" in _problem(world, now, "loja", "web")
    assert "exatamente um" in _problem(world, now)
    assert "sem overlay em dev" in _problem(world, None, "nada")
    assert _problem(world, None, "loja") == ""


# ---------------------------------------------------------------- promoção


def test_next_build_does_not_bring_the_rejected_digest_back(world: World) -> None:
    _promoted(world, "v2")
    _rolled_back(world)
    plan = world.report(world.push("fix: web", web="v2")).plan
    assert [t.id for t in plan.targets if t.selected] == ["web"]  # conteúdo rejeitado
    (world.root / "hermes.yml").write_text((world.root / "hermes.yml").read_text() + "# x\n")
    lines = world.run(world.push("chore: tudo"))  # seleciona todos, inclusive o rejeitado
    assert world.promotion("dev").targets == {"web"}
    assert any("loja ficou de fora" in line and "quarentena" in line for line in lines)
    assert "quarentena" in world.body(world.promotion("dev").number)


def test_a_corrected_build_is_delivered(world: World) -> None:
    _promoted(world, "v2")
    _rolled_back(world)
    world.run(world.push("fix: loja de verdade", loja="v3"))
    assert world.promotion("dev").targets == {"loja"}


def _rejected_in_prod(world: World) -> str:
    [candidate] = world.open("hermes/candidata-prod-")
    world.run(world.merge(candidate.number))
    world.run(world.merge(world.promotion("prod").number))
    world.run(world.push("fix: loja", loja="v2"))
    world.deliver("dev")
    world.deliver("homolog")
    [candidate] = world.open("hermes/candidata-prod-")
    world.run(world.merge(candidate.number))
    world.run(world.merge(world.promotion("prod").number))
    bad = world.deployed("prod")["loja"]
    _rolled_back(world, "prod")
    return bad


@pytest.mark.lento
def test_candidate_leaves_the_rejected_digest_out(world: World) -> None:
    bad = _rejected_in_prod(world)
    assert world.deployed("homolog")["loja"] == bad
    result = world.dispatch("prod")
    assert result.code is ExitCode.BLOCKED_BY_POLICY
    assert any("quarentena" in line for line in result.lines)
    world.run(world.push("fix: web", web="v2"))
    world.deliver("dev")
    world.deliver("homolog")
    [candidate] = world.open("hermes/candidata-prod-")
    assert candidate.targets == {"web"}
    assert "quarentena" in world.body(candidate.number)


def test_accepted_candidate_does_not_take_a_digest_rejected_meanwhile(world: World) -> None:
    from hermes.domain.quarantine import Quarantine  # noqa: PLC0415

    [candidate] = world.open("hermes/candidata-prod-")
    sha = world.merge(candidate.number)
    digest = world.deployed("homolog")["loja"]
    data = world.data(sha)
    quarantine = Quarantine((Rejected("loja", "prod", digest, "f" * 40),))
    promote(world.prs, data.state.tree, replace(data, quarantine=quarantine))  # type: ignore[union-attr]
    assert world.promotion("prod").targets == {"pix", "web"}


@pytest.mark.lento
def test_on_demand_refuses_the_rejected_target_and_says_so(world: World) -> None:
    _rejected_in_prod(world)
    result = world.dispatch("prod", "loja")
    assert result.code is ExitCode.BLOCKED_BY_POLICY
    assert not world.open("hermes/candidata-prod-")


# ---------------------------------------------------------------- merge do rollback


def test_merge_of_rollback_is_smoked_and_never_cascades(world: World) -> None:
    good = world.deployed("dev")["loja"]
    _promoted(world, "v2")
    sha = _rolled_back(world)
    world.smoked.clear()
    world.broken = {good}
    lines = world.run(sha)
    assert world.smoked == ["loja@dev"]
    assert any("a versão restaurada de loja também falhou" in line for line in lines)
    assert not world.open("hermes/rollback-dev-")


def test_smoke_after_rollback_without_infrastructure_fails_the_job(world: World) -> None:
    _promoted(world, "v2")
    sha = _rolled_back(world)
    data = world.data(sha)
    hooks = replace(
        world.hooks(world.tip),
        smoke=lambda _e, d: [SmokeResult(t, False, "x", infra=True) for t in d],
    )
    with pytest.raises(SmokeUnavailableError):
        promote(world.prs, data.state.tree, data, hooks)  # type: ignore[union-attr]


def test_open_promotion_is_rebuilt_without_the_rejected_digest(world: World) -> None:
    """Rollback em dev com uma promoção aberta que traz o digest rejeitado e outro target."""
    first = dict(world.hub.main)
    bad = _promoted(world, "v2")
    world.run(world.push("fix: web", web="v2"))
    found = world.promotion("dev")
    path = overlay("loja", "dev")
    branch = world.hub.branches[found.branch]
    branch[path] = world.hub.main[path]
    world.hub.bases[found.branch][path] = first[path]
    sha = _rolled_back(world)
    lines = world.run(sha)
    assert world.promotion("dev").targets == {"web"}
    assert any("loja saiu" in line and "quarentena" in line for line in lines)
    assert bad not in world.hub.branches[world.promotion("dev").branch][path]


def test_open_promotion_with_old_content_is_closed_after_the_rollback(world: World) -> None:
    _promoted(world, "v2")
    world.run(world.push("fix: web", web="v2"))
    world.push("fix: web", web="v3")  # execução ainda não rodou
    lines = world.run(_rolled_back(world))
    assert any("web saiu" in line for line in lines)
    assert all(p.targets == {"web"} for p in world.open("hermes/promover-dev-"))


def test_promotion_trims_only_the_rollback_of_the_same_target(world: World) -> None:
    _promoted(world, "v2")
    _promoted(world, "v2", "web")
    world.rollback("dev", "loja", "web")
    world.run(world.push("fix: web", web="v3"))
    lines = world.run(world.merge(world.promotion("dev").number))
    [left] = world.open("hermes/rollback-dev-")
    assert left.targets == {"loja"}
    assert any("refeito sem web" in line for line in lines)


def test_unreadable_release_frees_nothing(world: World) -> None:
    _promoted(world, "v2")
    _rolled_back(world)
    write(world.root, ".hermes/quarentena/a.yml", "ambiente: [")
    commit(world.root, "chore: estraga")
    assert len(_active(world)) == 1


@pytest.mark.lento
def test_open_promotion_drops_the_digest_the_source_no_longer_has(world: World) -> None:
    """Rollback em homolog com uma promoção aberta de um digest que dev já trocou."""
    world.run(world.push("fix: web", web="v2"))
    world.deliver("dev")
    world.deliver("homolog")
    world.run(world.push("fix: loja e pix", loja="v2", pix="v2"))
    world.deliver("dev")
    assert world.promotion("homolog").targets == {"loja", "pix"}
    _promoted(world, "v3")  # dev trocou loja; a execução desse merge não rodou
    sha = _rolled_back(world, "homolog", "web")
    lines = world.run(sha)
    assert any("loja saiu: dev não está mais com este digest" in line for line in lines)
    assert world.promotion("homolog").targets == {"pix"}


@pytest.mark.lento
def test_promotion_of_another_target_does_not_touch_the_open_rollback(world: World) -> None:
    _promoted(world, "v2")
    world.rollback("dev", "loja")
    [before] = world.open("hermes/rollback-dev-")
    writes = world.hub.commits[before.branch]
    world.run(world.push("fix: web", web="v2"))
    world.run(world.merge(world.promotion("dev").number))
    [after] = world.open("hermes/rollback-dev-")
    assert after.number == before.number
    assert after.targets == {"loja"}
    assert world.hub.commits[after.branch] == writes
    assert not any("refeito" in line for line in world.run(world.tip))


def test_digest_that_returned_before_this_rule_existed_is_not_rejected(world: World) -> None:
    """Repositório atualizado: o digest rejeitado já voltou pela versão anterior do engine."""
    path = world.root / overlay("loja", "dev")
    _promoted(world, "v2")
    bad = path.read_text()
    _rolled_back(world)
    path.write_text(bad)
    commit(world.root, "hermes: promover dev (abc1234)")
    assert _active(world) == []


# ---------------------------------------------------------------- mesmo conteúdo reconstruído


def _rebuilt(world: World, sha: str, target: str, digest: str) -> PromoteInput:
    """Build do commit em que o cache não serviu: mesmo conteúdo, outro digest."""
    data = world.data(sha)
    artifacts = tuple(
        a.model_copy(update={"digest": digest}) if a.target == target else a
        for a in data.report.artifacts  # type: ignore[union-attr]
    )
    report = SimpleNamespace(**{**vars(data.report), "artifacts": artifacts})
    return replace(data, report=report)  # type: ignore[arg-type]


def test_rebuilt_image_of_the_rejected_content_stays_out(world: World) -> None:
    _promoted(world, "v2")
    _rolled_back(world)
    (world.root / "hermes.yml").write_text((world.root / "hermes.yml").read_text() + "# x\n")
    data = _rebuilt(world, world.push("chore: tudo"), "loja", "sha256:" + "7" * 64)
    world.sync()
    lines = promote(world.prs, data.state.tree, data)  # type: ignore[union-attr]
    assert any("loja ficou de fora" in line and "quarentena" in line for line in lines)
    assert not world.open("hermes/promover-dev-")


def test_rollback_between_two_builds_of_the_same_code_rejects_only_the_digest(
    world: World,
) -> None:
    """O problema era da imagem (base, reconstrução): o código pode ser entregue de novo."""
    (world.root / "hermes.yml").write_text((world.root / "hermes.yml").read_text() + "# x\n")
    data = _rebuilt(world, world.push("chore: tudo"), "loja", "sha256:" + "7" * 64)
    world.sync()
    promote(world.prs, data.state.tree, data)  # type: ignore[union-attr]
    world.merge(world.promotion("dev").number)
    _rolled_back(world)
    [found] = _active(world)
    assert found.digest == "sha256:" + "7" * 64
    assert found.content_hash is None
