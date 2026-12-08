"""Produção não muda fora do caminho aprovado."""

import pytest

from tests.e2e.lab.example import API, code
from tests.e2e.lab.world import World

pytestmark = pytest.mark.e2e

BASE = f"infra/kubernetes/kustomize/{API}/base/deployment.yaml"
PROD = f"infra/kubernetes/kustomize/{API}/overlays/prod/kustomization.yaml"
_SIDECAR = """        - name: auxiliar
          image: {image}
"""


def _read(world: World, path: str) -> str:
    return world.hub.repo.read("refs/heads/main", path) or ""


def test_kustomize_base_that_changes_production_needs_approval(world: World) -> None:
    text = _read(world, BASE).replace("replicas: 1", "replicas: 3")
    number = world.change("chore/replicas", "chore(loja-api): réplicas", {BASE: text})
    assert world.rules(world.ci(number, "opened")) == {"PRD001"}
    world.hub.review(number, "bia")
    run = world.ci(number)
    assert run.ok, run.log("politica", "relatorio")


def test_sidecar_by_tag_is_refused_even_approved(world: World) -> None:
    sidecar = _SIDECAR.format(image="docker.io/library/busybox:latest")
    text = _read(world, BASE).replace("      containers:\n", f"      containers:\n{sidecar}")
    number = world.change("feat/auxiliar", "feat(loja-api): auxiliar", {BASE: text})
    world.hub.review(number, "bia")
    run = world.ci(number, "opened")
    assert "CFG011" in world.rules(run)
    assert world.hub.check(world.hub.head_sha(world.hub.pull(number))) == "failure"


def test_unsigned_digest_is_refused(world: World) -> None:
    """Digest do registry da org, mas de imagem que a main nunca assinou."""
    _, headers, raw = world.lab.request("GET", f"acme/{API}/manifests/v0.1.0-rc.1")
    raw = raw.replace(b'"schemaVersion"', b'"annotations":{"x":"y"},"schemaVersion"', 1)
    media = headers["Content-Type"]
    assert world.lab.request("PUT", f"acme/{API}/manifests/avulsa", raw, media)[0] == 201
    digest = world.digest(API, "avulsa") or ""
    text = _read(world, PROD).replace(world.deployed("prod")[API], digest)
    number = world.change("fix/digest", "fix(loja-api): digest", {PROD: text})
    world.hub.review(number, "bia")
    assert world.rules(world.ci(number, "opened")) >= {"SIG002", "REL002"}


def test_digest_outside_an_accepted_candidate_is_refused(world: World) -> None:
    world.ship("feat(loja-api): v2", code(API, "v2"))
    text = _read(world, PROD).replace(world.deployed("prod")[API], world.deployed("homolog")[API])
    number = world.change("fix/direto", "fix(loja-api): direto", {PROD: text})
    world.hub.review(number, "bia")
    assert world.rules(world.ci(number, "opened")) == {"REL002"}
