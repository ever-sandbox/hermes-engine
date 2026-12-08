"""PR urgente do hotfix (``services/hotfix_pr``) e o merge dele na cadeia (``promote``)."""

from pathlib import Path
from types import SimpleNamespace
from typing import Any

from hermes.adapters.github_prs import BranchPr, PrSummary
from hermes.adapters.worktree import Worktree
from hermes.adapters.yaml_loader import dump_yaml, load_yaml
from hermes.contracts.repo_config import HermesRepoConfig
from hermes.contracts.report import Artifact
from hermes.domain.ci_event import EventFacts
from hermes.domain.hotfix import HotfixRecord, record_path
from hermes.domain.overlay_images import ImageRef
from hermes.domain.promotion import Origin, origin_path, overlay_path
from hermes.services import hotfix_pr
from hermes.services.candidate import ReleaseContext
from hermes.services.hotfix_pr import HotfixInput, open_hotfix
from hermes.services.overlays import SUPERSEDED_LABEL
from hermes.services.promote import PromoteHooks, PromoteInput, promote
from hermes.services.release import hotfix_release_items
from tests.unit.pr_fakes import BranchFakes
from tests.unit.test_hotfix_rules import hermes_yml

D1, D2, D3 = ("sha256:" + c * 64 for c in "123")
SHA = "c" * 40
CONFIG = HermesRepoConfig.model_validate(load_yaml(hermes_yml(), "hermes.yml"))
ORIGIN = PrSummary(
    42, "fix(api): corrige login [INC-123]", "dora", "hotfix/login", True, "2026-11-20T10:00:00Z"
)


class FakePRs(BranchFakes):
    repo = "acme/servico"
    reviews_asked: list[tuple[int, tuple[str, ...], tuple[str, ...]]]

    def request_reviews(self, number: int, users: Any, teams: Any) -> str:
        if not hasattr(self, "reviews_asked"):
            self.reviews_asked = []
        self.reviews_asked.append((number, tuple(users), tuple(teams)))
        return f"PR #{number}: revisão pedida"

    def __init__(self, origin: PrSummary | None = ORIGIN) -> None:
        self.origin = origin
        self.files: dict[str, str] = {}
        self.titles: list[str] = []
        self.bodies: list[str] = []
        self.closed: list[tuple[str, int, str, str | None]] = []
        self.open = [(30, "hermes/hotfix-1-bbbbbbb")]

    def pr_for_commit(self, sha: str) -> int:
        return 42

    def summary(self, number: int) -> PrSummary | None:
        return self.origin

    def open_prs_with_prefix(self, prefix: str) -> list[tuple[int, str]]:
        return [(n, b) for n, b in self.open if b.startswith(prefix)]

    def open_branch_with_files(self, branch: str, sha: str, files: Any, message: str) -> None:
        self.files = dict(files)

    def create(self, branch: str, base: str, title: str, body: str) -> tuple[int, str, str]:
        self.titles.append(title)
        self.bodies.append(body)
        return 50, "node", "https://example/pr/50"

    def close_open_with_prefix(
        self, prefix: str, keep: int, comment: str, label: str | None = None
    ) -> list[int]:
        self.closed.append((prefix, keep, comment, label))
        return [21] if prefix.startswith("hermes/candidata-prod-") else []


def _report(*artifacts: Artifact, selected: tuple[str, ...] = ("apps-api",)) -> Any:
    targets = [
        SimpleNamespace(id=a.target, selected=a.target in selected, resumed=False)
        for a in artifacts
    ]
    run = SimpleNamespace(sha=SHA, url="https://ci/run/7")
    return SimpleNamespace(artifacts=artifacts, plan=SimpleNamespace(targets=targets), run=run)


def _overlay(root: Path, target: str, env: str, digest: str) -> None:
    path = root / overlay_path(target, env)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"images:\n- name: ghcr.io/acme/{target}\n  digest: {digest}\n")


API = Artifact(target="apps-api", image="ghcr.io/acme/apps-api", digest=D2, version="1.2.4")
WEB = Artifact(target="apps-web", image="ghcr.io/acme/apps-web", digest=D3, version="2.0.0")


def _open(tmp_path: Path, prs: FakePRs, report: Any) -> list[str]:
    ctx = ReleaseContext(SHA, "main")
    return open_hotfix(prs, Worktree(tmp_path), HotfixInput(CONFIG, report, ctx))  # type: ignore[arg-type]


def test_urgent_pr_takes_only_the_hotfix_targets(tmp_path: Path) -> None:
    _overlay(tmp_path, "apps-api", "prod", D1)
    prs = FakePRs()
    lines = _open(tmp_path, prs, _report(API, WEB))
    assert prs.titles == ["hermes: hotfix 2 para prod (ccccccc)"]  # o 1 está num PR aberto
    assert lines[0] == "hotfix 2 (PR #42, INC-123)"
    assert "PR #21 fechado (substituído pelo hotfix 2)" in lines
    assert D2 in prs.files[overlay_path("apps-api", "prod")]
    assert overlay_path("apps-web", "prod") not in prs.files
    origin = Origin.from_doc(load_yaml(prs.files[origin_path("apps-api", "prod")], "o"))
    assert (origin.commit, origin.version) == (SHA, "1.2.4")
    record = HotfixRecord.from_doc(load_yaml(prs.files[record_path(2)], "r"))
    assert (record.incident, record.declarant, record.pr, record.environment) == (
        "INC-123",
        "dora",
        42,
        "prod",
    )
    assert record.to_doc()["posmortem_ate"] == "2026-11-22T10:00:00Z"
    assert record.posmortem_url == ""
    assert record.digests == {"apps-api": ImageRef("ghcr.io/acme/apps-api", D2)}


