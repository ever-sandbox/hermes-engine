from pathlib import Path
from typing import Any

from hermes.adapters.worktree import Worktree
from hermes.adapters.yaml_loader import dump_yaml, load_yaml
from hermes.domain.overlay_images import ImageRef
from hermes.domain.promotion import EnvSpec, Origin, origin_path, overlay_path
from hermes.domain.release import Candidate, candidate_path, rc_tag, rc_tag_args, rc_tags
from hermes.services.candidate import ReleaseContext, open_candidate
from hermes.services.overlays import SUPERSEDED_LABEL
from hermes.services.production import promote_candidate
from tests.unit.pr_fakes import BranchFakes

D1, D2 = "sha256:" + "1" * 64, "sha256:" + "2" * 64
HOMOLOG = EnvSpec("homolog", "dev", False, False, ())
PROD = EnvSpec("prod", "homolog", False, True, ("ana",))
CTX = ReleaseContext("a" * 40, "main")


class FakePRs(BranchFakes):
    repo = "acme/servico"
    reviews_asked: list[tuple[int, tuple[str, ...], tuple[str, ...]]]

    def request_reviews(self, number: int, users: Any, teams: Any) -> str:
        if not hasattr(self, "reviews_asked"):
            self.reviews_asked = []
        self.reviews_asked.append((number, tuple(users), tuple(teams)))
        return f"PR #{number}: revisão pedida"

    def __init__(self) -> None:
        self.files: dict[str, str] = {}
        self.titles: list[str] = []
        self.closed: list[tuple[str, str | None]] = []

    def open_branch_with_files(self, branch: str, sha: str, files: Any, message: str) -> None:
        self.files = dict(files)

    def create(self, branch: str, base: str, title: str, body: str) -> tuple[int, str, str]:
        self.titles.append(title)
        return 12, "node", "https://example/pr/12"

    def delete_closed_branches(self, prefix: str) -> list[str]:
        return []

    def close_open_with_prefix(
        self, prefix: str, keep: int, comment: str, label: str | None = None
    ) -> list[int]:
        self.closed.append((comment, label))
        return [7]

    def pr_for_commit(self, sha: str) -> int:
        return 11

    def author_and_reviews(self, number: int) -> tuple[str, list[tuple[str, str]]]:
        return "bot", [("ana", "APPROVED")]

    def is_team_member(self, org: str, team: str, user: str) -> bool:
        return False


def _overlay(root: Path, env: str, digest: str) -> None:
    path = root / overlay_path("apps-api", env)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"images:\n- name: ghcr.io/acme/x\n  digest: {digest}\n")


def test_new_candidate_marks_the_previous_one_as_superseded(tmp_path: Path) -> None:
    _overlay(tmp_path, "homolog", D2)
    _overlay(tmp_path, "prod", D1)
    prs, tagged = FakePRs(), []
    prs.open = [(7, "hermes/candidata-prod-bbbbbbb")]

    def tagger(candidate: Candidate) -> list[str]:
        tagged.append(candidate)
        return [f"{rc_tag(candidate.number)} gravada em apps-api"]

    lines = open_candidate(prs, Worktree(tmp_path), CTX, HOMOLOG, PROD, tagger)  # type: ignore[arg-type]
    [(comment, label)] = prs.closed
    assert "Candidata substituída pela candidata 1 por #12." in comment
    assert "Hermes · PR substituído" in comment
    assert label == SUPERSEDED_LABEL
    assert lines[1:] == [
        "PR #7 fechado (substituído)",
        "PR #12: revisão pedida",
        "rc.1 gravada em apps-api",
    ]
    assert tagged[0].digests == {"apps-api": ImageRef("ghcr.io/acme/x", D2)}


def test_production_origin_records_the_candidate(tmp_path: Path) -> None:
    _overlay(tmp_path, "homolog", D2)
    _overlay(tmp_path, "prod", D1)
    origin = Origin("apps-api", "ghcr.io/acme/x", D2, "c" * 40, "https://ci/run/1", True)
    (tmp_path / origin_path("apps-api", "homolog")).write_text(dump_yaml(origin.to_doc()))
    manifest = Candidate(
        3, "homolog", "prod", "a" * 40, {"apps-api": ImageRef("ghcr.io/acme/x", D2)}
    )
    (tmp_path / candidate_path(3)).parent.mkdir(parents=True)
    (tmp_path / candidate_path(3)).write_text(dump_yaml(manifest.to_doc()))
    prs = FakePRs()
    promote_candidate(prs, Worktree(tmp_path), CTX, [HOMOLOG, PROD], 3)  # type: ignore[arg-type]
    assert prs.titles == ["hermes: promover prod com a candidata 3 (aaaaaaa)"]
    written = Origin.from_doc(load_yaml(prs.files[origin_path("apps-api", "prod")], "origem"))
    assert written.candidate == 3
    assert "candidata" not in origin.to_doc()


def test_rc_tag_keeps_the_digest() -> None:
    assert rc_tag_args("ghcr.io/acme/x", D1, "rc.4") == ["tag", f"ghcr.io/acme/x@{D1}", "rc.4"]
    assert rc_tags(4, "1.2.0") == ["v1.2.0-rc.4"]
    assert rc_tags(4, None) == ["rc.4"]


def test_candidate_freezes_the_version_from_the_origin(tmp_path: Path) -> None:
    _overlay(tmp_path, "homolog", D2)
    _overlay(tmp_path, "prod", D1)
    origin = Origin("apps-api", "ghcr.io/acme/x", D2, "c" * 40, None, True, version="1.4.0")
    (tmp_path / origin_path("apps-api", "homolog")).write_text(dump_yaml(origin.to_doc()))
    prs = FakePRs()
    open_candidate(prs, Worktree(tmp_path), CTX, HOMOLOG, PROD)  # type: ignore[arg-type]
    manifest = Candidate.from_doc(load_yaml(prs.files[candidate_path(1)], "c"))
    assert manifest.versions == {"apps-api": "1.4.0"}
    assert manifest.to_doc()["alvos"]["apps-api"]["versao"] == "1.4.0"


def test_accepted_candidate_does_not_open_prod_while_frozen(tmp_path: Path) -> None:
    """Regressão: candidata aberta antes do congelamento não abre produção ao entrar."""
    manifest = Candidate(
        3, "homolog", "prod", "a" * 40, {"apps-api": ImageRef("ghcr.io/acme/x", D2)}
    )
    (tmp_path / candidate_path(3)).parent.mkdir(parents=True)
    (tmp_path / candidate_path(3)).write_text(dump_yaml(manifest.to_doc()))
    prs = FakePRs()
    frozen = ReleaseContext("a" * 40, "main", paused=("prod",))
    lines = promote_candidate(prs, Worktree(tmp_path), frozen, [HOMOLOG, PROD], 3)  # type: ignore[arg-type]
    assert lines == ["candidata 3: prod congelado (entrega.pausar); produção não aberta"]
    assert prs.titles == []
