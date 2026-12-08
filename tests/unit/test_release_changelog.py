from pathlib import Path

import pytest
from tools.changelog import (
    ROOT,
    check_changelog,
    main,
    parse_version,
    release_notes,
    sections,
    unwrap,
)
from tools.guards import main as guards_main

CHANGELOG = """# Changelog

Intro que não é de versão.

## Em desenvolvimento

### O que muda para você

- Ainda não saiu.

## v1.2.0 (08/12/2026)

### O que muda para você

- Regra nova ([ADR 0035](docs/adr/0035.md)), com texto quebrado
  em duas linhas.
- Link externo [aqui](https://exemplo.dev/x) e âncora [a](#topo).

### Precisa fazer algo?

- Não.

## v1.1.0 (01/12/2026)

- Antiga.
"""


def _repo(tmp_path: Path, version: str, changelog: str | None = CHANGELOG) -> Path:
    (tmp_path / "pyproject.toml").write_text(f'[project]\nname = "x"\nversion = "{version}"\n')
    if changelog is not None:
        (tmp_path / "CHANGELOG.md").write_text(changelog)
    return tmp_path


@pytest.mark.parametrize("raw", ["hermes/v1.2.0", "v1.2.0", "1.2.0", " 1.2.0\n"])
def test_parse_version_accepts_tag_and_plain(raw: str) -> None:
    assert parse_version(raw) == "1.2.0"


@pytest.mark.parametrize("raw", ["hermes/1.2", "latest", "hermes/v1.2.0/x"])
def test_parse_version_rejects_garbage(raw: str) -> None:
    with pytest.raises(ValueError, match="versão inválida"):
        parse_version(raw)


def test_sections_only_versions_without_heading() -> None:
    found = sections(CHANGELOG)
    assert list(found) == ["1.2.0", "1.1.0"]
    assert found["1.1.0"] == "- Antiga."
    assert found["1.2.0"].startswith("### O que muda para você")
    assert "Ainda não saiu" not in found["1.2.0"]


def test_release_notes_rewrites_relative_links_to_the_tag() -> None:
    notes = release_notes(CHANGELOG, "hermes/v1.2.0", repo="dono/repo")
    assert "](https://github.com/dono/repo/blob/hermes/v1.2.0/docs/adr/0035.md)" in notes
    assert "](https://exemplo.dev/x)" in notes
    assert "](#topo)" in notes
    assert notes.endswith("- Não.\n")


def test_release_notes_without_repo_keeps_links() -> None:
    assert "](docs/adr/0035.md)" in release_notes(CHANGELOG, "1.2.0")


def test_release_notes_unwraps_soft_breaks() -> None:
    notes = release_notes(CHANGELOG, "1.2.0")
    assert "quebrado em duas linhas." in notes
    assert "### Precisa fazer algo?\n\n- Não." in notes


def test_unwrap_keeps_lists_headings_tables_and_code() -> None:
    body = "### T\n- a\n  b\n- c\n\n| x |\n| y |\n```\nl1\nl2\n```\n1. um\n2. dois"
    assert unwrap(body) == "### T\n- a b\n- c\n\n| x |\n| y |\n```\nl1\nl2\n```\n1. um\n2. dois"


def test_prerelease_falls_back_to_stable_section() -> None:
    assert release_notes(CHANGELOG, "hermes/v1.2.0-rc.1") == release_notes(CHANGELOG, "1.2.0")


def test_missing_section_fails() -> None:
    with pytest.raises(LookupError, match=r"## v9\.9\.9"):
        release_notes(CHANGELOG, "9.9.9")


def test_main_writes_file_and_fails_without_section(tmp_path: Path) -> None:
    root = _repo(tmp_path, "1.2.0")
    out = tmp_path / "notas.md"
    assert main(["hermes/v1.1.0", "--saida", str(out)], root=root) == 0
    assert out.read_text() == "- Antiga.\n"
    assert main(["hermes/v3.0.0"], root=root) == 1


def test_guard_passes_when_version_has_section(tmp_path: Path) -> None:
    assert check_changelog(_repo(tmp_path, "1.2.0")) == []


def test_guard_fails_on_bump_without_section(tmp_path: Path) -> None:
    root = _repo(tmp_path, "1.3.0")
    [problem] = check_changelog(root)
    assert "1.3.0" in problem
    assert guards_main(["changelog"], root=root) == 1


def test_guard_fails_without_changelog(tmp_path: Path) -> None:
    assert check_changelog(_repo(tmp_path, "1.2.0", changelog=None)) == ["CHANGELOG.md não existe"]


def test_repo_changelog_covers_current_version() -> None:
    assert check_changelog(ROOT) == []
