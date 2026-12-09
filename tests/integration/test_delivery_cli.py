"""Entrega pela CLI num Actions simulado: ponta da main buscada, reexecução e quarentena no PR."""

import json
import time
from collections.abc import Callable
from datetime import date
from functools import partial
from pathlib import Path
from typing import Any

import pytest

from hermes.adapters.git import GitRepo
from hermes.adapters.github import GitHubClient
from hermes.adapters.worktree import Worktree
from hermes.contracts.org_config import SecurityFloor, WaiverPolicy
from hermes.contracts.report import HermesReport
from hermes.domain.ci_event import DELIVERED, EventFacts
from hermes.domain.deployments import Deployment
from hermes.entrypoints import (
    delivery_commands,
    delivery_context,
    event_context,
    live_pr,
    platform_commands,
    tokens,
)
from hermes.entrypoints.cli import main
from hermes.services import ci_run
from hermes.services.ci_run import CiContext, run_ci
from hermes.services.deploy_confirmation import DeployWatch
from hermes.services.execute import ExecOptions, ExecOutcome
from hermes.services.report_trust import report_sha256
from hermes.services.smoke import SmokeRequest, SmokeResult
from tests.integration.delivery_world import World, new_world, overlay
from tests.integration.test_cli import git
from tests.unit.fake_hub import REPO


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> World:
    root = tmp_path / "repo"
    root.mkdir()
    found = new_world(root)
    git(tmp_path, "init", "-q", "--bare", "-b", "main", "origin.git")
    git(root, "remote", "add", "origin", str(tmp_path / "origin.git"))
    for module in (platform_commands, event_context, live_pr, tokens):
        monkeypatch.setattr(module, "client_from_env", lambda *_: found.hub)
    for module in (delivery_commands, delivery_context):
        monkeypatch.setattr(module, "GitHubClient", lambda _token: found.hub)
    for name in ("GITHUB_STEP_SUMMARY", "GITHUB_RUN_NUMBER", "GITHUB_OUTPUT"):
        monkeypatch.delenv(name, raising=False)
    for name, value in {
        "GITHUB_ACTIONS": "true",
        "GITHUB_REPOSITORY": REPO,
        "GITHUB_TOKEN": "x",
        "HERMES_TOKEN": "ghs_app",
        "GITHUB_RUN_ID": "7",
        "GITHUB_REF_NAME": "main",
        "GITHUB_REF": "refs/heads/main",
        "HERMES_SEM_ORG": "true",
        "GITHUB_ACTOR": "ana",
    }.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(GitHubClient, "read_file", lambda *_: None)
    _publish(found)
    return found


def _publish(world: World) -> None:
    git(world.root, "push", "-qf", "origin", "main")
    world.sync()


def _event(
    world: World, monkeypatch: pytest.MonkeyPatch, name: str, payload: dict[str, Any], sha: str
) -> None:
    path = world.root.parent / "event.json"
    path.write_text(json.dumps({"repository": {"default_branch": "main"}, **payload}))
    for key, value in {"NAME": name, "PATH": str(path)}.items():
        monkeypatch.setenv(f"GITHUB_EVENT_{key}", value)
    monkeypatch.setenv("GITHUB_SHA", sha)


def _checkout(world: World, sha: str) -> None:
    git(world.root, "checkout", "-q", sha)


def _promote(world: World, monkeypatch: pytest.MonkeyPatch, sha: str) -> int:
    """``hermes promote`` do push ``sha``, com o checkout nele (como uma reexecução)."""
    report = world.report(sha)
    base = world.repo.parents(sha)[0]
    payload = {"ref": "refs/heads/main", "before": base, "after": sha}
    _checkout(world, sha)
    _event(world, monkeypatch, "push", payload, sha)
    path = world.root.parent / "hermes-report.json"
    doc = {
        "schema_version": "hermes-report/v1",
        "engine": {"version": "0.32.0", "ref": "hermes/v0.32.0"},
        "run": {
            "repo": REPO,
            "sha": sha,
            "event": "push",
            "url": f"https://github.com/{REPO}/actions/runs/7",
            "started_at": "2026-12-03T00:00:00Z",
            "finished_at": "2026-12-03T00:00:00Z",
        },
        "verdict": "passed",
        "exit_code": 0,
        "plan": report.plan.model_dump(mode="json"),
        "gates": [],
        "findings": [],
        "artifacts": [a.model_dump(mode="json") for a in report.artifacts],
    }
    path.write_text(HermesReport.model_validate(doc).model_dump_json(by_alias=True))
    monkeypatch.setenv("HERMES_RELATORIO_SHA256", report_sha256(path))
    return main(["promote", "--repo", str(world.root), "--report", str(path)])


