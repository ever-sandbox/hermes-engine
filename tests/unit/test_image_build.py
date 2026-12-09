import asyncio
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

from hermes.adapters.containers import CosignAccess, RunResult
from hermes.contracts.report import GateResult
from hermes.domain.findings import ExitCode, Finding, Severity, exit_code_for
from hermes.domain.levels import Enforcement, Gate
from hermes.domain.signature import SignerIdentity
from hermes.domain.status import CheckStatus
from hermes.domain.targets import Stack, Target
from hermes.services.execute import ExecOptions, _images_or_build
from hermes.services.image_build import reproduce_command

API = Target("apps/loja/api", Stack.DOTNET, "apps/loja/api/Api.csproj")
WEB = Target("apps/loja/web", Stack.ANGULAR, "apps/loja/web/angular.json")
LIB = Target("shared/libraries/core", Stack.DOTNET, "shared/libraries/core/Core.csproj")
DIGEST = "sha256:" + "b" * 64
SHA = "c" * 40
ENFORCEMENT = {Gate.BUILD: Enforcement.BLOCK}


@dataclass
class FakeRunner:
    fail: frozenset[str] = frozenset()
    down: frozenset[str] = frozenset()
    cached: bool = False
    lookup: str = "MANIFEST_UNKNOWN: manifest unknown"
    built: list[str] = field(default_factory=list)
    published: list[tuple[str, str]] = field(default_factory=list)
    crane_calls: list[tuple[str, ...]] = field(default_factory=list)

    async def build_image(self, dockerfile: str) -> RunResult:
        self.built.append(dockerfile)
        if dockerfile in self.down:
            return RunResult(False, -1, "dial tcp: i/o timeout", 0.1, infra=True)
        if dockerfile in self.fail:
            return RunResult(False, 1, "step 3/5\nCOPY failed: file not found", 0.1)
        return RunResult(True, 0, "", 0.1)

    async def publish_image(
        self, dockerfile: str, address: str, username: str, token: str
    ) -> RunResult:
        self.published.append((dockerfile, address))
        if dockerfile in self.fail:
            return RunResult(False, 1, "COPY failed: file not found", 0.1)
        if dockerfile in self.down:
            return RunResult(False, -1, "dial tcp: i/o timeout", 0.1, infra=True)
        return RunResult(True, 0, f"{address.split(':', 1)[0]}@{DIGEST}", 0.1)

    async def crane(self, args: Sequence[str], ref: str, auth: tuple[str, str] | None) -> RunResult:
        self.crane_calls.append(tuple(args))
        if args[0] == "digest":
            log = DIGEST if self.cached else self.lookup
            return RunResult(self.cached, 0 if self.cached else 1, log, 0)
        return RunResult(True, 0, "", 0.1)

    async def cosign(self, args: Sequence[str], ref: str, access: CosignAccess) -> RunResult:
        return RunResult(True, 0, "", 0.1)


SIGNED = {
    "signature": Enforcement.BLOCK,
    "signer": SignerIdentity("acme/hermes-engine", "acme/loja"),
}


def _repo(tmp_path: Path) -> Path:
    for target in (API, WEB):
        (tmp_path / target.path).mkdir(parents=True)
        (tmp_path / target.dockerfile).write_text("FROM scratch\n")
    (tmp_path / LIB.path).mkdir(parents=True)
    return tmp_path


def _go(runner: FakeRunner, root: Path, opts: ExecOptions, enforcement=ENFORCEMENT):  # type: ignore[no-untyped-def]
    waves = [[LIB], [API, WEB]]
    return asyncio.run(_images_or_build(runner, root, waves, enforcement, opts))  # type: ignore[arg-type]


def test_pr_builds_every_image_without_pushing_and_skips_libs(tmp_path: Path) -> None:
    runner = FakeRunner()
    opts = ExecOptions(
        product="loja", head_sha=SHA, registry="ghcr.io/acme", repo="acme/loja", token="t"
    )
    artifacts, reused, judged = _go(runner, _repo(tmp_path), opts)
    assert runner.built == [API.dockerfile, WEB.dockerfile]
    assert (runner.published, runner.crane_calls, artifacts, reused) == ([], [], [], frozenset())
    assert [(g.gate, g.target, g.status) for g, _ in judged] == [
        (Gate.BUILD, "api", CheckStatus.PASSED),
        (Gate.BUILD, "web", CheckStatus.PASSED),
    ]
    assert all(f is None for _, f in judged)


def test_build_failure_is_a_non_waivable_bld001_block(tmp_path: Path) -> None:
    runner = FakeRunner(fail=frozenset({WEB.dockerfile}))
    opts = ExecOptions(product="loja", head_sha=SHA)
    _, _, judged = _go(runner, _repo(tmp_path), opts)
    (ok_gate, ok), (gate, finding) = judged
    assert (ok_gate.status, ok) == (CheckStatus.PASSED, None)
    assert gate.status is CheckStatus.FAILED
    assert finding is not None
    assert (finding.rule_id, finding.severity, finding.location) == (
        "BLD001",
        Severity.BLOCK,
        "web",
    )
    assert not finding.waivable
    assert "COPY failed" in finding.message
    assert "docker build -f apps/loja/web/Dockerfile ." in finding.fix
    assert reproduce_command(WEB) == "docker build -f apps/loja/web/Dockerfile ."


