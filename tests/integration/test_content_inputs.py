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


def test_migrations_are_content_of_their_target_only(repo: GitRepo) -> None:
    """ADR 0037: mudar só a migração gera versão nova (hash novo) do target dono da pasta."""
    path = "infra/database/liquibase/catalogo-api/changelog-master.xml"
    assert _changed_by(repo, path) == {"catalogo-api"}


def test_migrations_count_for_the_root_target_too(repo: GitRepo) -> None:
    _commit(repo.root, {"Raiz.csproj": "<Project/>\n"})
    assert _changed_by(repo, "infra/database/liquibase/root/changes/001.sql") == {"root"}


def test_migration_change_selects_and_versions_its_target(repo: GitRepo) -> None:
    from hermes.domain.impact import select_targets  # noqa: PLC0415
    from hermes.services.versioning import target_versions  # noqa: PLC0415

    targets = discover_targets(repo.list_files("main"))
    path = "infra/database/liquibase/catalogo-api/changelog-master.xml"
    selection = select_targets([path, "infra/kubernetes/x.yaml"], targets, {})
    assert selection.reasons == {"catalogo-api": (f"migração de banco alterada: {path}",)}
    assert select_targets(["infra/database/liquibase/outro/x.xml"], targets, {}).reasons == {}
    git(repo.root, "tag", "catalogo-api/v1.0.0")
    _commit(repo.root, {path: "<databaseChangeLog/>\n"})
    found = target_versions(repo, "main", targets, [t.id for t in targets])
    assert {v.target: v.version for v in found}["catalogo-api"] == "1.0.1"


def test_root_target_versions_with_its_migrations(repo: GitRepo) -> None:
    from hermes.services.versioning import target_versions  # noqa: PLC0415

    _commit(repo.root, {"Raiz.csproj": "<Project/>\n"})
    git(repo.root, "tag", "v1.0.0")
    _commit(repo.root, {"infra/database/liquibase/root/changes/001.sql": "select 1;\n"})
    targets = [t for t in discover_targets(repo.list_files("main")) if not t.path]
    (found,) = target_versions(repo, "main", targets, ["root"])
    assert found.version == "1.0.1"
