from pathlib import Path
from typing import Any

from hermes.adapters.worktree import Worktree
from hermes.adapters.yaml_loader import dump_yaml, load_yaml
from hermes.domain.overlay_images import ImageRef
from hermes.domain.promotion import overlay_path
from hermes.domain.release import (
    Acceptance,
    Candidate,
    acceptance_path,
    candidate_path,
    differing_digests,
    manifest_hash,
    next_candidate_number,
    parse_acceptance_path,
)
from hermes.services.promote import PromoteInput, promote
from hermes.services.release_policy import ReleaseCheck, release_findings
from tests.unit.test_promotion import CONFIG, D1, D2, TRUSTED, FakePRs

IMG = "ghcr.io/acme/x"


class ReleasePRs(FakePRs):
    def __init__(self, reviews: list[tuple[str, str]] | None = None, merged: bool = True) -> None:
        super().__init__(reviews)
        self.merged = merged

    def pr_for_commit(self, sha: str) -> int | None:
        return 41

    def merged_files(self, number: int) -> tuple[str, ...] | None:
        return (candidate_path(1),) if self.merged else None

    def current_labelers(self, number: int, label: str) -> list[str]:
        return []


def _write(root: Path, path: str, text: str) -> None:
    (root / path).parent.mkdir(parents=True, exist_ok=True)
    (root / path).write_text(text)


def _overlay(digest: str) -> str:
    return f"images:\n- name: {IMG}\n  digest: {digest}\n"


def test_domain_numbers_paths_and_manifest() -> None:
    files = [candidate_path(1), candidate_path(7), acceptance_path(7), "x.yaml"]
    assert next_candidate_number(files) == 8
    assert parse_acceptance_path(acceptance_path(7)) == 7
    assert differing_digests(
        {"a": ImageRef(IMG, D1), "b": ImageRef(IMG, D2)}, {"a": ImageRef(IMG, D1)}
    ) == {"b": ImageRef(IMG, D2)}
    cand = Candidate(3, "homolog", "prod", "c" * 40, {"a": ImageRef(IMG, D2)})
    assert Candidate.from_doc(cand.to_doc()) == cand
    assert len(manifest_hash("x")) == 64


def test_homolog_merge_opens_candidate_not_prod(tmp_path: Path) -> None:
    path = overlay_path("apps-api", "homolog")
    _write(tmp_path, path, _overlay(D2))
    _write(tmp_path, overlay_path("apps-api", "prod"), _overlay(D1))
    prs = ReleasePRs()
    lines = promote(prs, Worktree(tmp_path), PromoteInput(CONFIG, TRUSTED, None, [path], "main"))  # type: ignore[arg-type]
    manifest = prs.files[candidate_path(1)]
    assert list(prs.files) == [candidate_path(1)]
    assert D2 in manifest
    assert "pr hermes: candidata 1 para prod (aaaaaaa) · etapa 4/5" in prs.calls
    assert "auto-merge" not in prs.calls
    assert lines[0].startswith("PR #9")


def test_nothing_to_release_when_prod_already_has_digests(tmp_path: Path) -> None:
    path = overlay_path("apps-api", "homolog")
    _write(tmp_path, path, _overlay(D2))
    _write(tmp_path, overlay_path("apps-api", "prod"), _overlay(D2))
    prs = ReleasePRs()
    lines = promote(prs, Worktree(tmp_path), PromoteInput(CONFIG, TRUSTED, None, [path], "main"))  # type: ignore[arg-type]
    assert "nada a liberar" in lines[0]
    assert prs.calls == []


def _candidate_repo(tmp_path: Path) -> str:
    text = dump_yaml(
        Candidate(1, "homolog", "prod", "c" * 40, {"apps-api": ImageRef(IMG, D2)}).to_doc()
    )
    _write(tmp_path, candidate_path(1), text)
    return text


def test_accepted_candidate_opens_prod_with_acceptance_record(tmp_path: Path) -> None:
    text = _candidate_repo(tmp_path)
    prs = ReleasePRs([("ana", "APPROVED")])
    data = PromoteInput(CONFIG, TRUSTED, None, [candidate_path(1)], "main")
    promote(prs, Worktree(tmp_path), data)  # type: ignore[arg-type]
    assert D2 in prs.files[overlay_path("apps-api", "prod")]
    record = load_yaml(prs.files[acceptance_path(1)], "aceite")
    assert record["manifesto_sha256"] == manifest_hash(text)
    assert (record["pr"], record["aceita_por"]) == (41, ["ana"])