def test_build_gate_off_builds_nothing(tmp_path: Path) -> None:
    runner = FakeRunner()
    opts = ExecOptions(product="loja", head_sha=SHA)
    _, _, judged = _go(runner, _repo(tmp_path), opts, {Gate.BUILD: Enforcement.OFF})
    assert (runner.built, judged) == ([], [])


def test_trusted_push_publishes_as_before_and_does_not_dry_build(tmp_path: Path) -> None:
    runner = FakeRunner()
    opts = ExecOptions(
        product="loja",
        head_sha=SHA,
        registry="ghcr.io/acme",
        repo="acme/loja",
        publish=True,
        token="t",
        hashes={"api": "d" * 40},
        **SIGNED,  # type: ignore[arg-type]
    )
    artifacts, reused, judged = _go(runner, _repo(tmp_path), opts)
    assert runner.built == []
    assert judged == []
    assert runner.crane_calls[0] == ("digest", f"ghcr.io/acme/loja/api:hash-{'d' * 40}")
    assert [d for d, _ in runner.published] == [API.dockerfile, WEB.dockerfile]
    assert [a.target for a in artifacts] == ["api", "web"]
    assert reused == frozenset()


def test_trusted_push_reuses_cached_image_without_building(tmp_path: Path) -> None:
    runner = FakeRunner(cached=True)
    opts = ExecOptions(
        product="loja",
        head_sha=SHA,
        registry="ghcr.io/acme",
        repo="acme/loja",
        publish=True,
        token="t",
        hashes={"api": "d" * 40, "web": "e" * 40},
        **SIGNED,  # type: ignore[arg-type]
    )
    artifacts, reused, _ = _go(runner, _repo(tmp_path), opts)
    assert (runner.built, runner.published) == ([], [])
    assert reused == frozenset({"api", "web"})
    assert all(a.digest == DIGEST for a in artifacts)


def _push() -> ExecOptions:
    return ExecOptions(
        product="loja",
        head_sha=SHA,
        registry="ghcr.io/acme",
        repo="acme/loja",
        publish=True,
        token="t",
        hashes={"api": "d" * 40, "web": "e" * 40},
        **SIGNED,  # type: ignore[arg-type]
    )


def _finding(judged: list[tuple[GateResult, Finding | None]]) -> Finding:
    (found,) = [f for _, f in judged if f is not None]
    return found


def test_registry_down_in_the_pr_is_infrastructure_not_the_dockerfile(tmp_path: Path) -> None:
    runner = FakeRunner(down=frozenset({WEB.dockerfile}))
    opts = ExecOptions(product="loja", head_sha=SHA)
    _, _, judged = _go(runner, _repo(tmp_path), opts)
    found = _finding(judged)
    assert (found.rule_id, found.severity, found.location) == ("INF001", Severity.BLOCK, "web")
    assert "Dockerfile" not in found.fix
    assert exit_code_for([found]) is ExitCode.INFRASTRUCTURE_ERROR
    assert judged[1][0].status is CheckStatus.ERROR


def test_infrastructure_of_a_gate_that_only_observes_is_a_warning(tmp_path: Path) -> None:
    runner = FakeRunner(down=frozenset({WEB.dockerfile}))
    opts = ExecOptions(product="loja", head_sha=SHA)
    _, _, judged = _go(runner, _repo(tmp_path), opts, {Gate.BUILD: Enforcement.OBSERVE})
    assert _finding(judged).severity is Severity.WARN


def test_broken_dockerfile_on_main_is_bld001(tmp_path: Path) -> None:
    runner = FakeRunner(fail=frozenset({API.dockerfile}))
    artifacts, _, judged = _go(runner, _repo(tmp_path), _push())
    assert (_finding(judged).rule_id, artifacts) == ("BLD001", [])


def test_registry_down_on_push_keeps_what_was_published(tmp_path: Path) -> None:
    runner = FakeRunner(down=frozenset({WEB.dockerfile}))
    artifacts, _, judged = _go(runner, _repo(tmp_path), _push())
    assert [a.target for a in artifacts] == ["api"]
    assert _finding(judged).rule_id == "INF001"


def test_registry_error_on_cache_lookup_does_not_rebuild(tmp_path: Path) -> None:
    runner = FakeRunner(lookup="unexpected status code 503 Service Unavailable")
    artifacts, _, judged = _go(runner, _repo(tmp_path), _push())
    assert (runner.published, artifacts) == ([], [])
    assert _finding(judged).rule_id == "INF001"


def test_denied_lookup_is_a_package_that_does_not_exist_yet(tmp_path: Path) -> None:
    runner = FakeRunner(lookup="DENIED: requested access to the resource is denied")
    artifacts, _, judged = _go(runner, _repo(tmp_path), _push())
    assert (len(artifacts), judged) == (2, [])
