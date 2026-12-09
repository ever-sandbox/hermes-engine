"""A imagem da linha nunca vira imagem da main: só o alvo dela, sem cache por conteúdo."""

import asyncio
from pathlib import Path
from typing import Any

import pytest

from hermes.adapters.containers import RunResult
from hermes.contracts.report import HermesReport
from hermes.domain.targets import Target
from hermes.entrypoints import platform_commands
from hermes.entrypoints.cli import main
from hermes.services import ci_run
from hermes.services.execute import ExecOptions, ExecOutcome, _images
from tests.integration.maintenance_repo import HERMES_YML, Repo
from tests.integration.test_maintenance_cli import _push, _root, repo

__all__ = ["_root", "repo"]


def _options(repo: Repo, monkeypatch: pytest.MonkeyPatch) -> ExecOptions:
    seen: list[ExecOptions] = []

    def execute(_root: Path, _waves: Any, _gates: Any, opts: ExecOptions) -> ExecOutcome:
        seen.append(opts)
        return ExecOutcome((), (), ())

    monkeypatch.setattr(ci_run, "execute_plan", execute)
    report = str(repo.root.parent / "hermes-report.json")
    args = ["ci", "--repo", str(repo.root), "--report", report, "--execute"]
    main([*args, "--registry", "ghcr.io/acme"])
    assert HermesReport.model_validate_json(Path(report).read_text()).plan.targets
    (opts,) = seen
    return opts


def test_line_push_publishes_only_its_target_without_the_cache(
    repo: Repo, monkeypatch: pytest.MonkeyPatch
) -> None:
    _push(repo, monkeypatch)
    opts = _options(repo, monkeypatch)
    assert opts.publish
    assert opts.publish_only == frozenset({"api"})
    assert opts.hashes == {}


def test_unprotected_line_never_publishes(repo: Repo, monkeypatch: pytest.MonkeyPatch) -> None:
    repo.gh.rules.clear()  # type: ignore[attr-defined]
    _push(repo, monkeypatch)
    assert not _options(repo, monkeypatch).publish


def test_line_push_with_the_feature_off_never_publishes(
    repo: Repo, monkeypatch: pytest.MonkeyPatch
) -> None:
    off = HERMES_YML.replace("  linhas_de_manutencao: true\n", "")
    repo.on("main", "chore: desliga", {"hermes.yml": off})
    _push(repo, monkeypatch)
    opts = _options(repo, monkeypatch)
    assert (opts.publish, opts.publish_only) == (False, None)


class _Runner:
    def __init__(self) -> None:
        self.published: list[str] = []

    async def publish_image(self, dockerfile: str, *_: Any) -> RunResult:
        self.published.append(dockerfile)
        return RunResult(True, 0, "ghcr.io/acme/x@sha256:" + "1" * 64, 0)

    async def crane(self, *_: Any) -> Any:
        return RunResult(False, 1, "MANIFEST_UNKNOWN", 0)


def test_publish_only_skips_the_other_targets(tmp_path: Path) -> None:
    targets = [Target(n, f"apps/{n}", "dotnet") for n in ("api", "web")]
    for target in targets:
        file = tmp_path / target.dockerfile
        file.parent.mkdir(parents=True)
        file.write_text("FROM scratch\n")
    runner = _Runner()
    opts = ExecOptions(
        product="loja",
        head_sha="a" * 40,
        registry="ghcr.io/acme",
        publish=True,
        username="x",
        token="x",
        publish_only=frozenset({"api"}),
        repo="acme/loja",
    )
    artifacts, _, _ = asyncio.run(_images(runner, tmp_path, targets, opts))  # type: ignore[arg-type]
    assert [a.target for a in artifacts] == ["api"]
    assert runner.published == [targets[0].dockerfile]


def test_record_of_the_pr_itself_only_counts_with_lines_on(
    repo: Repo, monkeypatch: pytest.MonkeyPatch
) -> None:
    for enabled in (True, False):
        seen: list[Any] = []

        def digests(_repo: Any, _base: Any, head: Any, seen: list[Any] = seen) -> dict[str, str]:
            seen.append(head)
            return {}

        monkeypatch.setattr(ci_run, "line_digests", digests)
        monkeypatch.setattr(ci_run, "promoted_refs", lambda *_: [("api", "x@sha256:1")])
        monkeypatch.setattr(platform_commands, "line_checks_enabled", lambda *_, on=enabled: on)
        _push(repo, monkeypatch)
        _options(repo, monkeypatch)
        assert (seen[0] is not None) is enabled
