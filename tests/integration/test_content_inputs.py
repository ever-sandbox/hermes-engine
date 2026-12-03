"""Hash de conteúdo com as entradas compartilhadas do build, sobre um repositório git real."""

from pathlib import Path

import pytest

from hermes.adapters.git import GitRepo
from hermes.domain.targets import discover_targets
from hermes.services.content import target_hashes
from tests.integration.test_cli import git

FILES = {
    "hermes.yml": "version: 2\n",
    ".github/workflows/hermes.yml": "on: push\n",
    "apps/backend/catalogo/api/Api.csproj": "<Project/>\n",
    "apps/backend/catalogo/importador/Imp.csproj": "<Project/>\n",
    "apps/frontend/portal/Portal.csproj": "<Project/>\n",
}


@pytest.fixture
def repo(tmp_path: Path) -> GitRepo:
    git(tmp_path, "init", "-q", "-b", "main")
    git(tmp_path, "config", "user.email", "dev@example.com")
    git(tmp_path, "config", "user.name", "dev")
    _commit(tmp_path, FILES)
    return GitRepo(tmp_path)


def _commit(root: Path, files: dict[str, str]) -> None:
    for name, text in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text)
    git(root, "add", "-A")
    git(root, "commit", "-qm", "chore: x")


def _changed_by(repo: GitRepo, path: str) -> set[str]:
    """IDs dos targets cujo hash muda quando ``path`` passa a existir."""
    before = _hashes(repo)
    _commit(repo.root, {path: "novo\n"})
    after = _hashes(repo)
    return {t for t in before if before[t] != after[t]}


def _hashes(repo: GitRepo) -> dict[str, str]:
    targets = discover_targets(repo.list_files("main"))
    return target_hashes(repo, "main", targets, {})


@pytest.mark.parametrize(
    "path",
    [
        "global.json",
        "Directory.Build.props",
        "Directory.Build.targets",
        "Directory.Packages.props",
        "nuget.config",
        "NuGet.Config",
        "package-lock.json",
        "apps/Directory.Build.props",
    ],
)
def test_shared_build_input_changes_every_target(repo: GitRepo, path: str) -> None:
    assert _changed_by(repo, path) == set(_hashes(repo))


@pytest.mark.parametrize(
    "path", ["apps/backend/catalogo/comum.props", "apps/backend/catalogo/Directory.Build.props"]
)
def test_bounded_context_root_changes_only_its_targets(repo: GitRepo, path: str) -> None:
    changed = _changed_by(repo, path)
    assert len(changed) == 2
    assert not any("portal" in t for t in changed)


@pytest.mark.parametrize(
    "path",
    [
        "hermes.yml",
        ".hermes/waivers.yml",
        ".github/workflows/outro.yml",
        "README.md",
        "docs/global.json",
        "apps/backend/catalogo/docs/index.md",
        "apps/backend/catalogo/catalog-info.yaml",
        "infra/Directory.Build.props",
    ],
)
def test_hermes_configuration_and_docs_change_nothing(repo: GitRepo, path: str) -> None:
    assert _changed_by(repo, path) == set()


def test_repo_without_shared_inputs_keeps_the_hash(repo: GitRepo) -> None:
    """Só quem tem esses arquivos reconstrói uma vez ao atualizar o engine."""
    from hermes.domain.content_hash import content_hash  # noqa: PLC0415

    entries = repo.tree_entries("main", ("apps/frontend/portal",))
    portal = next(h for t, h in _hashes(repo).items() if "portal" in t)
    assert portal == content_hash(entries)


def test_target_at_the_root_does_not_hide_the_shared_inputs(repo: GitRepo) -> None:
    _commit(repo.root, {"Raiz.csproj": "<Project/>\n"})
    assert _changed_by(repo, "global.json") == set(_hashes(repo))