def test_urgent_pr_body_and_superseded_chain(tmp_path: Path) -> None:
    prs = FakePRs()
    _open(tmp_path, prs, _report(API))
    body = prs.bodies[0]
    assert "Hotfix 2 para prod" in body
    assert "`INC-123`" in body and "@dora" in body
    assert "@lia, @dora" in body
    # dora declarou o hotfix: não pode aprovar, então não recebe o pedido de revisão
    assert prs.reviews_asked[-1][1:] == (("lia",), ())
    assert "posmortem_url" in body
    prefixes = [(p, keep, label) for p, keep, _, label in prs.closed]
    assert ("hermes/candidata-prod-", 50, SUPERSEDED_LABEL) in prefixes
    assert ("hermes/promover-prod-", 50, SUPERSEDED_LABEL) in prefixes
    comment = next(c for p, _, c, _ in prs.closed if p.startswith("hermes/candidata"))
    assert "hotfix 2 (#50)" in comment


def test_nothing_happens_outside_a_hotfix_pr(tmp_path: Path) -> None:
    normal = FakePRs(PrSummary(42, "fix: x", "dora", "fix/x", True))
    assert _open(tmp_path, normal, _report(API)) == []
    assert normal.titles == []
    _overlay(tmp_path, "apps-api", "prod", D2)
    same = FakePRs()
    assert _open(tmp_path, same, _report(API)) == [
        "hotfix do PR #42: imagens iguais às de prod; nada a levar"
    ]
    plain = CONFIG.model_copy(update={"ciclo": CONFIG.ciclo.model_copy(update={"hotfix": None})})
    off = open_hotfix(
        FakePRs(), Worktree(tmp_path), HotfixInput(plain, _report(API), ReleaseContext(SHA, "main"))
    )  # type: ignore[arg-type]
    assert off == []


def test_hotfix_merge_smokes_and_releases_production(tmp_path: Path) -> None:
    _overlay(tmp_path, "apps-api", "prod", D2)
    record = HotfixRecord.from_doc(
        load_yaml(dump_yaml(_record_doc()), "r")  # registro como o Hermes grava
    )
    path = tmp_path / record_path(2)
    path.parent.mkdir(parents=True)
    path.write_text(dump_yaml(record.to_doc()))
    released: list[tuple[str, int]] = []
    hooks = PromoteHooks(
        smoke=lambda env, digests: [],
        rollback=lambda env, targets, reason: [],
        release_hotfix=lambda env, n: released.append((env, n)) or [f"liberado {env} {n}"],
    )
    facts = EventFacts("push", SHA, "b" * 40, trusted=True)
    changed = [overlay_path("apps-api", "prod"), record_path(2)]
    subject = "hermes: hotfix 2 para prod (ccccccc)"
    data = PromoteInput(CONFIG, facts, None, changed, "main", subject)
    lines = promote(FakePRs(), Worktree(tmp_path), data, hooks)  # type: ignore[arg-type]
    assert released == [("prod", 2)]
    assert lines[-1] == "liberado prod 2"


def _record_doc() -> dict[str, Any]:
    return {
        "hotfix": 2,
        "incidente": "INC-123",
        "declarante": "dora",
        "pr": 42,
        "motivo": "fix(api): corrige login [INC-123]",
        "ambiente": "prod",
        "commit": SHA,
        "criado_em": "2026-11-20T10:00:00Z",
        "posmortem_ate": "2026-11-22T10:00:00Z",
        "posmortem_url": "",
        "alvos": {"apps-api": {"imagem": "ghcr.io/acme/apps-api", "digest": D2}},
    }


def test_hotfix_release_items_use_the_record(tmp_path: Path) -> None:
    (tmp_path / "apps/api").mkdir(parents=True)
    (tmp_path / "apps/api/Api.csproj").write_text("<Project/>")
    _overlay(tmp_path, "apps-api", "prod", D2)
    origin = Origin("apps-api", "ghcr.io/acme/apps-api", D2, SHA, None, True, version="1.2.4")
    (tmp_path / origin_path("apps-api", "prod")).write_text(dump_yaml(origin.to_doc()))
    path = tmp_path / record_path(2)
    path.parent.mkdir(parents=True)
    path.write_text(dump_yaml(_record_doc()))
    items, notes = hotfix_release_items(Worktree(tmp_path), "prod", 2)
    assert notes == []
    assert [(i.version, i.commit, i.label) for i in items] == [("1.2.4", SHA, "Hotfix 2")]


def test_rerun_reuses_the_hotfix_number_of_the_commit() -> None:
    """O PR urgente é um só por commit."""
    prs = FakePRs()
    branch = f"hermes/hotfix-4-{SHA[:7]}"
    prs.known = {branch: BranchPr(8, "n", "https://example/pr/8", "open")}
    assert hotfix_pr._number(prs, _EmptyTree(), SHA) == 4  # type: ignore[arg-type]
    assert hotfix_pr._number(prs, _EmptyTree(), "f" * 40) == 2  # type: ignore[arg-type]


class _EmptyTree:
    def list_files(self) -> tuple[str, ...]:
        return ()
