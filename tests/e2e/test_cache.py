"""Cache por conteúdo: reaproveitado com prova, recusado sem prova."""

import json

import pytest

from tests.e2e.lab.cycle import Cycle
from tests.e2e.lab.example import API, code
from tests.e2e.lab.world import World

pytestmark = pytest.mark.e2e


def _artifact(world: World, run: object) -> dict[str, str]:
    found = world.report(run)["artifacts"]  # type: ignore[arg-type]
    return next(a for a in found if a["target"] == API)


def _target(world: World, run: object) -> dict[str, str]:
    found = world.report(run)["plan"]["targets"]  # type: ignore[arg-type]
    return next(t for t in found if t["id"] == API)


def test_same_content_is_reused_with_the_signature_as_proof(cycle: Cycle, world: World) -> None:
    world.commit("feat(loja-api): v2", code(API, "v2"))
    run = world.push(world.commit("fix(loja-api): volta", code(API, "v1"), run=False))
    assert run.ok, run.log()
    assert _target(world, run)["cache"] == "reused"
    assert _artifact(world, run)["digest"] == cycle.built[API]
    assert "loja-api: assinada" in run.log("assinar")


@pytest.mark.parametrize("planted", ["assinada-de-outro-conteudo", "sem-assinatura"])
def test_planted_image_is_not_reused(cycle: Cycle, world: World, planted: str) -> None:
    """Quem escreve no registry sabe o nome da etiqueta, mas não tem a assinatura da main."""
    number = world.change("feat/v2", "feat(loja-api): v2", code(API, "v2"))
    preview = world.ci(number, "opened")
    assert preview.ok, preview.log()
    tag = "hash-" + _target(world, preview)["content_hash"].removeprefix("sha256:")[:40]
    image, source = f"acme/{API}", cycle.built[API]
    if planted == "sem-assinatura":
        _, headers, raw = world.lab.request("GET", f"{image}/manifests/{source}")
        doc = {**json.loads(raw), "annotations": {"plantada": "sim"}}
        body = json.dumps(doc).encode()
        media = headers["Content-Type"]
        assert world.lab.request("PUT", f"{image}/manifests/{tag}", body, media)[0] == 201
    else:
        world.lab.plant(image, source, tag)
    fake = world.digest(API, tag)
    run = world.push(world.skip_queue(number))
    assert run.ok, run.log()
    assert _artifact(world, run)["digest"] not in (fake, source)
    assert _target(world, run)["cache"] == "executed"
    assert "CAC001" in {f["rule_id"] for f in world.report(run)["findings"]}
    assert world.digest(API, tag) == _artifact(world, run)["digest"]