def test_rerun_of_an_old_push_uses_the_current_main(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(delivery_commands, "run_smoke", lambda *_: [])
    old = world.push("fix: loja e web", loja="v2", web="v2")
    world.push("fix: web", web="v3")
    _publish(world)
    assert _promote(world, monkeypatch, old) == 0
    assert world.promotion("dev").targets == {"loja"}


def test_run_without_the_current_main_fails_closed(
    world: World, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    sha = world.push("fix: loja", loja="v2")
    _publish(world)
    git(world.root, "remote", "set-url", "origin", "/nada")
    assert _promote(world, monkeypatch, sha) == 4
    assert "fetch" in capsys.readouterr().err
    assert not world.open("hermes/promover-dev-")


def test_frozen_environment_is_read_from_the_current_main(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    sha = world.push("fix: loja", loja="v2")
    text = (world.root / "hermes.yml").read_text()
    frozen = text.replace("  ambientes:", "  entrega: {pausar: [dev]}\n  ambientes:")
    (world.root / "hermes.yml").write_text(frozen)
    world.push("chore: congela dev")
    _publish(world)
    assert _promote(world, monkeypatch, sha) == 0
    assert not world.open("hermes/promover-dev-")


def test_failed_run_is_seen_by_the_commit_status(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(delivery_commands, "run_smoke", lambda *_: [])
    world.run(world.push("fix: loja", loja="v2"))
    failed = world.merge(world.promotion("dev").number)
    world.hub.states[failed] = "failure"
    sha = world.push("fix: web", web="v2")
    _publish(world)
    assert _promote(world, monkeypatch, sha) == 0
    assert world.promotion("homolog").targets == {"loja"}


def _dispatch(world: World, monkeypatch: pytest.MonkeyPatch, *args: str) -> int:
    _event(world, monkeypatch, "workflow_dispatch", {}, world.tip)
    return main([args[0], "--repo", str(world.root), *args[1:]])


def test_rerun_of_an_old_promotion_request_opens_todays_state(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    asked = world.tip
    world.run(world.push("fix: loja", loja="v2"))
    world.merge(world.promotion("dev").number)
    new = world.tip
    _publish(world)
    _checkout(world, asked)
    args = ("promote", "--ambiente", "homolog", "--target", "", "--motivo", "x")
    assert _dispatch(world, monkeypatch, *args) == 0
    found = world.promotion("homolog")
    assert found.targets == {"loja"}
    assert found.commit == new[:7]


def _two_versions(world: World) -> str:
    """Duas promoções em dev; devolve o digest anterior à primeira."""
    first = world.deployed("dev")["loja"]
    for text in ("v2", "v3"):
        world.run(world.push(f"fix: loja {text}", loja=text))
        world.merge(world.promotion("dev").number)
    _publish(world)
    return first


def test_rollback_takes_target_and_digest(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    first = _two_versions(world)
    args = ("rollback", "--ambiente", "dev", "--motivo", "x", "--target", "loja")
    assert _dispatch(world, monkeypatch, *args, "--digest", first) == 0
    [pr] = world.open("hermes/rollback-dev-")
    assert first in (pr.files[overlay("loja", "dev")] or "")


def test_rollback_with_empty_inputs_is_the_old_behavior(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    _two_versions(world)
    args = ("rollback", "--ambiente", "dev", "--motivo", "x", "--target", "", "--digest", "")
    assert _dispatch(world, monkeypatch, *args) == 0
    assert world.open("hermes/rollback-dev-")[0].targets == {"loja"}


def test_rollback_refuses_an_unknown_digest(
    world: World, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _two_versions(world)
    args = ("rollback", "--ambiente", "dev", "--motivo", "x", "--target", "loja")
    assert _dispatch(world, monkeypatch, *args, "--digest", "sha256:" + "c" * 64) == 3
    assert "nunca usou este digest" in capsys.readouterr().err
    assert not world.open("hermes/rollback-dev-")


def test_rerun_of_a_rollback_request_does_not_go_back_again(
    world: World, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _two_versions(world)
    asked = world.tip
    args = ("rollback", "--ambiente", "dev", "--motivo", "x")
    assert _dispatch(world, monkeypatch, *args) == 0
    world.merge(world.open("hermes/rollback-dev-")[0].number)
    _publish(world)
    _checkout(world, asked)
    assert _dispatch(world, monkeypatch, *args) == 3
    assert "mudou depois deste pedido" in capsys.readouterr().err
    assert not world.open("hermes/rollback-dev-")
    web = (*args, "--target", "web")
    assert _dispatch(world, monkeypatch, *web) == 0  # web não mudou: o pedido ainda vale


def _pull(world: World, monkeypatch: pytest.MonkeyPatch, base: str, **over: Any) -> HermesReport:
    sha = git(world.root, "rev-parse", "HEAD")
    pr = {
        "number": 99,
        "title": "chore: overlay",
        "body": "",
        "user": {"login": "bob"},
        "head": {"sha": sha, "ref": "chore/x"},
        "base": {"sha": base, "ref": "main"},
        **over,
    }
    world.hub.pulls.append({**pr, "state": "open"})
    _event(world, monkeypatch, "pull_request", {"pull_request": pr}, sha)
    path = world.root.parent / "pr-report.json"
    main(["ci", "--repo", str(world.root), "--report", str(path)])
    return HermesReport.model_validate_json(path.read_text())


def _ids(report: HermesReport) -> list[str]:
    return [f.rule_id for f in report.findings if f.rule_id.startswith("QUA")]


def test_ci_blocks_the_pr_even_if_the_rollback_came_after_its_base(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    world.run(world.push("fix: loja", loja="v2"))
    world.merge(world.promotion("dev").number)
    old_base = world.tip
    bad = (world.root / overlay("loja", "dev")).read_text()
    git(world.root, "checkout", "-q", "-b", "chore/x")
    path = world.root / overlay("loja", "dev")
    path.write_text(bad + "namePrefix: a-\n")
    head = world.push("chore: overlay")
    git(world.root, "checkout", "-q", "main")
    world.rollback("dev", "loja")
    world.merge(world.open("hermes/rollback-dev-")[0].number)
    _publish(world)
    git(world.root, "checkout", "-q", head)
    report = _pull(world, monkeypatch, old_base)
    assert _ids(report) == ["QUA001"]
    assert report.exit_code == 3


def test_ci_lets_an_ordinary_pr_through(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    base = world.tip
    git(world.root, "checkout", "-q", "-b", "chore/x")
    world.push("fix: loja", loja="v2")
    assert _ids(_pull(world, monkeypatch, base)) == []


@pytest.mark.lento
def test_command_lists_the_quarantine_and_the_release_file(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["quarentena", "--repo", str(world.root)]) == 0
    assert "nenhum digest" in capsys.readouterr().out
    _two_versions(world)
    world.rollback("dev", "loja")
    sha = world.merge(world.open("hermes/rollback-dev-")[0].number)
    assert main(["quarentena", "--repo", str(world.root)]) == 0
    out = capsys.readouterr().out
    assert f".hermes/quarentena/dev-loja-{sha[:7]}.yml" in out
    assert f"rollback: {sha}" in out


@pytest.mark.parametrize(("publish", "trusted"), [(True, True), (False, True), (True, False)])
def test_only_a_publishing_trusted_push_resumes(
    world: World, monkeypatch: pytest.MonkeyPatch, publish: bool, trusted: bool
) -> None:
    monkeypatch.setattr(ci_run, "execute_plan", lambda *_: ExecOutcome((), (), ()))
    world.push("fix: loja", loja="v2")
    sha = world.push("fix: web", web="v2")
    facts = EventFacts("push", sha, world.repo.parents(sha)[0], trusted=trusted)
    opts = ExecOptions("loja", sha, "ghcr.io/acme", publish, repo="acme/loja")
    ctx = CiContext(REPO, facts, "local", None, SecurityFloor(), WaiverPolicy(), exec_options=opts)
    report = run_ci(GitRepo(world.root), Worktree(world.root), ctx, date(2026, 12, 3))
    resumed = [t.id for t in report.plan.targets if t.resumed]
    assert resumed == (["loja"] if publish and trusted else [])


@pytest.mark.lento
@pytest.mark.parametrize(
    ("text", "tested"), [("todos os jobs passaram", {"loja", "pix"}), (DELIVERED, {"pix"})]
)
def test_smoke_asks_github_whether_the_previous_delivery_finished(
    world: World, monkeypatch: pytest.MonkeyPatch, text: str, tested: set[str]
) -> None:
    """O status da fila de merge, no mesmo commit, não conta como entrega."""
    seen: set[str] = set()

    def smoke(ask: SmokeRequest) -> list[SmokeResult]:
        seen.update(ask.digests)
        return []

    monkeypatch.setattr(delivery_commands, "run_smoke", smoke)
    world.run(world.push("fix: loja", loja="v2"))
    before = world.merge(world.promotion("dev").number)
    world.hub.states[before] = "success"
    world.hub.descriptions[before] = text
    world.run(world.push("fix: pix", pix="v2"))
    sha = world.merge(world.promotion("dev").number)
    _publish(world)
    assert _promote(world, monkeypatch, sha) == 0
    assert seen == tested


# ---------------------------------------------------------------- implantação (DPL001, ADR 0031)


def _merged_with_confirmation(
    world: World, monkeypatch: pytest.MonkeyPatch, subject: str = "fix: loja"
) -> str:
    """Promoção de dev mergeada com a confirmação ligada; a espera não dorme de verdade."""
    monkeypatch.setattr(delivery_commands, "run_smoke", lambda *_: [])
    clock = [time.time()]
    fast = partial(
        DeployWatch,
        sleep=lambda s: clock.__setitem__(0, clock[0] + s),
        now=lambda: clock[0],
    )
    monkeypatch.setattr(delivery_context, "DeployWatch", fast)
    text = (world.root / "hermes.yml").read_text()
    rule = "ciclo:\n  implantacao: {confirmar: true, prazo_minutos: 1}\n"
    (world.root / "hermes.yml").write_text(text.replace("ciclo:\n", rule, 1))
    world.push("chore: confirma a implantação")
    world.run(world.push(subject, loja="v2"))
    merged = world.merge(world.promotion("dev").number)
    _publish(world)
    return merged


def test_unconfirmed_deployment_fails_the_run_and_opens_nothing(
    world: World, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    merged = _merged_with_confirmation(world, monkeypatch)
    assert _promote(world, monkeypatch, merged) == 1
    assert "DPL001 dev (loja)" in capsys.readouterr().out
    assert not world.open("hermes/promover-homolog-")


def test_unconfirmed_deployment_points_to_the_code_pr_and_blocks_the_trail(
    world: World, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from hermes.services.trail import TRAIL_MARKER  # noqa: PLC0415

    merged = _merged_with_confirmation(world, monkeypatch, "fix: loja (#31)")
    assert _promote(world, monkeypatch, merged) == 1
    out = capsys.readouterr().out
    assert "reverta o PR de código que a promoção levou, #31" in out
    assert "Reverter o commit da promoção não resolve" in out
    [trail] = [c["body"] for c in world.hub.comments(31) if TRAIL_MARKER in c["body"]]
    assert "dev ⚠️ → homolog ○" in trail
    assert "bloqueado em dev" in trail
    assert not world.open("hermes/promover-homolog-")


def test_confirmed_deployment_goes_on(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    merged = _merged_with_confirmation(world, monkeypatch)

    class Posted:
        def __init__(self, *_: object) -> None:
            pass

        def recent(self, names: object, wanted: Callable[[str], bool]) -> list[Deployment]:
            assert names == ("dev", "dev/loja")
            return [d for d in [Deployment(1, merged, "dev", "success")] if wanted(d.sha)]

    monkeypatch.setattr(delivery_context, "Deployments", Posted)
    assert _promote(world, monkeypatch, merged) == 0
    assert world.promotion("homolog").targets == {"loja"}
