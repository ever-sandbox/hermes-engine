import pytest

from hermes.adapters.containers import RunResult
from hermes.domain.ci_event import facts_from_event
from hermes.domain.findings import Severity
from hermes.domain.levels import Enforcement, Gate
from hermes.domain.recipes import GATE_RECIPES, image_name, recipe_for_target
from hermes.domain.status import CheckStatus
from hermes.domain.targets import Stack, Target
from hermes.services.execute import _judge


def test_recipes_per_stack() -> None:
    dotnet = recipe_for_target(Target("apps/api", Stack.DOTNET, "apps/api/Api.csproj"))
    assert dotnet.commands == (
        ("dotnet", "test", "apps/api/Api.csproj", "-c", "Release", "--nologo"),
    )
    java = recipe_for_target(Target("svc", Stack.JAVA, "svc/pom.xml"))
    assert java.commands[0][:2] == ("mvn", "-B")
    web = recipe_for_target(Target("apps/web", Stack.ANGULAR, "apps/web/angular.json"))
    assert [c[1] for c in web.commands] == ["ci", "run"]
    root = recipe_for_target(Target("", Stack.ANGULAR, "angular.json"))
    assert root.commands[0][3] == "."


def test_gate_recipes_pinned() -> None:
    for recipe in GATE_RECIPES.values():
        assert ":" in recipe.image
        assert not recipe.image.endswith(":latest")


def test_image_name() -> None:
    target = Target("apps/api", Stack.DOTNET, "apps/api/Api.csproj")
    assert image_name("ghcr.io/acme", "acme/Loja-Web", target) == "ghcr.io/acme/loja-web/apps-api"
    assert image_name("ghcr.io/acme", "loja", target) == "ghcr.io/acme/loja/apps-api"
    with pytest.raises(ValueError, match="repositório"):
        image_name("ghcr.io/acme", "", target)


def test_judge_block_vs_observe() -> None:
    failed = RunResult(False, 1, "linha1\nerro final", 1.0)
    gate, finding = _judge(Gate.TEST, Enforcement.BLOCK, failed, "apps-api")
    assert gate.status is CheckStatus.FAILED
    assert finding is not None
    assert finding.severity is Severity.BLOCK
    assert "erro final" in finding.message
    _, info = _judge(Gate.SAST, Enforcement.OBSERVE, failed, None)
    assert info is not None
    assert info.severity is Severity.INFO
    _, warn = _judge(Gate.SAST, Enforcement.WARN, failed, None)
    assert warn is not None
    assert warn.severity is Severity.WARN
    ok_gate, none = _judge(Gate.SECRETS, Enforcement.BLOCK, RunResult(True, 0, "", 0.1), None)
    assert (ok_gate.status, none) == (CheckStatus.PASSED, None)


def test_only_push_on_default_branch_is_trusted() -> None:
    repo = {"repository": {"default_branch": "main"}}
    main = facts_from_event(
        "push", {**repo, "ref": "refs/heads/main", "before": "a" * 40}, "b" * 40
    )
    feature = facts_from_event("push", {**repo, "ref": "refs/heads/x"}, "b" * 40)
    pr = facts_from_event(
        "pull_request",
        {"pull_request": {"number": 1, "head": {"sha": "a" * 40}, "base": {"sha": "b" * 40}}},
        "c" * 40,
    )
    assert (main.trusted, feature.trusted, pr.trusted) == (True, False, False)


def test_summarize_log_keeps_the_cause() -> None:
    from hermes.domain.logs import summarize_log  # noqa: PLC0415

    log = "\n".join(
        ["npm error code EUSAGE", "npm error `npm ci` can only install ... in sync"]
        + [f"npm error usage line {i}" for i in range(30)]
        + ["\x1b[31mfim\x1b[0m"]
    )
    summary = summarize_log(log)
    assert "in sync" in summary
    assert summary.splitlines()[-1] == "fim"


def test_supply_chain_gates() -> None:
    from hermes.domain.recipes import SBOM_FILE  # noqa: PLC0415

    assert {Gate.VULNERABILITY, Gate.SCA, Gate.SBOM} <= set(GATE_RECIPES)
    assert GATE_RECIPES[Gate.SBOM].export == ("/hermes-out/sbom.json", SBOM_FILE)
    vuln = " ".join(GATE_RECIPES[Gate.VULNERABILITY].commands[0])
    assert "--format json" in vuln
    assert "--scanners vuln" in vuln
