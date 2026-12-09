from pathlib import Path
from typing import Any

from hermes.adapters.worktree import Worktree
from hermes.adapters.yaml_loader import dump_yaml, load_yaml
from hermes.contracts.repo_config import HermesRepoConfig
from hermes.domain.ci_event import EventFacts
from hermes.domain.promotion import (
    EnvSpec,
    Origin,
    approval_ok,
    next_environment,
    origin_path,
    overlay_path,
    promoted_environment,
    with_image_digest,
)
from hermes.services.approvals import production_findings
from hermes.services.promote import PromoteInput, promote
from tests.unit.pr_fakes import BranchFakes

ENVS = [
    EnvSpec("dev", None, True, False, ()),
    EnvSpec("homolog", "dev", False, False, ()),
    EnvSpec("prod", "homolog", False, True, ("ana",)),
]
D1, D2 = "sha256:" + "1" * 64, "sha256:" + "2" * 64


def test_chain_and_detection() -> None:
    nxt = next_environment(ENVS, "dev")
    assert nxt is not None
    assert nxt.name == "homolog"
    assert next_environment(ENVS, "prod") is None
    dev_api = overlay_path("apps-api", "dev")
    assert promoted_environment([dev_api], ENVS) == "dev"
    assert promoted_environment([dev_api, "apps/api/x.cs"], ENVS) is None
    assert promoted_environment([dev_api, overlay_path("apps-api", "prod")], ENVS) is None


def test_overlay_digest_replaces_and_never_uses_tag() -> None:
    doc = {"resources": ["../../base"], "images": [{"name": "img", "newTag": "v1"}]}
    out = with_image_digest(doc, "img", D1)
    assert out["images"] == [{"name": "img", "digest": D1}]
    assert out["kind"] == "Kustomization"


def test_overlay_digest_replaces_the_old_image_name_of_the_target() -> None:
    doc = {
        "images": [
            {"name": "ghcr.io/acme/loja-apps-api", "digest": D1},
            {"name": "ghcr.io/acme/sidecar", "digest": D1},
        ]
    }
    out = with_image_digest(doc, "ghcr.io/acme/loja/apps-api", D2, "apps-api")
    assert out["images"] == [
        {
            "name": "ghcr.io/acme/loja-apps-api",
            "newName": "ghcr.io/acme/loja/apps-api",
            "digest": D2,
        },
        {"name": "ghcr.io/acme/sidecar", "digest": D1},
    ]


def test_approval_rules() -> None:
    assert not approval_ok([("bob", "APPROVED")], "bob", None)
    assert approval_ok([("ana", "APPROVED")], "bob", {"ana"})
    assert not approval_ok([("ana", "APPROVED"), ("ana", "CHANGES_REQUESTED")], "bob", None)
    assert not approval_ok([("caio", "APPROVED")], "bob", {"ana"})


def test_comment_after_the_approval_does_not_cancel_it() -> None:
    approved = [("ana", "APPROVED")]
    assert approval_ok([*approved, ("ana", "COMMENTED")], "bob", {"ana"})
    assert approval_ok([*approved, ("ana", "PENDING")], "bob", {"ana"})
    for cancels in ("CHANGES_REQUESTED", "DISMISSED"):
        assert not approval_ok([*approved, ("ana", cancels)], "bob", {"ana"})
        assert not approval_ok([*approved, ("ana", cancels), ("ana", "COMMENTED")], "bob", None)
    assert not approval_ok([("ana", "COMMENTED")], "bob", {"ana"})


CONFIG = HermesRepoConfig.model_validate(
    {
        "version": 2,
        "produto": "loja",
        "ciclo": {
            "ambientes": [
                {"nome": "dev", "automatico": True},
                {"nome": "homolog", "promove_de": "dev"},
                {"nome": "prod", "promove_de": "homolog", "producao": True, "aprovadores": ["ana"]},
            ]
        },
        "seguranca": {"nivel": "wood"},
        "engine": {"ref": "hermes/v0.5.0"},
    }
)


