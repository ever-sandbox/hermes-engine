"""``hermes bump`` contra um GitHub em memória: plano, PR idempotente, trava e volta atrás."""

import base64
from collections.abc import Mapping, Sequence
from datetime import date
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest

from hermes.adapters.github_prs import PullRequests
from hermes.contracts.org_config import HermesOrgConfig
from hermes.domain.findings import ExitCode
from hermes.entrypoints.cli import main
from hermes.services.bump import BumpRequest, run_bump
from hermes.services.bump_revert import run_revert
from tests.unit.fake_hub import REPO, FakeHub

ENGINE = "acme/hermes-engine"
CONFIG = "version: 2\nproduto: servico\nengine:\n  # fixa a versão\n  ref: hermes/v0.40.0\n"
CALLER = """jobs:
  hermes:
    uses: acme/hermes-engine/.github/workflows/ci.yml@hermes/v0.40.0
    with:
      engine-ref: hermes/v0.40.0
  outro:
    uses: actions/checkout@0123456789012345678901234567890123456789 # v6.0.0
"""
WORKFLOW = ".github/workflows/hermes.yml"
TAG_DAY = "2026-12-01T15:00:00Z"  # terça
TODAY = date(2026, 12, 2)


class OrgHub(FakeHub):
    """A org ``acme``: ``servico`` (o ``REPO`` do FakeHub, com PRs) e ``outro`` só para leitura."""

    def __init__(self, holds: Sequence[str] = ()) -> None:
        super().__init__({"hermes.yml": CONFIG, WORKFLOW: CALLER, "README.md": "oi"})
        self.__dict__.update(holds=list(holds), outro={"hermes.yml": CONFIG})
        self._point("main", "m0")

    def get(self, path: str) -> Any:
        url = urlsplit(path)
        found = self._org_get(url.path, parse_qs(url.query))
        return super().get(path) if found is None else found

    def _org_get(self, route: str, query: Mapping[str, list[str]]) -> Any:  # noqa: PLR0911
        if route == "/orgs/acme/repos":
            return [_repo(n, **extra) for n, extra in _REPOS] if query["page"] == ["1"] else []
        if route.startswith(f"/repos/{ENGINE}/"):
            return _engine(route.removeprefix(f"/repos/{ENGINE}"))
        if route == "/repos/acme/.github/issues":
            return [{"html_url": url} for url in self.holds]
        if route == f"/repos/{REPO}/contents/.github/workflows":
            return [{"type": "file", "path": p} for p in self.main if p.startswith(".github/")]
        if route.startswith("/repos/acme/outro/contents/"):
            text = self.outro.get(route.removeprefix("/repos/acme/outro/contents/"))
            return None if text is None else _content(text)
        if route.startswith("/repos/acme/") and not route.startswith(f"/repos/{REPO}/"):
            return None if "/contents/" in route else {}
        return None


def _content(text: str) -> dict[str, str]:
    return {"sha": "s", "content": base64.b64encode(text.encode()).decode()}


_REPOS: list[tuple[str, dict[str, Any]]] = [
    ("servico", {}),
    ("outro", {}),
    ("sem-hermes", {}),
    ("velho", {"archived": True}),
    ("hermes-engine", {}),
]


def _repo(name: str, **extra: Any) -> dict[str, Any]:
    return {"name": name, "full_name": f"acme/{name}", "default_branch": "main", **extra}


def _engine(route: str) -> Any:
    tags = ["hermes/v0.40.0", "hermes/v0.41.0", "hermes/v0.42.0-rc.1"]
    if route == "/git/matching-refs/tags/hermes/v":
        return [{"ref": f"refs/tags/{t}"} for t in tags]
    if route.startswith("/git/ref/tags/") and route.removeprefix("/git/ref/tags/") in tags:
        return {"object": {"type": "commit", "sha": "c1"}}
    if route == "/git/commits/c1":
        return {"committer": {"date": TAG_DAY}}
    return None


def _org(hermes: str = "") -> HermesOrgConfig:
    data: dict[str, Any] = {
        "version": 1,
        "engine": {"repo": ENGINE, "ref": "hermes/v0.40.0"},
        "registry": "ghcr.io/acme",
        "aprovadores_padrao": ["acme*plataforma"],
        "hermes": {"aneis": {0: ["servico"]}},
    }
    if hermes == "automerge":
        data["hermes"]["automerge"] = True
    if hermes == "segurar":
        data["hermes"]["segurar"] = True
    return HermesOrgConfig.model_validate(data)


def _bump(hub: OrgHub, **options: Any) -> Any:
    org = options.pop("org", _org())
    request = BumpRequest("acme", org, options.pop("today", TODAY), **options)
    return run_bump(hub, request, lambda slug: PullRequests(hub, slug))


def test_dry_run_shows_the_plan_and_writes_nothing() -> None:
    hub = OrgHub()
    report = _bump(hub, dry_run=True)
    text = "\n".join(report.lines)
    assert report.code == ExitCode.PASS
    assert "Hermes hermes/v0.41.0 (tag de 01/12/2026):" in text  # rc fica de fora
    assert "servico                      anel 0  hermes/v0.40.0 → hermes/v0.41.0  devido" in text
    assert (
        "outro                        anel 2  hermes/v0.40.0 → hermes/v0.41.0  aguardando" in text
    )
    assert "o anel 2 recebe em 11/12/2026" in text
    assert "sem-hermes" not in text
    assert "velho" not in text
    assert "hermes-engine " not in text
    assert hub.writes == []


