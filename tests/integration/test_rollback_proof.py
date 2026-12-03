"""Rollback só é isento se cada digest já esteve no ambiente (histórico real do git)."""

from pathlib import Path

import pytest

from hermes.adapters.git import GitRepo
from hermes.adapters.yaml_loader import dump_yaml
from hermes.domain.promotion import Origin, origin_path, overlay_path, with_image_digest
from hermes.services.rollback import rollback_files
from hermes.services.rollback_proof import proven_rollback
from tests.integration.test_cli import git

IMAGE = "ghcr.io/acme/loja-api"
D1, D2, D3 = ("sha256:" + c * 64 for c in "123")
PATH, ORIGIN = overlay_path("loja-api", "prod"), origin_path("loja-api", "prod")


def _overlay(digest: str, **extra: object) -> str:
    return dump_yaml({**with_image_digest(None, IMAGE, digest), **extra})


@pytest.fixture
def repo(tmp_path: Path) -> GitRepo:
    git(tmp_path, "init", "-q", "-b", "main")
    git(tmp_path, "config", "user.email", "dev@example.com")
    git(tmp_path, "config", "user.name", "dev")
    for digest in (D1, D2):
        (tmp_path / PATH).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / PATH).write_text(_overlay(digest))
        origin = Origin("loja-api", IMAGE, digest, "c" * 40, version="1.0.0")
        (tmp_path / ORIGIN).write_text(dump_yaml(origin.to_doc()))
        git(tmp_path, "add", "-A")
        git(tmp_path, "commit", "-qm", f"hermes: promover prod {digest[7:10]}")
    return GitRepo(tmp_path)


def _proven(repo: GitRepo, files: dict[str, str | None]) -> bool:
    return proven_rollback(repo, "main", list(files), files.get)


def test_the_rollback_the_hermes_opens_is_proven(repo: GitRepo) -> None:
    files = rollback_files(repo, "main", "prod", ["loja-api"])
    assert set(files) == {PATH, ORIGIN}
    assert _proven(repo, files)


@pytest.mark.parametrize(
    "files",
    [
        {},
        {PATH: _overlay(D3)},
        {PATH: _overlay(D1, patches=[{"path": "x.yaml"}])},
        {PATH: _overlay(D1), "apps/loja-api/Program.cs": "x"},
        {PATH: _overlay(D1), f"{PATH.rsplit('/', 1)[0]}/patch.yaml": "x"},
        {PATH: dump_yaml(with_image_digest(None, "ghcr.io/outra/imagem", D1))},
        {PATH: None},
        {PATH: "- lista\n"},
        {PATH: _overlay(D1), ORIGIN: "alvo: inventado\n"},
        {overlay_path("loja-api", "dev"): _overlay(D1)},
    ],
)
def test_anything_else_is_not_a_rollback(repo: GitRepo, files: dict[str, str | None]) -> None:
    assert not _proven(repo, files)


def test_overlay_without_the_default_fields_still_counts(repo: GitRepo) -> None:
    for digest in (D1, D2):
        (repo.root / PATH).write_text(f"images:\n- name: {IMAGE}\n  digest: {digest}\n")
        git(repo.root, "commit", "-qam", "edita à mão")
    assert _proven(repo, rollback_files(repo, "main", "prod", ["loja-api"]))
