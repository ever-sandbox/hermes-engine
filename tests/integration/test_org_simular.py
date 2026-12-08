"""``hermes org simular`` contra um GitHub em memória (ADR 0036, §5): só lê, resultado no PR."""

import base64
import json
from collections.abc import Mapping
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest

from hermes.contracts.schemas import render_schema
from hermes.domain.findings import ExitCode
from hermes.domain.org_simulation import Verdict
from hermes.domain.org_simulation_text import MARKER
from hermes.entrypoints import org_commands
from hermes.entrypoints.cli import main
from hermes.services.org_simulation import SimulationRequest, org_version, simulate
from tests.unit.fake_hub import FakeHub

ENGINE = "acme/hermes-engine"
ORG = """version: 1
engine: {repo: acme/hermes-engine, ref: hermes/v0.41.0}
registry: ghcr.io/acme
aprovadores_padrao: [lia]
governanca: {repositorios: [loja]}
"""
CALLER = "jobs:\n  ci:\n    uses: acme/hermes-engine/.github/workflows/ci.yml@{ref}\n"
NOW = int(datetime(2026, 12, 8, 12, tzinfo=UTC).timestamp())
_DAY = 86_400


def _yml(product: str, level: str, ref: str) -> str:
    return (
        f"version: 2\nproduto: {product}\nciclo:\n  ambientes:\n"
        "    - {nome: dev, automatico: true}\n"
        "    - {nome: prod, promove_de: dev, producao: true}\n"
        f"seguranca: {{nivel: {level}}}\nengine: {{ref: {ref}}}\n"
    )


REPOS: dict[str, dict[str, str]] = {
    # engine novo, PR grande na main: com trunk.modo block ficaria vermelho pela estimativa
    "loja": {"hermes.yml": _yml("loja", "bronze", "hermes/v0.41.0")},
    # engine antigo: o schema dele não conhece trunk (contrato estrito) -> vermelho certo
    "api": {"hermes.yml": _yml("api", "bronze", "hermes/v0.30.0")},
    # pede wood: com o piso subindo para bronze vira POL001
    "web": {"hermes.yml": _yml("web", "wood", "hermes/v0.41.0")},
    "sem-hermes": {"README.md": "oi"},
}


def _content(text: str) -> dict[str, str]:
    return {"sha": "s", "content": base64.b64encode(text.encode()).decode()}


