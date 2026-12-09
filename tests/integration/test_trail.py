"""Caminho até produção no PR de código (Fase C): o comentário acompanha cada etapa."""

from pathlib import Path

import pytest

from hermes.domain.branding import DEFAULT_BRAND
from hermes.services.promote import env_specs
from hermes.services.trail import TRAIL_MARKER, refresh_trails
from tests.integration.delivery_world import World, new_world
from tests.integration.test_cli import commit, write

PR = 7


@pytest.fixture
def world(tmp_path: Path) -> World:
    return new_world(tmp_path)


def _refresh(world: World) -> list[str]:
    return refresh_trails(world.prs, world.repo, world.tip, env_specs(world.config), DEFAULT_BRAND)


def _trail(world: World) -> str:
    [comment] = [c for c in world.hub.comments(PR) if TRAIL_MARKER in c["body"]]
    return str(comment["body"])


@pytest.mark.lento
def test_the_code_pr_shows_where_its_change_is_at_every_step(world: World) -> None:
    world.run(world.push(f"feat: loja nova (#{PR})", loja="v2"))
    _refresh(world)
    dev = world.promotion("dev").number
    body = _trail(world)
    assert "código ✅ → dev ⏳ → homolog ○ → candidata ○ → prod ○" in body
    assert f"o PR #{dev} entra sozinho" in body
    assert "| `loja` | — |" in body

    world.deliver("dev")
    _refresh(world)
    homolog = world.promotion("homolog").number
    body = _trail(world)
    assert "código ✅ → dev ✅ → homolog ⏳ → candidata ○ → prod ○" in body
    assert f"merge manual do PR #{homolog}" in body
    assert "| `loja` | 1.0.0 |" in body

    world.deliver("homolog")
    _refresh(world)
    [candidate] = world.open("hermes/candidata-prod-")
    assert "candidata ⏳" in _trail(world)
    assert f"aceite (UAT) no PR #{candidate.number}" in _trail(world)
    body = world.body(candidate.number)
    assert "**Caminho (etapa 4/5):**" in body
    assert "feche o PR para reprovar" in body

    world.run(world.merge(candidate.number))
    _refresh(world)
    production = world.promotion("prod").number
    assert "candidata ✅ → prod ⏳" in _trail(world)
    assert f"aprovação de produção no PR #{production}: @ana" in _trail(world)

    world.deliver("prod")
    _refresh(world)
    assert "prod ✅" in _trail(world)
    assert "Chegou à produção" in _trail(world)
    assert len(world.hub.comments(PR)) == 1  # um comentário só, atualizado


def test_a_push_that_moves_nothing_writes_nothing(world: World) -> None:
    world.run(world.push(f"feat: loja nova (#{PR})", loja="v2"))
    _refresh(world)
    world.push("fix: pix (#8)", pix="v2")
    before = len(world.hub.writes)
    lines = _refresh(world)
    assert all("#7" not in line for line in lines)
    assert all(f"/issues/{PR}/" not in path for _, path in world.hub.writes[before:])


def test_hermes_prs_and_commits_without_image_have_no_trail(world: World) -> None:
    write(world.root, "NOTAS.md", "notas")
    world.run(commit(world.root, "docs: notas (#9)"))  # nada com imagem muda
    assert _refresh(world) == []
    assert world.hub.comments(9) == []


def test_hermes_ambientes_shows_each_environment_and_who_must_act(
    world: World, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    from hermes.adapters.worktree import Worktree  # noqa: PLC0415
    from hermes.entrypoints.cli import main  # noqa: PLC0415
    from hermes.services.env_matrix import env_matrix, matrix_doc  # noqa: PLC0415

    world.run(world.push(f"feat: loja nova (#{PR})", loja="v2"))
    world.deliver("dev")
    homolog = world.promotion("homolog").number

    def families(prefix: str) -> int | None:
        found = world.prs.open_prs_with_prefix(prefix)
        return max((n for n, _ in found), default=None)

    matrix = env_matrix(Worktree(world.root), env_specs(world.config), families)
    doc = matrix_doc(matrix)
    assert doc["ambientes"] == ["dev", "homolog", "prod"]
    assert doc["alvos"]["loja"]["dev"]["versao"] == "1.0.0"
    [candidate] = world.open("hermes/candidata-prod-")  # do primeiro deploy do mundo de teste
    assert doc["esperando"] == [
        {
            "etapa": "homolog",
            "pr": homolog,
            "o_que": f"merge manual do PR #{homolog} (qualquer pessoa com acesso de escrita)",
        },
        {
            "etapa": "candidata para prod",
            "pr": candidate.number,
            "o_que": f"aceite (UAT) no PR #{candidate.number}: @ana",
        },
    ]
    # Sem token, a CLI mostra a matriz sem os PRs abertos.
    for name in ("GITHUB_TOKEN", "HERMES_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    assert main(["ambientes", "--repo", str(world.root)]) == 0
    out = capsys.readouterr().out
    assert "| Target | dev | homolog | prod |" in out
    assert "| `loja` | 1.0.0 · `" in out


@pytest.mark.parametrize(("failed", "mark"), [(True, "dev ❌"), (False, "dev ⚠️")])
def test_unconfirmed_deployment_shows_the_environment_without_the_change(
    world: World, failed: bool, mark: str
) -> None:
    from hermes.domain.deployments import NotDeployed  # noqa: PLC0415

    world.run(world.push(f"feat: loja nova (#{PR})", loja="v2"))
    merged = world.merge(world.promotion("dev").number)
    blocked = [NotDeployed("dev", merged, ("loja",), failed, "DPL001 dev (loja): ...")]
    lines = refresh_trails(
        world.prs, world.repo, world.tip, env_specs(world.config), DEFAULT_BRAND, blocked
    )
    body = _trail(world)
    assert f"código ✅ → {mark} → homolog ○ → candidata ○ → prod ○" in body
    assert "bloqueado em dev" in body
    assert "a promoção para homolog não abre" in body
    assert "Revert" in body
    assert "Chegou à produção" not in body
    assert any(f"PR #{PR}" in line and mark in line for line in lines)


def test_other_targets_and_older_changes_are_not_blocked(world: World) -> None:
    from hermes.domain.deployments import NotDeployed  # noqa: PLC0415

    world.run(world.push(f"feat: loja nova (#{PR})", loja="v2"))
    merged = world.merge(world.promotion("dev").number)
    blocked = [NotDeployed("dev", merged, ("pix",), True, "DPL001 dev (pix)")]
    refresh_trails(
        world.prs, world.repo, world.tip, env_specs(world.config), DEFAULT_BRAND, blocked
    )
    assert "dev ✅" in _trail(world)


def test_promoted_prs_are_the_code_prs_the_promotion_carried(world: World) -> None:
    from hermes.services.trail import promoted_prs  # noqa: PLC0415

    world.run(world.push(f"feat: loja nova (#{PR})", loja="v2"))
    merged = world.merge(world.promotion("dev").number)
    assert promoted_prs(world.repo, merged) == (PR,)
    assert promoted_prs(world.repo, world.repo.parents(merged)[0]) == ()