def test_due_ring_gets_one_idempotent_pr_with_only_the_pin_changed() -> None:
    hub = OrgHub()
    report = _bump(hub)
    assert report.code == ExitCode.PASS
    assert any(line.startswith("acme/servico: PR #1 aberto") for line in report.lines)
    pr = hub.pulls[0]
    assert pr["head"]["ref"] == "hermes/bump-0.41.0"
    assert pr["title"] == "chore(hermes): engine hermes/v0.40.0 → hermes/v0.41.0"
    assert "anel 0" in pr["body"]
    assert "compare/hermes/v0.40.0...hermes/v0.41.0" in pr["body"]
    assert "reverta este PR" in pr["body"]
    files = hub.branches["hermes/bump-0.41.0"]
    assert files["hermes.yml"] == CONFIG.replace("v0.40.0", "v0.41.0")
    assert files[WORKFLOW] == CALLER.replace("hermes/v0.40.0", "hermes/v0.41.0")
    assert "actions/checkout@0123456789012345678901234567890123456789" in files[WORKFLOW]
    assert files["README.md"] == "oi"
    assert all("/acme/outro/" not in path for _, path in hub.writes)
    again = _bump(hub)
    assert any("PR #1 já estava aberto" in line for line in again.lines)
    assert len(hub.pulls) == 1


def test_hold_by_issue_or_config_opens_nothing() -> None:
    hub = OrgHub(holds=["acme/.github/issues/7"])
    report = _bump(hub)
    assert "⏸ saída segura, nenhum PR aberto:" in report.lines
    assert "  - issue aberta com hermes-segurar-anel: acme/.github/issues/7" in report.lines
    assert hub.writes == []
    held = _bump(OrgHub(), org=_org("segurar"))
    assert "  - hermes.segurar: true no hermes-org.yml" in held.lines


def test_automerge_only_when_configured() -> None:
    hub = OrgHub()
    _bump(hub)
    assert ("POST", "/graphql") not in hub.writes
    hub = OrgHub()
    report = _bump(hub, org=_org("automerge"))
    assert ("POST", "/graphql") in hub.writes
    assert any(line.endswith("auto-merge ligado") for line in report.lines)
    assert "entra sozinho" in hub.pulls[0]["body"]


def test_closed_bump_is_not_reopened_and_old_bump_is_superseded() -> None:
    hub = OrgHub()
    hub.add_pull("hermes/bump-0.41.0", state="closed")
    report = _bump(hub)
    assert any("fechado sem merge: o time recusou" in line for line in report.lines)
    assert len(hub.pulls) == 1
    hub = OrgHub()
    hub.add_pull("hermes/bump-0.40.5")
    report = _bump(hub)
    assert hub.pulls[0]["state"] == "closed"
    assert any("PR #1 fechado" in line for line in report.lines)


def test_version_must_be_a_stable_existing_tag() -> None:
    with pytest.raises(ValueError, match="só leva versão estável"):
        _bump(OrgHub(), version="hermes/v0.42.0-rc.1")
    with pytest.raises(ValueError, match="não existe"):
        _bump(OrgHub(), version="hermes/v9.9.9")


def test_revert_goes_back_where_the_bump_was_merged_and_blocks_a_new_bump() -> None:
    hub = OrgHub()
    _bump(hub)
    hub.main.update({k: v for k, v in hub.merge(1).items() if v is not None})
    hub._point("main", "m1")
    request = BumpRequest("acme", _org(), TODAY, "hermes/v0.41.0", dry_run=True)
    preview = run_revert(hub, request, lambda slug: PullRequests(hub, slug))
    assert any("hermes/v0.41.0 → hermes/v0.40.0" in line for line in preview.lines)
    assert len(hub.pulls) == 1
    request = BumpRequest("acme", _org(), TODAY, "hermes/v0.41.0")
    report = run_revert(hub, request, lambda slug: PullRequests(hub, slug))
    assert report.code == ExitCode.PASS
    revert = hub.pulls[1]
    assert revert["head"]["ref"] == "hermes/reverter-bump-0.41.0"
    assert revert["title"] == "revert(hermes): engine hermes/v0.41.0 → hermes/v0.40.0"
    files = hub.branches["hermes/reverter-bump-0.41.0"]
    assert files["hermes.yml"] == CONFIG
    assert files[WORKFLOW] == CALLER
    hub.main.update({k: v for k, v in hub.merge(2).items() if v is not None})
    hub._point("main", "m2")
    again = _bump(hub)
    assert any("foi revertido aqui (PR #2)" in line for line in again.lines)
    assert len(hub.pulls) == 2


def test_cli_needs_an_org_and_a_valid_version(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("GITHUB_REPOSITORY_OWNER", raising=False)
    assert main(["bump", "--dry-run"]) == ExitCode.CONFIG_ERROR
    with pytest.raises(SystemExit) as exc:
        main(["bump", "--org", "acme", "--versao", "v1"])
    assert exc.value.code == ExitCode.CONFIG_ERROR
