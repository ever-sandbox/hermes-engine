"""REL003: versão já liberada com outro conteúdo é avisada na candidata e na produção.

A imagem de um target muda (novo commit, novo digest) sem subir a versão (só ``chore:``). A tag
``<alvo>/vX.Y.Z`` já existe em outro commit: depois de produção a liberação é uma reconstrução
``vX.Y.Z+build.<N>``. Quem aceita a candidata e quem aprova a produção ficam sabendo antes do
merge.
"""

from pathlib import Path
from typing import Any

import pytest

from hermes.adapters.github import GitHubError
from hermes.domain.findings import Severity
from hermes.services.release_policy import ReleaseCheck, release_findings
from tests.integration.delivery_world import TARGETS, World, new_world
from tests.integration.test_cli import git

NOTICE = (
    "vai para produção como reconstrução 1.0.0+build.2 (tag loja/v1.0.0+build.2 e Release "
    "próprio): a versão 1.0.0 já foi liberada com outro conteúdo"
)


@pytest.fixture
def world(tmp_path: Path) -> World:
    found = new_world(tmp_path)
    first = git(found.root, "rev-list", "--max-parents=0", "HEAD")
    found.hub.__dict__["tags"] = {f"{t}/v1.0.0": first for t in TARGETS}
    return found


def _rebuild_loja(world: World) -> None:
    """Só ``chore:``: digest novo de loja, mesma versão 1.0.0."""
    world.run(world.push("chore: loja", loja="v2"))
    world.deliver("dev")
    world.deliver("homolog")


def _rel003(world: World, number: int) -> list[str]:
    """REL003 que o CI do PR ``number`` registra."""
    branch = world.hub._pull(number)["head"]["ref"]
    head, base = world.hub.branches[branch], world.hub.bases[branch]
    check = ReleaseCheck(
        config=world.config,
        pr_number=number,
        changed=[p for p in {*head, *base} if head.get(p) != base.get(p)],
        base_files=frozenset(base),
        head_files=frozenset(head),
        read_base=base.get,
        read_head=head.get,
        tags=world.tags,
    )
    found = [f for f in release_findings(world.prs, check) if f.rule_id == "REL003"]
    assert all(f.severity is Severity.WARN and not f.waivable for f in found)
    return [f"{f.location}: {f.message}" for f in found]


def test_candidate_and_production_warn_about_a_version_released_with_other_content(
    world: World,
) -> None:
    _rebuild_loja(world)
    [candidate] = world.open("hermes/candidata-prod-")
    body = world.body(candidate.number)
    assert f"loja {NOTICE}" in body
    assert "tag loja/v1.0.0 em outro commit" in body
    assert "fix: (patch) ou feat: (minor)" in body
    # pix e web: a tag está no mesmo commit da imagem (a mesma liberação), sem aviso.
    assert "pix vai para produção" not in body
    assert "web vai para produção" not in body
    [finding] = _rel003(world, candidate.number)
    assert finding.startswith("infra/releases/candidata-")
    assert f"loja {NOTICE}" in finding

    world.run(world.merge(candidate.number))
    production = world.promotion("prod").number
    body = world.body(production)
    assert f"loja {NOTICE}" in body
    assert "pix vai para produção" not in body
    [finding] = _rel003(world, production)
    assert "/overlays/prod/" in finding
    assert f"loja {NOTICE}" in finding


def test_no_warning_when_the_version_is_new(world: World) -> None:
    world.hub.__dict__["tags"] = {}
    _rebuild_loja(world)
    [candidate] = world.open("hermes/candidata-prod-")
    assert "reconstrução" not in world.body(candidate.number)
    assert _rel003(world, candidate.number) == []


def test_unreadable_tags_do_not_stop_the_candidate(world: World) -> None:
    """A leitura da tag é só para avisar: falha na API não impede abrir o PR."""
    real = world.hub.get

    def broken(path: str) -> Any:
        if "/git/ref/tags/" in path:
            msg = "fora do ar"
            raise GitHubError(msg)
        return real(path)

    world.hub.__dict__["get"] = broken
    _rebuild_loja(world)
    [candidate] = world.open("hermes/candidata-prod-")
    assert "reconstrução" not in world.body(candidate.number)


def test_release_uses_the_same_rule_as_the_warning(world: World) -> None:
    """Depois de produção, a mesma regra (``version_taken``) decide o conflito da tag."""
    from hermes.adapters.github_releases import Releases  # noqa: PLC0415
    from tests.unit.fake_hub import REPO  # noqa: PLC0415

    first = git(world.root, "rev-list", "--max-parents=0", "HEAD")
    releases = Releases(world.hub, REPO)
    assert releases.tagged("loja/v1.0.0") == first
    assert releases.tagged("loja/v9.9.9") is None
    assert releases.tag_commit("loja/v1.0.0", first) == "exists"
    assert releases.tag_commit("loja/v1.0.0", "f" * 40) == "conflict"


def test_candidate_names_the_next_free_rebuild(world: World) -> None:
    """Com a ``+build.2`` já de outro commit, o aviso anuncia a 3, a mesma que a liberação grava."""
    world.hub.__dict__["tags"]["loja/v1.0.0+build.2"] = "e" * 40
    _rebuild_loja(world)
    [candidate] = world.open("hermes/candidata-prod-")
    assert "loja vai para produção como reconstrução 1.0.0+build.3" in world.body(candidate.number)