def _iso(at: int) -> str:
    return datetime.fromtimestamp(at, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _old_schema() -> dict[str, Any]:
    """Schema de um engine que ainda não conhecia o bloco ``trunk``."""
    schema = json.loads(render_schema("hermes-org.schema.json"))
    schema["properties"].pop("trunk")
    return schema


class OrgSimHub(FakeHub):
    """A org ``acme``: três repositórios com Hermes, um sem, e o engine com os schemas."""

    def __init__(self) -> None:
        super().__init__()
        self.__dict__.update(reads=[], comments=[])

    def call(self, method: str, path: str, body: Mapping[str, Any] | None = None) -> Any:
        if method != "GET":
            self.comments.append((method, path, dict(body or {})))
            return {}
        return self.get(path)

    def get(self, path: str) -> Any:
        url = urlsplit(path)
        self.reads.append(url.path)
        return self._route(url.path, parse_qs(url.query))

    def _route(self, route: str, query: Mapping[str, list[str]]) -> Any:  # noqa: PLR0911
        first = query.get("page", ["1"]) == ["1"]
        if route == "/orgs/acme/repos":
            names = [*REPOS, "hermes-engine"]
            return [_repo(n) for n in names] if first else []
        if route.startswith(f"/repos/{ENGINE}/contents/schemas/"):
            ref = query["ref"][0]
            new = json.loads(render_schema("hermes-org.schema.json"))
            return _content(json.dumps(new if ref.endswith("v0.41.0") else _old_schema()))
        if route == "/repos/acme/loja/commits":
            return _commits() if first else []
        if route.startswith("/repos/acme/loja/commits/"):
            sha = route.rsplit("/", 1)[1]
            size = 900 if sha == "c2" else 30
            return {"files": [{"filename": "src/a.py", "additions": size, "deletions": 0}]}
        if route.startswith("/repos/acme/loja/pulls/"):
            return [{"commit": {"author": {"date": _iso(NOW - 2 * _DAY)}}}] if first else []
        if route.startswith("/repos/acme/.github/issues/"):
            return []
        return self._repo_file(route)

    def _repo_file(self, route: str) -> Any:
        parts = route.split("/", 5)
        if len(parts) < 6 or parts[1] != "repos" or parts[4] != "contents":
            return [] if route.endswith("/commits") else None
        files = dict(REPOS.get(parts[3], {}))
        text = files.get("hermes.yml", "")
        if "engine:" in text:
            ref = text.split("engine: {ref: ", 1)[1].split("}", 1)[0]
            files[".github/workflows/hermes.yml"] = CALLER.format(ref=ref)
        rel = parts[5]
        if rel == ".github/workflows":
            return [{"type": "file", "path": p} for p in files if p.startswith(".github/")]
        found = files.get(rel)
        return None if found is None else _content(found)


def _repo(name: str) -> dict[str, Any]:
    return {"name": name, "full_name": f"acme/{name}", "default_branch": "main"}


def _commits() -> list[dict[str, Any]]:
    return [
        {"sha": sha, "commit": {"message": msg, "committer": {"date": _iso(NOW - age * _DAY)}}}
        for sha, msg, age in (
            ("c1", "feat: pequeno (#1)", 5),
            ("c2", "feat: grande (#2)", 3),
            ("c3", "hermes: promove dev (#3)", 2),
        )
    ]


def _simulate(hub: OrgSimHub, after: str) -> Any:
    request = SimulationRequest(
        "acme", org_version(ORG, "antes"), org_version(after, "depois"), date(2026, 12, 8), NOW
    )
    return simulate(hub, request)


def _by_repo(sim: Any) -> dict[str, Any]:
    return {o.repo: o for o in sim.outcomes}


def test_same_org_is_all_same_and_reads_only() -> None:
    hub = OrgSimHub()
    sim = _simulate(hub, ORG)
    assert sorted(_by_repo(sim)) == ["api", "loja", "web"]
    assert {o.verdict for o in sim.outcomes} == {Verdict.SAME}
    assert sim.org_changes == ()
    assert hub.comments == []


def test_trunk_block_estimates_and_checks_old_engines() -> None:
    hub = OrgSimHub()
    sim = _simulate(hub, ORG + "trunk: {modo: block}\n")
    found = _by_repo(sim)
    loja, api, web = found["loja"], found["api"], found["web"]
    assert loja.verdict is Verdict.RED
    assert loja.red == ("1 de 2 PRs dos últimos 30 dias teriam sido reprovados (TBD002 1)",)
    assert loja.changes == ("trunk.modo: warn → block",)
    assert api.verdict is Verdict.RED
    assert api.red[0] == "CFG001: o engine hermes/v0.30.0 deste repositório não conhece trunk"
    assert web.verdict is Verdict.CHANGES
    assert web.notes == ("0 de 0 PRs dos últimos 30 dias seriam reprovados",)
    assert sim.org_changes == ("trunk.modo: (vazio) → block",)


def test_raising_the_floor_turns_explicit_wood_red() -> None:
    sim = _simulate(OrgSimHub(), ORG + "seguranca: {nivel_minimo: bronze}\n")
    web = _by_repo(sim)["web"]
    assert web.verdict is Verdict.RED
    assert web.red[0].startswith("POL001: seguranca.nivel='wood'")
    assert _by_repo(sim)["loja"].verdict is Verdict.SAME


def test_lowering_approvers_and_governance_flags_loosening() -> None:
    sim = _simulate(OrgSimHub(), ORG.replace("[loja]", "[]"))
    loja = _by_repo(sim)["loja"]
    assert loja.changes == ("governado (rulesets): sim → não",)
    assert loja.verdict is Verdict.CHANGES
    wider = _simulate(OrgSimHub(), ORG.replace("[lia]", "[lia, rui]"))
    assert "amplia os aprovadores de prod" in _by_repo(wider)["web"].loosens


def test_invalid_new_org_turns_everyone_red() -> None:
    sim = _simulate(OrgSimHub(), ORG + "campo_que_nao_existe: 1\n")
    assert sim.invalid is not None
    assert {o.verdict for o in sim.outcomes} == {Verdict.RED}


def test_cli_writes_markdown_and_comments_on_the_pr(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    hub = OrgSimHub()
    monkeypatch.setattr(org_commands, "client_from_env", lambda env=None: hub)
    monkeypatch.setattr(org_commands.time, "time", lambda: NOW)
    event = tmp_path / "event.json"
    event.write_text(json.dumps({"pull_request": {"number": 7}}))
    for name, value in {
        "GITHUB_EVENT_PATH": str(event),
        "GITHUB_REPOSITORY": "acme/.github",
        "GITHUB_TOKEN": "t",
    }.items():
        monkeypatch.setenv(name, value)
    before, after = tmp_path / "antes.yml", tmp_path / "depois.yml"
    before.write_text(ORG)
    after.write_text(ORG + "trunk: {modo: block}\n")
    out = tmp_path / "sim.md"
    args = ["org", "simular", "--antes", str(before), "--depois", str(after), "--org", "acme"]
    code = main([*args, "--saida", str(out), "--comentar"])
    assert code == ExitCode.PASS
    text = out.read_text()
    assert "3 repositórios: 2 ficariam vermelhos, 1 mudam de comportamento, 0 iguais" in text
    assert capsys.readouterr().out == text
    method, path, body = hub.comments[0]
    assert (method, path) == ("POST", "/repos/acme/.github/issues/7/comments")
    assert MARKER in body["body"]


def test_cli_json_and_invalid_after_exit_2(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    hub = OrgSimHub()
    monkeypatch.setattr(org_commands, "client_from_env", lambda env=None: hub)
    monkeypatch.delenv("GITHUB_EVENT_PATH", raising=False)
    before, after = tmp_path / "antes.yml", tmp_path / "depois.yml"
    before.write_text(ORG)
    after.write_text("version: 1\n")
    out = tmp_path / "sim.json"
    args = ["org", "simular", "--antes", str(before), "--depois", str(after), "--org", "acme"]
    assert main([*args, "--json", "--saida", str(out)]) == ExitCode.CONFIG_ERROR
    doc = json.loads(out.read_text())
    assert doc["resumo"]["vermelho"] == 3
    assert doc["invalido"]


def test_cli_reads_the_base_from_git(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    hub = OrgSimHub()
    monkeypatch.setattr(org_commands, "client_from_env", lambda env=None: hub)
    after = tmp_path / "depois.yml"
    after.write_text(ORG)
    args = ["org", "simular", "--antes", "HEAD~0:nao-existe.yml", "--depois", str(after)]
    assert main([*args, "--org", "acme"]) == ExitCode.CONFIG_ERROR
