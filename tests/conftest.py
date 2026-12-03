"""Os testes não herdam o ambiente do Actions em que o próprio CI roda."""

import os

import pytest


@pytest.fixture(autouse=True)
def _no_actions_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in list(os.environ):
        if name.startswith(("HERMES_", "GITHUB_")) or name == "GH_TOKEN":
            monkeypatch.delenv(name)
