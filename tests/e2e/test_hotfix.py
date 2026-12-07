"""Hotfix até a produção, com pós-mortem obrigatório, e a linha de manutenção."""

import pytest

from tests.e2e.lab.example import API, PATHS, code
from tests.e2e.lab.workflow import Run
from tests.e2e.lab.world import World

pytestmark = pytest.mark.e2e

RECORD = ".hermes/hotfix/1.yml"
LOGIN = f"{PATHS[API]}/www/login"


def _declare(world: World, name: str, author: str = "dora", title: str = "") -> int:
    title = title or f"fix(loja-api): corrige {name} [INC-1]"
    return world.change(f"hotfix/{name}", title, code(API, name), author)


def test_hotfix_reaches_production_and_the_post_mortem_is_charged(world: World) -> None:
    assert "HOT002" in world.rules(world.ci(_declare(world, "alheio", "ana"), "opened"))
    number = _declare(world, "login")
    run = world.ci(number, "opened")
    assert run.ok, run.log("politica", "relatorio")
    run = world.push(world.enter(number))
    assert run.ok, run.log()

    urgent = world.number("hermes/hotfix-1-")
    assert set(world.in_pr(urgent, "prod")) == {API}
    assert world.rules(world.ci(urgent, "opened")) == {"HOT006"}
    world.hub.review(urgent, "bia")
    run = world.ci(urgent)
    assert run.ok, run.log("politica", "relatorio")
    wanted = world.in_pr(urgent, "prod")[API]
    run = world.push(world.enter(urgent))
    assert run.ok, run.log()
    assert world.deployed("prod")[API] == wanted
    assert "loja-api/v0.1.1" in world.git_tags()
    assert world.digest(API, "v0.1.1") == wanted

    # O prazo passa (o laboratório muda o relógio do registro, direto na main).
    text = world.hub.repo.read("refs/heads/main", RECORD) or ""
    due = next(line for line in text.splitlines() if line.startswith("posmortem_ate"))
    late = text.replace(due, "posmortem_ate: '2020-01-01T00:00:00Z'")
    world.hub.push("main", {RECORD: late}, "chore: prazo vencido", "ana")
    other = _declare(world, "outro")
    assert "HOT005" in world.rules(world.ci(other, "opened"))

    forged = late.replace("declarante: dora", "declarante: ana")
    number = world.change("chore/forja", "chore: forja", {RECORD: forged})
    assert "HOT007" in world.rules(world.ci(number, "opened"))
    filled = late.replace(
        "posmortem_url: ''", "posmortem_url: https://wiki.acme.example/pm-1"
    ).replace('posmortem_url: ""', "posmortem_url: https://wiki.acme.example/pm-1")
    assert filled != late, late
    number = world.change("docs/pm", "docs: pós-mortem", {RECORD: filled}, "dora")
    run = world.ci(number, "opened")
    assert run.ok, run.log("politica", "relatorio")
    world.skip_queue(number)
    run = world.ci(other)
    assert run.ok, run.log("politica", "relatorio")


def _line_ready(world: World) -> str:
    """Produção em 0.1.0, main com um feat não liberado e a correção; devolve o upstream."""
    world.commit("feat(loja-api): ainda não liberado", code(API, "v2"))
    upstream = world.commit("fix(loja-api): corrige login [INC-2]", {LOGIN: "corrigido\n"}, "dora")
    born = world.hub.repo.must("refs/tags/loja-api/v0.1.0")
    world.hub.move("refs/heads/release/loja-api/0.1", born, "bia", "branch_creation")
    return upstream


def _land_on_line(world: World, number: int) -> Run:
    """A linha não tem fila: squash direto, com os checks exigidos."""
    pr = world.hub.pull(number)
    head = world.hub.head_sha(pr)
    for context in world.hub.required(pr["base"]):
        assert world.hub.check(head, context) == "success", context
    sha = world.hub.squash(pr)
    before = world.hub.land(number, sha)
    return world.execute(world.pushed(sha, pr["base"], before))


def test_maintenance_line_end_to_end(world: World) -> None:
    upstream = _line_ready(world)
    branch, title = "release/loja-api/0.1", "fix(loja-api): corrige login [INC-2]"
    body = f"(cherry picked from commit {upstream})"

    # A branch nasce da tag: nada a entregar.
    born = world.hub.repo.must(f"refs/heads/{branch}")
    run = world.execute(world.pushed(born, branch, "0" * 40))
    assert run.ok, run.log()
    assert not world.open("hermes/hotfix-")

    # Sem upstream não entra; com ele, entra.
    files: dict[str, str | None] = {LOGIN: "corrigido\n"}
    number = world.change("fix/login-0.1", title, files, "dora", branch, body="sem upstream")
    assert "LIN004" in world.rules(world.ci(number, "opened"))
    world.hub.pull(number)["body"] = body
    run = world.ci(number, "edited")
    assert run.ok, run.log("politica", "relatorio")
    run = _land_on_line(world, number)
    assert run.ok, run.log()
    [artifact] = world.report(run)["artifacts"]
    assert (artifact["target"], artifact["version"]) == (API, "0.1.1")

    urgent = world.number("hermes/hotfix-1-")
    assert world.hub.pull(urgent)["base"] == "main"
    assert world.in_pr(urgent, "prod") == {API: artifact["digest"]}
    world.hub.review(urgent, "bia")
    run = world.ci(urgent, "opened")
    assert run.ok, run.log("politica", "relatorio")
    run = world.push(world.enter(urgent))
    assert run.ok, run.log()
    assert world.deployed("prod")[API] == artifact["digest"]
    assert "loja-api/v0.1.1" in world.git_tags()
    tip = world.hub.repo.must(f"refs/heads/{branch}")
    assert world.hub.repo.must("refs/tags/loja-api/v0.1.1") == tip
