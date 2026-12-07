"""Tokens, org e relatório: o que é recusado em vez de seguir às cegas."""

import json

import pytest

from tests.e2e.lab.example import API, code, org_text
from tests.e2e.lab.world import World

pytestmark = pytest.mark.e2e


def test_pat_is_refused_when_the_org_forbids_it(world: World) -> None:
    world.hub.publish_org(org_text(world.registry, "  permitir_pat: false\n"))
    world.app = False
    run = world.push(world.commit("feat(loja-api): v2", code(API, "v2"), run=False))
    assert run.results["entrega"] == "failure"
    assert "permitir_pat: false" in run.log("entrega")
    assert world.hub.check(run.sha) == "failure"
    assert not world.open()
    # Com a App, a mesma política entrega.
    world.app = True
    world.rerun_failed(run)
    assert run.ok, run.log()
    assert world.number("hermes/promover-dev-")


def test_pat_is_accepted_with_a_warning_by_default(world: World) -> None:
    world.app = False
    run = world.push(world.commit("feat(loja-api): v2", code(API, "v2"), run=False))
    assert run.ok, run.log()
    assert "::warning title=Hermes::usando o PAT de reserva" in run.log("entrega")
    assert world.only("hermes/promover-dev-")["user"] == "ana"


def test_unreadable_org_fails_closed(world: World) -> None:
    sha = world.commit("feat(loja-api): v2", code(API, "v2"), run=False)
    world.hub.org_readable = False
    number = world.change("feat/v3", "feat(loja-api): v3", code(API, "v3"))
    for run in (world.ci(number, "opened"), world.push(sha)):
        assert run.results["politica"] == "failure"
        assert run.results.get("entrega", "skipped") == "skipped"
        assert "O Hermes não avalia sem a configuração da org" in run.log("politica", "relatorio")
        assert "INF001" in world.rules(run)
    head = world.hub.head_sha(world.hub.pull(number))
    assert (world.hub.check(head), world.hub.check(sha)) == ("failure", "failure")
    assert not world.open()


@pytest.mark.parametrize("job", ["assinar", "entrega"])
def test_tampered_report_is_refused(world: World, job: str) -> None:
    sha = world.commit("feat(loja-api): v2", code(API, "v2"), run=False)
    run = world.pushed(sha)
    gates = {"politica", "segredos", "sast", "vulnerabilidades", "licencas", "sbom", "testes"}
    checked = {*gates, "assinatura", "build", "relatorio"}
    before = {"assinar": checked, "entrega": {*checked, "assinar"}}[job]
    world.execute(run, only=before)
    name = {"assinar": "hermes-report-plano", "entrega": "hermes-report-assinado"}[job]
    path = run.artifact(name) / "hermes-report.json"
    report = json.loads(path.read_text())
    report["artifacts"][0]["digest"] = "sha256:" + "0" * 64
    path.write_text(json.dumps(report))
    world.execute(run, only={"assinar", "entrega", "hermes-ci"} - before)
    assert run.results[job] == "failure"
    assert "SHA-256" in run.log(job)
    assert not world.open()
    assert world.hub.check(sha) == "failure"


def test_engine_ref_different_from_the_workflow_is_refused(world: World) -> None:
    path = ".github/workflows/hermes.yml"
    text = world.hub.repo.read("refs/heads/main", path) or ""
    changed = text.replace("      engine-ref: hermes/v", "      engine-ref: hermes/v9", 1)
    assert changed != text
    number = world.change("chore/ref", "chore: ref", {path: changed})
    run = world.ci(number, "opened")
    assert run.results["politica"] == "failure"
    assert "difere da versão do workflow" in run.log("politica", "relatorio")