def test_candidate_without_acceptance_opens_nothing(tmp_path: Path) -> None:
    _candidate_repo(tmp_path)
    prs = ReleasePRs([("bot", "APPROVED"), ("zé", "APPROVED")])  # autor e não aprovador
    data = PromoteInput(CONFIG, TRUSTED, None, [candidate_path(1)], "main")
    lines = promote(prs, Worktree(tmp_path), data)  # type: ignore[arg-type]
    assert "ACE001" in lines[0]
    assert prs.calls == []


def _check(base: dict[str, str], head: dict[str, str], changed: list[str]) -> ReleaseCheck:
    return ReleaseCheck(
        config=CONFIG,
        pr_number=5,
        changed=changed,
        base_files=frozenset(base),
        head_files=frozenset(head),
        read_base=base.get,
        read_head=head.get,
    )


def _rules(prs: Any, check: ReleaseCheck) -> list[str]:
    return [f.rule_id for f in release_findings(prs, check)]


def test_released_files_are_immutable() -> None:
    base = {candidate_path(1): "a"}
    head = {candidate_path(1): "b"}
    assert _rules(ReleasePRs(), _check(base, head, [candidate_path(1)])) == ["REL001"]


def test_new_candidate_waits_for_acceptance() -> None:
    doc = dump_yaml(Candidate(2, "homolog", "prod", "c" * 40, {}).to_doc())
    check = _check({}, {candidate_path(2): doc}, [candidate_path(2)])
    assert _rules(ReleasePRs(), check) == ["ACE001"]
    assert _rules(ReleasePRs([("ana", "APPROVED")]), check) == []


def _prod_change(acc_hash: str | None = None) -> ReleaseCheck:
    manifest = dump_yaml(
        Candidate(1, "homolog", "prod", "c" * 40, {"apps-api": ImageRef(IMG, D2)}).to_doc()
    )
    acc = Acceptance(1, acc_hash or manifest_hash(manifest), 41, ("ana",))
    prod = overlay_path("apps-api", "prod")
    base = {candidate_path(1): manifest}
    head = {**base, prod: _overlay(D2), acceptance_path(1): dump_yaml(acc.to_doc())}
    return _check(base, head, [prod, acceptance_path(1)])


def test_prod_digest_must_come_from_accepted_candidate() -> None:
    approved = [("ana", "APPROVED")]
    assert _rules(ReleasePRs(approved), _prod_change()) == []
    assert _rules(ReleasePRs(approved), _prod_change("f" * 64)) == ["REL002"]  # hash adulterado
    assert _rules(ReleasePRs(approved, merged=False), _prod_change()) == ["REL002"]
    assert _rules(ReleasePRs([]), _prod_change()) == ["REL002"]  # aceite sem aprovação real
    prod = overlay_path("apps-api", "prod")
    manual = _check({}, {prod: _overlay(D1)}, [prod])
    assert _rules(ReleasePRs(approved), manual) == ["REL002"]


BANCO = f"{IMG}-banco"
D3 = "sha256:" + "3" * 64


def _prod_with_migration(accepted: str, overlay: str) -> ReleaseCheck:
    ref = ImageRef(IMG, D2, (BANCO, accepted))
    manifest = dump_yaml(Candidate(1, "homolog", "prod", "c" * 40, {"apps-api": ref}).to_doc())
    acc = Acceptance(1, manifest_hash(manifest), 41, ("ana",))
    prod = overlay_path("apps-api", "prod")
    base = {candidate_path(1): manifest}
    images = _overlay(D2) + f"- name: {BANCO}\n  digest: {overlay}\n"
    head = {**base, prod: images, acceptance_path(1): dump_yaml(acc.to_doc())}
    return _check(base, head, [prod, acceptance_path(1)])


def test_prod_migration_digest_comes_from_the_same_accepted_candidate() -> None:
    """ADR 0037: a imagem de migração da candidata aceita entra; outra, não (REL002)."""
    approved = ReleasePRs([("ana", "APPROVED")])
    assert _rules(approved, _prod_with_migration(D3, D3)) == []
    assert _rules(approved, _prod_with_migration(D3, D1)) == ["REL002"]
