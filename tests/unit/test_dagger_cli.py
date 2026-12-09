import stat
from pathlib import Path

from dagger._engine._version import CLI_VERSION

from hermes.adapters.dagger_cli import CLI_ENV as VAR
from hermes.adapters.dagger_cli import use_local_cli


def _fake_dagger(folder: Path, version: str) -> Path:
    cli = folder / "dagger"
    banner = f"dagger v{version} (registry.dagger.io/engine:v{version}) linux/amd64"
    cli.write_text(f'#!/bin/sh\necho "{banner}"\n')
    cli.chmod(cli.stat().st_mode | stat.S_IEXEC)
    return cli


def test_dagger_on_path_with_pinned_version_skips_download(tmp_path: Path) -> None:
    cli = _fake_dagger(tmp_path, CLI_VERSION)
    env = {"PATH": str(tmp_path)}
    assert use_local_cli(CLI_VERSION, env) == str(cli)
    assert env[VAR] == str(cli)


def test_dagger_on_path_with_other_version_is_ignored(tmp_path: Path) -> None:
    _fake_dagger(tmp_path, "0.1.0")
    env = {"PATH": str(tmp_path)}
    assert use_local_cli(CLI_VERSION, env) is None
    assert VAR not in env


def test_without_dagger_on_path_the_sdk_downloads(tmp_path: Path) -> None:
    env = {"PATH": str(tmp_path)}
    assert use_local_cli(CLI_VERSION, env) is None
    assert VAR not in env


def test_variable_already_set_wins(tmp_path: Path) -> None:
    _fake_dagger(tmp_path, CLI_VERSION)
    env = {"PATH": str(tmp_path), VAR: "/opt/dagger"}
    assert use_local_cli(CLI_VERSION, env) == "/opt/dagger"
    assert env[VAR] == "/opt/dagger"