class FakePRs(BranchFakes):
    repo = "acme/servico"
    reviews_asked: list[tuple[int, tuple[str, ...], tuple[str, ...]]]

    def request_reviews(self, number: int, users: Any, teams: Any) -> str:
        if not hasattr(self, "reviews_asked"):
            self.reviews_asked = []
        self.reviews_asked.append((number, tuple(users), tuple(teams)))
        return f"PR #{number}: revisão pedida"

    def __init__(self, reviews: list[tuple[str, str]] | None = None) -> None:
        self.files: dict[str, str] = {}
        self.calls: list[str] = []
        self.reviews = reviews or []
        self.open: list[tuple[int, str]] = []

    def open_branch_with_files(self, branch: str, sha: str, files: Any, message: str) -> None:
        self.files = dict(files)
        self.calls.append(f"branch {branch}")

    def create(self, branch: str, base: str, title: str, body: str) -> tuple[int, str, str]:
        self.calls.append(f"pr {title}")
        return 9, "node", "https://example/pr/9"

    def delete_closed_branches(self, prefix: str) -> list[str]:
        return []

    def close_open_with_prefix(
        self, prefix: str, keep: int, comment: str, label: Any = None
    ) -> list[int]:
        return [] if prefix.startswith("hermes/rollback-") else [3]

    def enable_auto_merge(self, node_id: str) -> None:
        self.calls.append("auto-merge")

    def open_prs_with_prefix(self, prefix: str) -> list[tuple[int, str]]:
        return [(n, b) for n, b in self.open if b.startswith(prefix)]

    def files_at(self, number: int, branch: str) -> dict[str, str | None]:
        return {f"overlay-of-{number}": "conteúdo do build novo"}

    def rewrite_branch(self, branch: str, sha: str, files: Any, message: str) -> None:
        self.files = dict(files)
        self.calls.append(f"rebase {branch} {sha[:7]}")

    def author_and_reviews(self, number: int) -> tuple[str, list[tuple[str, str]]]:
        return "bot", self.reviews

    def is_team_member(self, org: str, team: str, user: str) -> bool:
        return False


TRUSTED = EventFacts("push", "a" * 40, "b" * 40, trusted=True)


def test_new_build_opens_dev_pr_with_auto_merge(tmp_path: Path) -> None:
    from hermes.contracts.report import Artifact  # noqa: PLC0415

    run: Any = type("Run", (), {"sha": "c" * 40, "url": "https://ci/run/1"})()
    artifact = Artifact(target="apps-api", image="ghcr.io/acme/x", digest=D1, signed=True)
    report: Any = type("R", (), {"artifacts": (artifact,), "run": run})()
    prs = FakePRs()
    lines = promote(prs, Worktree(tmp_path), PromoteInput(CONFIG, TRUSTED, report, [], "main"))  # type: ignore[arg-type]
    assert "auto-merge" in prs.calls
    assert D1 in prs.files[overlay_path("apps-api", "dev")]
    origin = Origin.from_doc(load_yaml(prs.files[origin_path("apps-api", "dev")], "origem"))
    assert origin == Origin("apps-api", "ghcr.io/acme/x", D1, "c" * 40, "https://ci/run/1", True)
    assert lines[0].startswith("PR #9")


def test_build_with_same_digest_as_dev_promotes_nothing(tmp_path: Path) -> None:
    from hermes.contracts.report import Artifact  # noqa: PLC0415

    path = overlay_path("apps-api", "dev")
    (tmp_path / path).parent.mkdir(parents=True)
    (tmp_path / path).write_text(f"images:\n- name: ghcr.io/acme/x\n  digest: {D1}\n")
    run: Any = type("Run", (), {"sha": "c" * 40, "url": "https://ci/run/1"})()
    artifact = Artifact(target="apps-api", image="ghcr.io/acme/x", digest=D1)
    report: Any = type("R", (), {"artifacts": (artifact,), "run": run})()
    prs = FakePRs()
    lines = promote(prs, Worktree(tmp_path), PromoteInput(CONFIG, TRUSTED, report, [], "main"))  # type: ignore[arg-type]
    assert lines == ["imagens iguais às de dev (cache de conteúdo): nada a promover"]
    assert prs.calls == []


