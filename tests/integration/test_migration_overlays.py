"""Overlays com a imagem de migração (ADR 0037): leitura, promoção e rollback com git real."""

from pathlib import Path

import pytest

from hermes.adapters.git import GitRepo
from hermes.adapters.worktree import Worktree
from hermes.adapters.yaml_loader import dump_yaml, load_yaml
from hermes.domain.overlay_images import ImageRef
from hermes.domain.promotion import Origin, origin_path, overlay_path
from hermes.services.overlays import digests_in, origins_in, overlay_files
from hermes.services.rollback import rollback_files, was_rolled_back
from hermes.services.rollback_proof import proven_rollback
from tests.integration.test_cli import git

APP = "ghcr.io/acme/loja-api"
BANCO = "ghcr.io/acme/loja-api-banco"
A1, A2, B1, B2 = ("sha256:" + c * 64 for c in "abcd")
DEV, PROD = overlay_path("loja-api", "dev"), overlay_path("loja-api", "prod")


def _overlay(*images: tuple[str, str]) -> str:
    return dump_yaml(
        {
            "apiVersion": "kustomize.config.k8s.io/v1beta1",
            "kind": "Kustomization",
            "resources": ["../../base", "banco.yaml"],
            "components": ["../../../../components/liquibase"],
            "images": [{"name": n, "digest": d} for n, d in images],
        }
    )


def _write(root: Path, path: str, text: str) -> None:
    (root / path).parent.mkdir(parents=True, exist_ok=True)
    (root / path).write_text(text)


def test_digests_in_returns_the_app_with_its_migration(tmp_path: Path) -> None:
    _write(tmp_path, DEV, _overlay((APP, A1), (BANCO, B1)))
    _write(tmp_path, PROD, _overlay((APP, A1)))
    tree = Worktree(tmp_path)
    assert digests_in(tree, "dev") == {"loja-api": ImageRef(APP, A1, (BANCO, B1))}
    assert digests_in(tree, "prod") == {"loja-api": ImageRef(APP, A1)}


def test_promotion_copies_both_digests_and_adds_the_missing_entry(tmp_path: Path) -> None:
    _write(tmp_path, DEV, _overlay((APP, A2), (BANCO, B2)))
    _write(tmp_path, PROD, _overlay((APP, A1)))  # produção ainda sem a imagem de migração
    tree = Worktree(tmp_path)
    source = digests_in(tree, "dev")
    origin = Origin("loja-api", APP, A2, "c" * 40, migration=(BANCO, B2))
    files = overlay_files(tree, "prod", source, {"loja-api": origin})
    doc = load_yaml(files[PROD], PROD)
    assert doc["images"] == [{"name": APP, "digest": A2}, {"name": BANCO, "digest": B2}]
    assert doc["components"] == ["../../../../components/liquibase"]  # resto preservado
    written = load_yaml(files[origin_path("loja-api", "prod")], "origem")
    assert written["banco"] == {"imagem": BANCO, "digest": B2}
    _write(tmp_path, PROD, files[PROD])
    assert digests_in(tree, "prod") == source
    assert origins_in(tree, "dev", source) == {}  # dev sem origem gravada


@pytest.fixture
def repo(tmp_path: Path) -> GitRepo:
    git(tmp_path, "init", "-q", "-b", "main")
    git(tmp_path, "config", "user.email", "dev@example.com")
    git(tmp_path, "config", "user.name", "dev")
    for app, banco in ((A1, B1), (A2, B2)):
        _write(tmp_path, PROD, _overlay((APP, app), (BANCO, banco)))
        origin = Origin("loja-api", APP, app, "c" * 40, migration=(BANCO, banco))
        _write(tmp_path, origin_path("loja-api", "prod"), dump_yaml(origin.to_doc()))
        git(tmp_path, "add", "-A")
        git(tmp_path, "commit", "-qm", f"hermes: promover prod {app[7:10]}")
    return GitRepo(tmp_path)


def test_rollback_restores_both_digests_of_the_old_revision(repo: GitRepo) -> None:
    files = rollback_files(repo, "main", "prod", ["loja-api"])
    doc = load_yaml(files[PROD] or "", PROD)
    assert doc["images"] == [{"name": APP, "digest": A1}, {"name": BANCO, "digest": B1}]
    origin = load_yaml(files[origin_path("loja-api", "prod")] or "", "origem")
    assert origin["banco"] == {"imagem": BANCO, "digest": B1}
    assert proven_rollback(repo, "main", list(files), files.get)


def test_rolled_back_overlay_is_detected(repo: GitRepo) -> None:
    files = rollback_files(repo, "main", "prod", ["loja-api"])
    for path, text in files.items():
        _write(repo.root, path, text or "")
    git(repo.root, "commit", "-qam", "volta prod")
    assert was_rolled_back(repo, "main", "prod")


def test_rollback_without_migration_in_the_past_keeps_the_current_one(tmp_path: Path) -> None:
    git(tmp_path, "init", "-q", "-b", "main")
    git(tmp_path, "config", "user.email", "dev@example.com")
    git(tmp_path, "config", "user.name", "dev")
    for images in (((APP, A1),), ((APP, A2), (BANCO, B2))):
        _write(tmp_path, PROD, _overlay(*images))
        git(tmp_path, "add", "-A")
        git(tmp_path, "commit", "-qm", "promove")
    files = rollback_files(GitRepo(tmp_path), "main", "prod", ["loja-api"])
    doc = load_yaml(files[PROD] or "", PROD)
    # O banco não volta: a migração atual roda update num banco que já tem tudo dela.
    assert doc["images"] == [{"name": APP, "digest": A1}, {"name": BANCO, "digest": B2}]


def test_first_overlay_of_an_old_repo_keeps_the_base_name(tmp_path: Path) -> None:
    """ADR 0039: dev já foi promovido com <registry>/<target> (a base ainda usa esse nome); o
    primeiro overlay de prod leva a imagem <registry>/<repositório>/<target> em ``newName``."""
    new_app, new_banco = "ghcr.io/acme/loja/loja-api", "ghcr.io/acme/loja/loja-api-banco"
    _write(tmp_path, DEV, _overlay((APP, A1), (BANCO, B1)))
    tree = Worktree(tmp_path)
    built = {"loja-api": ImageRef(new_app, A2, (new_banco, B2))}
    dev = load_yaml(overlay_files(tree, "dev", built)[DEV], DEV)
    prod = load_yaml(overlay_files(tree, "prod", built)[PROD], PROD)
    expected = [
        {"name": APP, "newName": new_app, "digest": A2},
        {"name": BANCO, "newName": new_banco, "digest": B2},
    ]
    assert dev["images"] == expected
    assert prod["images"] == expected
    _write(tmp_path, PROD, dump_yaml(prod))
    assert digests_in(tree, "prod") == built
