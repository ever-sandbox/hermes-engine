"""Os testes não herdam o ambiente do Actions em que rodam."""

import pytest


@pytest.fixture(autouse=True)
def _outside_actions(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("GITHUB_ACTIONS", "HERMES_SEM_ORG", "HERMES_ENGINE_REPO"):
        monkeypatch.delenv(name, raising=False)
