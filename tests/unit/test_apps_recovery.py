"""``hermes apps``: criação interrompida não perde a chave, e App existente pode ser registrado."""

import json
import os
import stat
from pathlib import Path
from typing import Any

import pytest

from hermes.adapters import app_setup
from hermes.adapters.app_setup import AppKey, AppStore, AppTimeoutError
from hermes.adapters.github import GitHubClient, GitHubError
from hermes.domain.github_apps import AppSpec
from hermes.entrypoints import apps_commands
from hermes.entrypoints.cli import main
from hermes.services.apps import AppSource, KeyLostError, create_app, register_app
from tests.unit.test_apps import DATA, NEVER, ORG_YML, _source, _spec

SPEC: AppSpec = _spec()


@pytest.fixture
def store(tmp_path: Path) -> AppStore:
    return AppStore(tmp_path / "acme")


def _create(store: AppStore, source: AppSource) -> None:
    create_app(store, SPEC, "acme", source)


def _saved(store: AppStore) -> bool:
    key = store.load("entrega")
    return key is not None and key.app_id == 7 and key.pem.read_text() == "SEGREDO"


# ---------------------------------------------------------------- criação interrompida


@pytest.mark.parametrize("status", [None, 403, 429, 502])
def test_passing_failure_keeps_the_code_for_the_next_run(
    store: AppStore, status: int | None
) -> None:
    with pytest.raises(GitHubError, match="rode o criar de novo"):
        _create(store, _source(GitHubError("caiu", status)))
    code = store.root / "entrega.codigo"
    assert stat.S_IMODE(code.stat().st_mode) == 0o600
    source = AppSource(lambda _: pytest.fail("abriu o navegador de novo"), lambda _c: DATA)
    _create(store, source)
    assert _saved(store)
    assert not code.exists()


def test_process_killed_after_the_browser_is_resumed(store: AppStore) -> None:
    with pytest.raises(KeyboardInterrupt):
        _create(store, _source(KeyboardInterrupt()))
    _create(store, AppSource(NEVER.ask, lambda _c: DATA))
    assert _saved(store)


def test_code_already_used_explains_how_to_recover(store: AppStore) -> None:
    """A troca aconteceu no GitHub, mas a resposta se perdeu."""
    with pytest.raises(KeyLostError) as error:
        _create(store, _source(GitHubError("HTTP 404", 404)))
    text = str(error.value)
    assert "organizations/acme/settings/apps" in text
    assert "hermes apps registrar acme" in text
    assert store.code("entrega") is None
    _create(store, _source())  # o App não existia: o próximo criar recomeça


def test_expired_code_is_not_tried_nor_replaced_by_a_new_app(store: AppStore) -> None:
    store.save_code("entrega", "abcdefgh")
    path = store.root / "entrega.codigo"
    path.write_text(json.dumps({"codigo": "abcdefgh", "em": 0}))
    with pytest.raises(KeyLostError, match="registrar"):
        _create(store, NEVER)
    _create(store, _source())
    assert _saved(store)


@pytest.mark.parametrize("step", range(1, 4))
def test_crash_at_any_write_is_finished_by_the_next_run(
    store: AppStore, monkeypatch: pytest.MonkeyPatch, step: int
) -> None:
    """Escritas: o que o GitHub devolveu (inteiro), a chave e a identidade."""
    store.save_code("entrega", "abcdefgh")
    real, calls = app_setup._replace, 0

    def fail(path: Path, text: str) -> None:
        nonlocal calls
        calls += 1
        if calls == step:
            raise OSError("queda simulada")
        real(path, text)

    monkeypatch.setattr(app_setup, "_replace", fail)
    with pytest.raises(OSError, match="queda"):
        _create(store, AppSource(NEVER.ask, lambda _c: DATA))
    monkeypatch.setattr(app_setup, "_replace", real)
    if step == 1:  # nada gravado: o código ainda está lá, e o GitHub diz que já foi usado
        with pytest.raises(KeyLostError):
            _create(store, AppSource(NEVER.ask, _source(GitHubError("x", 404)).convert))
        return
    _create(store, NEVER)
    assert _saved(store)
    assert sorted(os.listdir(store.root)) == ["entrega.json", "entrega.pem"]


def test_key_without_the_app_id_is_never_replaced_by_a_new_app(store: AppStore) -> None:
    """Pasta deixada pela metade por uma versão anterior."""
    store.root.mkdir()
    (store.root / "entrega.pem").write_text("SEGREDO")
    with pytest.raises(KeyLostError, match=r"entrega\.pem"):
        _create(store, NEVER)


