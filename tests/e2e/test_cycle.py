"""Ciclo completo: PR -> fila -> main -> dev -> homolog -> candidata -> aceite -> produção."""

import pytest

from tests.e2e.lab.cycle import Cycle
from tests.e2e.lab.example import API, PATHS, WEB
from tests.e2e.lab.hub import CHECK
from tests.e2e.lab.workflow import Run
from tests.e2e.lab.world import ENVS

pytestmark = pytest.mark.e2e


def _rules(cycle: Cycle, step: str) -> set[str]:
    return cycle.world.rules(cycle.runs[step])


def test_the_same_digest_goes_from_the_build_to_production(cycle: Cycle) -> None:
    assert set(cycle.built) == set(PATHS)
    for env in ENVS:
        assert cycle.world.deployed(env) == cycle.built
    assert not cycle.world.open()


def test_every_image_is_signed_once_and_for_what_it_is(cycle: Cycle) -> None:
    artifacts = cycle.world.report(cycle.runs["push código"])["artifacts"]
    assert all(a["signed"] for a in artifacts)
    for target, digest in cycle.built.items():
        signature = digest.replace(":", "-") + ".sig"
        assert signature in cycle.world.tags(target)


def test_smoke_ran_in_each_environment_that_asks_for_it(cycle: Cycle) -> None:
    for env in ("dev", "homolog"):
        smoke = cycle.world.report(cycle.runs[f"push {env}"])["smoke"]
        assert {(s["target"], s["environment"], s["ok"]) for s in smoke} == {
            (API, env, True),
            (WEB, env, True),
        }


def test_acceptance_and_approval_are_required(cycle: Cycle) -> None:
    assert _rules(cycle, "candidata sem aceite") == {"ACE001"}
    assert _rules(cycle, "produção sem aprovação") == {"PRD001"}
    for step in ("candidata sem aceite", "produção sem aprovação"):
        run = cycle.runs[step]
        head = str(run.payload["pull_request"]["head"]["sha"])
        # Só aguardando alguém: pending, não failure, e o merge segue bloqueado (ADR 0032).
        states = [
            st["state"]
            for st in cycle.world.hub.state["statuses"].get(head, [])
            if st["context"] == CHECK
        ]
        assert "pending" in states, run.log("hermes-ci")
        assert "failure" not in states, run.log("hermes-ci")
        assert run.results["relatorio"] == "failure"


def test_tags_and_releases_point_to_the_built_commit_and_digest(cycle: Cycle) -> None:
    world = cycle.world
    assert world.git_tags() == {"loja-api/v0.1.0", "loja-web/v0.1.0"}
    for target, digest in cycle.built.items():
        assert world.hub.repo.must(f"refs/tags/{target}/v0.1.0") == cycle.commit
        for tag in ("v0.1.0", "v0.1.0-rc.1"):
            assert world.digest(target, tag) == digest, tag
        # Versão = SemVer, imagem = digest (ADR 0033): nem rc.N solto nem X.Y.Z-build.
        assert world.digest(target, "rc.1") is None
    names = {r["name"] for r in world.hub.state["releases"]}
    assert names == {"loja-api v0.1.0", "loja-web v0.1.0"}


def test_the_check_is_published_by_every_run(cycle: Cycle) -> None:
    def evaluated(run: Run) -> str:
        pr = run.payload.get("pull_request")
        return str(pr["head"]["sha"]) if pr else run.sha

    for run in cycle.world.history:
        assert cycle.world.hub.check(evaluated(run), CHECK) is not None, run.folder.name


def test_jobs_never_asked_for_more_than_they_have(cycle: Cycle) -> None:
    api = cycle.world.api
    assert (api.denied, api.unknown) == ([], [])


def test_nothing_left_the_lab(cycle: Cycle) -> None:
    assert cycle.world.gateway.leaks() == []


def test_the_lab_needs_no_switch_in_the_engine(cycle: Cycle) -> None:
    """O processo de produção é o mesmo: só proxy, certificado e variáveis do próprio Dagger."""
    env = cycle.world.platform().base_env
    assert not [name for name in env if name.startswith(("HERMES_", "GITHUB_"))]
