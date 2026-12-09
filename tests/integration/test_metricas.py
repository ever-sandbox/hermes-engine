"""``hermes metricas`` (ADR 0035): DORA e trunk-based saem do git do mesmo jeito que a trilha."""

import json
import time
from pathlib import Path

import pytest

from hermes.domain.trunk import TrunkPolicy
from hermes.entrypoints.cli import main
from hermes.services.metricas import GitHubFacts, MetricsRequest, metrics_doc
from hermes.services.promote import env_specs
from tests.integration.delivery_world import World, new_world


@pytest.fixture
def world(tmp_path: Path) -> World:
    return new_world(tmp_path)


def _to_prod(world: World) -> None:
    """Leva a última mudança da main até produção, etapa por etapa."""
    world.deliver("dev")
    world.deliver("homolog")
    [candidate] = world.open("hermes/candidata-prod-")
    world.run(world.merge(candidate.number))
    world.deliver("prod")


def _doc(world: World, github: GitHubFacts | None = None) -> dict[str, object]:
    request = MetricsRequest(
        world.repo,
        world.tip,
        env_specs(world.config),
        TrunkPolicy(max_lines=400),
        int(time.time()) + 60,
        github=github or GitHubFacts(),
    )
    return metrics_doc(request)


@pytest.mark.lento
def test_lead_time_deploys_failures_and_restore(world: World) -> None:
    world.run(world.push("feat: loja nova (#7)", loja="v2"))
    _to_prod(world)
    world.run(world.push("fix: loja de novo (#8)", loja="v3"))
    _to_prod(world)
    world.rollback("prod", "loja")
    [back] = world.open("hermes/rollback-prod-")
    world.run(world.merge(back.number))

    doc = _doc(world)
    dora = doc["dora"]
    assert isinstance(dora, dict)
    assert dora["deploys"]["entregas"] == 2
    assert dora["taxa_falha"] == {"correcoes": 1, "entregas": 2, "percentual": 50.0}
    assert dora["mttr"]["amostras"] == 1
    assert dora["lead_time"]["amostras"] == 2
    changes = {c["pr"]: c for c in doc["mudancas"]}  # type: ignore[attr-defined]
    assert changes[7]["producao"] is not None
    assert changes[8]["producao"] is not None
    kinds = [e["tipo"] for e in doc["producao_eventos"]]  # type: ignore[attr-defined]
    assert kinds == ["rollback", "entrega", "entrega"]


def test_change_not_yet_in_production_has_no_lead_time(world: World) -> None:
    world.run(world.push("feat: loja nova (#7)", loja="v2"))
    world.deliver("dev")
    [change] = _doc(world)["mudancas"]  # type: ignore[misc]
    assert change["pr"] == 7
    assert change["producao"] is None
    assert change["muda_imagem"] is True


def test_with_github_it_counts_red_main_and_branch_age(world: World) -> None:
    red = world.tip
    world.run(world.push("feat: entra com a main vermelha (#7)", loja="v2"))
    started = world.repo.commit_time(world.tip) - 7 * 86_400
    facts = GitHubFacts(
        state=lambda sha: "failure" if sha == red else "success",
        started=lambda number: started,
    )
    doc = _doc(world, facts)
    trunk = doc["trunk"]
    assert isinstance(trunk, dict)
    assert trunk["teriam_bloqueado"] == {"TBD001": 1, "TBD002": 0, "TBD003": 1}
    assert trunk["branch_idade"]["mediana"] == 7.0
    assert trunk["main_verde_percentual"] is not None


def test_cli_writes_the_document_for_the_portal(
    world: World, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    world.run(world.push("feat: loja nova (#7)", loja="v2"))
    for name in ("GITHUB_TOKEN", "GH_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("GITHUB_REPOSITORY", "acme/loja")
    monkeypatch.setenv("HERMES_SEM_ORG", "true")
    out = world.root.parent / "m.json"
    assert main(["metricas", "--repo", str(world.root), "--saida", str(out)]) == 0
    doc = json.loads(out.read_text())
    assert doc["repositorio"] == "acme/loja"
    assert doc["trunk"]["main_verde_percentual"] is None  # sem token, só o git
    assert "Lead time (merge → produção)" in capsys.readouterr().out
