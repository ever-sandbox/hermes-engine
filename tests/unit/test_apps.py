"""``hermes apps``: nomes, manifesto, retorno do navegador, chaves e conferência."""

import html
import json
import re
import stat
import subprocess
import threading
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

import pytest

from hermes.adapters import app_setup
from hermes.adapters.app_setup import AppStore, AppTimeoutError, app_client, convert, wait_for_code
from hermes.adapters.github import GitHubClient, GitHubError
from hermes.domain.github_apps import APPS, AppSpec, app_specs, manifest, name_problem
from hermes.entrypoints import apps_commands
from hermes.entrypoints.cli import main
from hermes.services import apps as service
from hermes.services.apps import AppSource, check_app, create_app

GOVERNED = ("hermes-engine", "loja", "pagamentos")
DATA = {"id": 7, "slug": "hermes-entrega", "client_id": "c", "pem": "SEGREDO"}
ORG_YML = """version: 1
engine: {repo: acme/hermes-engine, ref: hermes/v0.3.0}
registry: ghcr.io/acme
aprovadores_padrao: [acme*plataforma]
governanca: {repositorios: [hermes-engine, loja]}
"""


def _spec(key: str = "entrega", **kw: Any) -> AppSpec:
    return next(s for s in app_specs(GOVERNED, "acme/hermes-engine", **kw) if s.key == key)


def test_default_names_do_not_mention_the_org() -> None:
    names = [s.name for s in app_specs(GOVERNED, "acme/hermes-engine")]
    assert names == ["Hermes Entrega", "Hermes Governanca", "Hermes Leitura"]
    assert all(name_problem(n) is None for n in names)


def test_names_can_be_chosen() -> None:
    assert _spec(prefix="Acme CICD").name == "Acme CICD Entrega"
    assert _spec(prefix="X", names={"entrega": "Robo"}).name == "Robo"


@pytest.mark.parametrize("name", ["", " x", "x" * 35, "Governança", "a\nb"])
def test_invalid_names(name: str) -> None:
    assert name_problem(name)


def test_delivery_never_reaches_engine_or_org_repo() -> None:
    assert _spec().repos == ("loja", "pagamentos")
    assert _spec(delivery=[".github", "hermes-engine", "loja"]).repos == ("loja",)
    assert _spec("leitura").repos == (".github", "hermes-engine")  # engine privado ou interno
    assert "administration" not in _spec().permissions


def test_manifest_is_private_and_without_webhook() -> None:
    data = manifest(_spec(), "https://github.com/acme", "http://127.0.0.1/volta")
    assert data["public"] is False
    assert data["hook_attributes"] == {"url": "https://example.invalid/", "active": False}
    assert data["default_permissions"] == dict(_spec().permissions)


def _get(url: str) -> tuple[int, str]:
    try:
        with urllib.request.urlopen(url, timeout=5) as r:  # noqa: S310 - servidor local
            return r.status, r.read().decode()
    except urllib.error.HTTPError as error:
        return error.code, ""


def test_browser_return_needs_the_state() -> None:
    seen: list[Any] = []

    def visit(base: str) -> None:
        page = _get(base)[1]
        match = re.search(r"state=([\w-]+)", page)
        value = re.search(r'value="([^"]*)"', page)
        assert match is not None
        assert value is not None
        seen.append(json.loads(html.unescape(value[1]))["redirect_url"])
        bad = ("state=x&code=abcdefgh", "code=abcdefgh", f"state={match[1]}&code=../x")
        seen.extend(_get(f"{base}volta?{q}")[0] for q in (*bad, "state=%C3%A9&code=abcdefgh"))
        _get(f"{base}volta?state={match[1]}&code=abcdefgh123")

    def open_url(url: str) -> None:
        threading.Thread(target=visit, args=(url,)).start()

    code = wait_for_code("acme", lambda back: manifest(_spec(), "h", back), open_url, 10)
    assert code == "abcdefgh123"
    assert seen[0].startswith("http://127.0.0.1:")
    assert seen[1:] == [400, 400, 400, 400]


def test_nobody_confirms() -> None:
    with pytest.raises(AppTimeoutError):
        wait_for_code("acme", lambda b: manifest(_spec(), "h", b), lambda _: None, 0)


def test_conversion_error_hides_the_code(monkeypatch: pytest.MonkeyPatch) -> None:
    def fail(self: GitHubClient, method: str, path: str, body: Any = None) -> Any:
        raise GitHubError(f"{method} {path}", 404)

    monkeypatch.setattr(GitHubClient, "call", fail)
    with pytest.raises(GitHubError) as error:
        convert("CODIGO123")
    assert "CODIGO123" not in str(error.value)


def _source(*answers: Any) -> AppSource:
    """Confirmação no navegador sempre certa; ``convert`` responde (ou falha com) ``answers``."""
    left = list(answers or (DATA,))

    def convert(_code: str) -> Any:
        answer = left.pop(0)
        if isinstance(answer, BaseException):
            raise answer
        return answer

    return AppSource(lambda _: "abcdefgh", convert)


NEVER = AppSource(lambda _: pytest.fail("recriou"), lambda _: pytest.fail("recriou"))


