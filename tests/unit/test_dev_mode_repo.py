"""Modo desenvolvimento no repo (ADR 0022): só com permissão da org, com prazo."""

from datetime import date, timedelta

from hermes.domain.dev_mode import DevModeSources, effective_dev_mode
from hermes.services.scaffold import InitOptions, render_files

TODAY = date(2026, 11, 30)
SOON = TODAY + timedelta(days=30)


def _codes(src: DevModeSources) -> tuple[bool, list[str]]:
    active, findings = effective_dev_mode(src, TODAY)
    return active, [f.rule_id for f in findings]


def test_repo_dev_mode_needs_org_permission() -> None:
    assert _codes(DevModeSources(repo=SOON)) == (False, ["DEV004"])


def test_repo_dev_mode_when_allowed() -> None:
    active, codes = _codes(DevModeSources(repo=SOON, repo_allowed=True))
    assert (active, codes) == (True, ["DEV001"])


def test_repo_dev_mode_expired_or_too_long() -> None:
    expired = DevModeSources(repo=TODAY - timedelta(days=1), repo_allowed=True)
    too_long = DevModeSources(repo=TODAY + timedelta(days=91), repo_allowed=True)
    assert _codes(expired) == (False, ["DEV002"])
    assert _codes(too_long) == (False, ["DEV003"])


def test_org_dev_mode_wins() -> None:
    assert _codes(DevModeSources(org=SOON, repo=SOON)) == (True, ["DEV001"])


def test_nothing_declared() -> None:
    assert _codes(DevModeSources(repo_allowed=True)) == (False, [])


def test_repo_message_explains_how_to_leave() -> None:
    _, findings = effective_dev_mode(DevModeSources(repo=SOON, repo_allowed=True), TODAY)
    assert "hermes.yml" in findings[0].fix


def test_init_starts_in_dev_mode() -> None:
    files = render_files(InitOptions("loja", "acme/engine", "hermes/v1.0.0", dev_until=SOON))
    assert f"modo_dev:\n  expira: {SOON.isoformat()}" in files["hermes.yml"]


def test_init_without_dev_mode() -> None:
    files = render_files(InitOptions("loja", "acme/engine", "hermes/v1.0.0"))
    assert "modo_dev:" not in files["hermes.yml"]
