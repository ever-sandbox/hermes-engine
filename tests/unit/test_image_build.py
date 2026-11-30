import asyncio
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

from hermes.adapters.containers import RunResult
from hermes.domain.findings import Severity
from hermes.domain.levels import Enforcement, Gate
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
    cached: bool = False
    built: list[str] = field(default_factory=list)
    published: list[tuple[str, str]] = field(default_factory=list)
    crane_calls: list[tuple[str, ...]] = field(default_factory=list)

    async def build_image(self, dockerfile: str) -> RunResult:
        self.built.append(dockerfile)
        if dockerfile in self.fail:
            return RunResult(False, 1, "step 3/5\nCOPY failed: file not found", 0.1)
        return RunResult(True, 0, "", 0.1)

    async def publish_image(self, dockerfile: str, address: str, username: str, token: str) -> str:
        self.published.append((dockerfile, address))
        return f"{address.split(':', 1)[0]}@{DIGEST}"

    async def crane(self, args: Sequence[str], ref: str, auth: tuple[str, str] | None) -> RunResult:
        self.crane_calls.append(tuple(args))
        if args[0] == "digest":
            return RunResult(self.cached, 0 if self.cached else 1, DIGEST if self.cached else "", 0)
        return RunResult(True, 0, "", 0.1)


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
    opts = ExecOptions(product="loja", head_sha=SHA, registry="ghcr.io/acme", token="t")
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
        publish=True,
        token="t",
        hashes={"api": "d" * 40},
    )
    artifacts, reused, judged = _go(runner, _repo(tmp_path), opts)
    assert runner.built == []
    assert judged == []
    assert runner.crane_calls[0] == ("digest", f"ghcr.io/acme/api:hash-{'d' * 40}")
    assert [d for d, _ in runner.published] == [API.dockerfile, WEB.dockerfile]
    assert [a.target for a in artifacts] == ["api", "web"]
    assert reused == frozenset()


def test_trusted_push_reuses_cached_image_without_building(tmp_path: Path) -> None:
    runner = FakeRunner(cached=True)
    opts = ExecOptions(
        product="loja",
        head_sha=SHA,
        registry="ghcr.io/acme",
        publish=True,
        token="t",
        hashes={"api": "d" * 40, "web": "e" * 40},
    )
    artifacts, reused, _ = _go(runner, _repo(tmp_path), opts)
    assert (runner.built, runner.published) == ([], [])
    assert reused == frozenset({"api", "web"})
    assert all(a.digest == DIGEST for a in artifacts)