def test_key_is_private_and_never_overwritten(tmp_path: Path) -> None:
    store = AppStore(tmp_path / "acme")
    lines, url = create_app(store, _spec(), "acme", _source())
    pem = tmp_path / "acme/entrega.pem"
    assert stat.S_IMODE(pem.stat().st_mode) == 0o600
    assert stat.S_IMODE(pem.parent.stat().st_mode) == 0o700
    assert "SEGREDO" not in "".join(lines)
    assert url == "https://github.com/apps/hermes-entrega/installations/new"
    assert create_app(store, _spec(), "acme", NEVER)[1] is None
    with pytest.raises(FileExistsError):
        store.save("entrega", {**DATA, "pem": "OUTRA"})
    assert pem.read_text() == "SEGREDO"


class FakeApp(GitHubClient):
    real: Any = None

    def get(self, path: str) -> Any:
        return self.real.get(path.split("?", maxsplit=1)[0])

    def call(self, method: str, path: str, body: Any = None) -> Any:
        self.real.setdefault("calls", []).append((method, path))
        return {"token": "t"}


def _check(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, **over: Any) -> tuple[list[str], Any]:
    store = AppStore(tmp_path / "acme")
    if store.load("entrega") is None:
        store.save("entrega", DATA)
    perms = over.get("perms", dict(_spec().permissions))
    installation = {
        "id": 9,
        "permissions": perms,
        "repository_selection": over.get("selection", "selected"),
        "suspended_at": over.get("suspended"),
    }
    real: dict[str, Any] = {
        "/app": {"permissions": perms},
        "/orgs/acme/installation": None if over.get("missing") else installation,
        "/installation/repositories": {
            "repositories": [{"name": n} for n in over.get("repos", ("loja", "pagamentos"))]
        },
    }
    monkeypatch.setattr(FakeApp, "real", real)
    monkeypatch.setattr(service, "GitHubClient", FakeApp)
    return check_app(store, _spec(), "acme", lambda _: FakeApp("j")), real


def test_matching_app_passes_and_revokes_the_token(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    problems, real = _check(tmp_path, monkeypatch)
    assert problems == []
    assert real["calls"][-1] == ("DELETE", "/installation/token")


@pytest.mark.parametrize(
    ("over", "text"),
    [
        ({"perms": {**APPS[0].permissions, "administration": "write"}}, "administration"),
        ({"perms": {"metadata": "read"}}, "contents: nenhuma"),
        ({"repos": ("loja", "pagamentos", "hermes-engine")}, "a mais em hermes-engine"),
        ({"repos": ("loja",)}, "falta instalar em pagamentos"),
        ({"selection": "all"}, "todos os repositórios"),
        ({"suspended": "2026-01-01"}, "suspensa"),
        ({"missing": True}, "não está instalado"),
    ],
)
def test_differences_are_reported(
    over: dict[str, Any], text: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert text in "\n".join(_check(tmp_path, monkeypatch, **over)[0])


def test_app_not_created(tmp_path: Path) -> None:
    found = check_app(AppStore(tmp_path), _spec(), "acme", lambda _: pytest.fail("chamou"))
    assert found == ["entrega: ainda não criado"]


def test_jwt_is_signed_by_the_key(tmp_path: Path) -> None:
    pem = tmp_path / "k.pem"
    subprocess.run(["openssl", "genrsa", "-out", str(pem), "2048"], capture_output=True, check=True)
    token = app_client(app_setup.AppKey(7, pem)).token
    assert token.count(".") == 2
    with pytest.raises(ValueError, match="openssl"):
        app_client(app_setup.AppKey(7, tmp_path / "nao-existe.pem"))


def _cli(tmp_path: Path, *extra: str) -> int:
    config = tmp_path / "hermes-org.yml"
    config.write_text(ORG_YML)
    args = ["apps", "criar", "acme", "--config", str(config), "--chaves", str(tmp_path / "k")]
    return main([*args, *extra])


def test_cli_creates_with_the_chosen_name(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    names: list[str] = []

    def code(_org: str, make: Any, _open: Any) -> str:
        names.append(make("http://127.0.0.1/volta")["name"])
        return "abcdefgh"

    monkeypatch.setattr(apps_commands, "wait_for_code", code)
    monkeypatch.setattr(apps_commands, "convert", lambda _: DATA)
    monkeypatch.setattr(apps_commands.webbrowser, "open", lambda _: True)
    assert _cli(tmp_path, "--app", "entrega", "--nome", "entrega=Robo") == 0
    assert _cli(tmp_path, "--app", "leitura", "--prefixo", "Acme") == 0
    assert names == ["Robo", "Acme Leitura"]
    assert (tmp_path / "k/acme/entrega.pem").is_file()


@pytest.mark.parametrize(
    "extra", [["--nome", "outro=X"], ["--nome", "entrega"], ["--prefixo", "é"]]
)
def test_cli_refuses_bad_names(extra: list[str], tmp_path: Path) -> None:
    assert _cli(tmp_path, *extra) == 2


def test_cli_refuses_a_strange_org(tmp_path: Path) -> None:
    config = tmp_path / "o.yml"
    config.write_text(ORG_YML)
    assert main(["apps", "criar", "../x", "--config", str(config)]) == 2