def test_origin_follows_the_digest_to_the_next_environment(tmp_path: Path) -> None:
    path = overlay_path("apps-api", "dev")
    (tmp_path / path).parent.mkdir(parents=True)
    (tmp_path / path).write_text(f"images:\n- name: ghcr.io/acme/x\n  digest: {D2}\n")
    origin = Origin("apps-api", "ghcr.io/acme/x", D2, "c" * 40, "https://ci/run/1", True)
    (tmp_path / origin_path("apps-api", "dev")).write_text(dump_yaml(origin.to_doc()))
    prs = FakePRs()
    promote(prs, Worktree(tmp_path), PromoteInput(CONFIG, TRUSTED, None, [path], "main"))  # type: ignore[arg-type]
    assert prs.files[origin_path("apps-api", "homolog")] == dump_yaml(origin.to_doc())
    stale = Origin("apps-api", "ghcr.io/acme/x", D1, "d" * 40)
    (tmp_path / origin_path("apps-api", "dev")).write_text(dump_yaml(stale.to_doc()))
    prs = FakePRs()
    promote(prs, Worktree(tmp_path), PromoteInput(CONFIG, TRUSTED, None, [path], "main"))  # type: ignore[arg-type]
    assert origin_path("apps-api", "homolog") not in prs.files


def test_merged_dev_promotion_opens_homolog_with_same_digest(tmp_path: Path) -> None:
    path = overlay_path("apps-api", "dev")
    (tmp_path / path).parent.mkdir(parents=True)
    (tmp_path / path).write_text(f"images:\n- name: ghcr.io/acme/x\n  digest: {D2}\n")
    prs = FakePRs()
    data = PromoteInput(CONFIG, TRUSTED, None, [path], "main")
    promote(prs, Worktree(tmp_path), data)  # type: ignore[arg-type]
    assert D2 in prs.files[overlay_path("apps-api", "homolog")]
    assert "auto-merge" not in prs.calls


def test_untrusted_or_paused_does_nothing(tmp_path: Path) -> None:
    untrusted = EventFacts("pull_request", "a" * 40, "b" * 40, 1)
    prs = FakePRs()
    lines = promote(prs, Worktree(tmp_path), PromoteInput(CONFIG, untrusted, None, [], "main"))  # type: ignore[arg-type]
    assert "não confiável" in lines[0]
    assert prs.calls == []


def test_prod_pr_needs_approval_from_allowed_non_author() -> None:
    changed = [overlay_path("apps-api", "prod")]
    blocked = production_findings(FakePRs(), CONFIG, 5, changed)  # type: ignore[arg-type]
    assert [f.rule_id for f in blocked] == ["PRD001"]
    ok = production_findings(FakePRs([("ana", "APPROVED")]), CONFIG, 5, changed)  # type: ignore[arg-type]
    assert ok == []
    assert production_findings(FakePRs(), CONFIG, 5, [overlay_path("apps-api", "dev")]) == []  # type: ignore[arg-type]


def test_empty_production_approvers_inherit_the_org_defaults() -> None:
    from hermes.services.approvals import with_org_approvers  # noqa: PLC0415

    empty = CONFIG.model_copy(deep=True)
    prod = empty.ciclo.ambientes[2].model_copy(update={"aprovadores": ()})
    ciclo = empty.ciclo.model_copy(update={"ambientes": (*empty.ciclo.ambientes[:2], prod)})
    empty = empty.model_copy(update={"ciclo": ciclo})
    inherited = with_org_approvers(empty, ["org*leads"])
    assert inherited.ciclo.ambientes[2].aprovadores == ("org*leads",)
    assert inherited.ciclo.ambientes[0].aprovadores == ()  # só produção herda
    assert with_org_approvers(CONFIG, ["org*leads"]).ciclo.ambientes[2].aprovadores == ("ana",)
    assert with_org_approvers(empty, []).ciclo.ambientes[2].aprovadores == ()