def _cli(tmp_path: Path, *args: str) -> int:
    config = tmp_path / "hermes-org.yml"
    config.write_text(ORG_YML)
    common = ["--config", str(config), "--chaves", str(tmp_path / "k"), "--app", "entrega"]
    return main(["apps", args[0], "acme", *common, *args[1:]])


@pytest.mark.parametrize("error", [AppTimeoutError("ninguém confirmou"), KeyboardInterrupt()])
def test_cli_explains_an_interruption_in_the_browser(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    error: BaseException,
) -> None:
    def interrupt(*_: object) -> str:
        raise error

    monkeypatch.setattr(apps_commands, "wait_for_code", interrupt)
    assert _cli(tmp_path, "criar") == 2
    assert "hermes apps registrar acme" in capsys.readouterr().err


# ---------------------------------------------------------------- registrar


class _App(GitHubClient):
    app: Any = None

    def get(self, path: str) -> Any:
        assert path == "/app"
        return self.app


def _app(**over: Any) -> dict[str, Any]:
    owner = {"login": "Acme"}
    base = {"id": 7, "slug": "hermes-entrega", "client_id": "c", "name": "Hermes Entrega"}
    return {**base, "owner": owner, "permissions": dict(SPEC.permissions), **over}


@pytest.fixture
def pem(tmp_path: Path) -> Path:
    path = tmp_path / "baixada.pem"
    path.write_text("SEGREDO")
    return path


def _register(store: AppStore, key: AppKey | None, **app: Any) -> list[str]:
    client = _App("j")
    client.__dict__["app"] = _app(**app)
    return register_app(store, SPEC, "acme", key, lambda _k: client)


def test_existing_app_is_registered_after_github_accepts_the_key(
    store: AppStore, pem: Path
) -> None:
    lines = _register(store, AppKey(7, pem))
    assert _saved(store)
    assert "SEGREDO" not in "".join(lines)
    assert stat.S_IMODE((store.root / "entrega.pem").stat().st_mode) == 0o600
    _create(store, NEVER)


@pytest.mark.parametrize("over", [{"id": 8}, {"owner": {"login": "outra"}}, {"owner": None}])
def test_key_of_another_app_or_org_is_refused(
    store: AppStore, pem: Path, over: dict[str, Any]
) -> None:
    with pytest.raises(ValueError, match="não é do App 7 da org acme"):
        _register(store, AppKey(7, pem), **over)
    assert store.load("entrega") is None


def test_registered_app_is_never_swapped(store: AppStore, pem: Path) -> None:
    _register(store, AppKey(7, pem))
    with pytest.raises(ValueError, match="já registrado com o App ID 7"):
        _register(store, AppKey(8, pem), id=8)
    pem.write_text("OUTRA")
    with pytest.raises(FileExistsError):
        _register(store, AppKey(7, pem))
    assert _saved(store)


def test_renamed_app_only_updates_the_name(store: AppStore, pem: Path) -> None:
    _register(store, AppKey(7, pem))
    lines = _register(store, None, slug="acme-entrega", name="Acme Entrega")
    assert "(antes hermes-entrega)" in lines[0]
    assert store.info("entrega")["slug"] == "acme-entrega"
    assert _saved(store)


def test_wrong_permissions_are_said(store: AppStore, pem: Path) -> None:
    lines = _register(store, AppKey(7, pem), permissions={"metadata": "read"})
    assert any("permissões (App) diferem" in line for line in lines)


def test_orphan_key_can_be_registered_in_place(store: AppStore) -> None:
    store.root.mkdir()
    path = store.root / "entrega.pem"
    path.write_text("SEGREDO")
    _register(store, AppKey(7, path))
    assert _saved(store)


def test_cli_registers(
    tmp_path: Path,
    pem: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    client = _App("j")
    client.__dict__["app"] = _app()
    monkeypatch.setattr(apps_commands, "app_client", lambda _k: client)
    assert _cli(tmp_path, "registrar") == 2  # nada registrado e nada informado
    assert _cli(tmp_path, "registrar", "--id", "7") == 2
    assert _cli(tmp_path, "registrar", "--id", "7", "--pem", str(pem)) == 0
    assert "apague o original" in capsys.readouterr().out
    assert _cli(tmp_path, "registrar") == 0
