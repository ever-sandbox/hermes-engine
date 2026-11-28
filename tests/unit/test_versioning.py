import pytest

from hermes.domain.versioning import (
    Version,
    build_tag,
    commit_level,
    latest_stable,
    next_version,
    tag_prefix,
)

UNITS = ["pix-api", "receipt-kit", "web"]


def test_latest_stable_ignores_prereleases_and_other_targets() -> None:
    tags = ["pix-api/v1.2.0", "pix-api/v1.10.0", "pix-api/v2.0.0-rc.1", "web/v9.0.0", "v3.0.0"]
    assert latest_stable(tags, "pix-api/") == Version(1, 10, 0)
    assert latest_stable(tags, "") == Version(3, 0, 0)
    assert latest_stable(tags, "receipt-kit/") is None
    assert tag_prefix("root", at_root=True) == ""
    assert tag_prefix("pix-api", at_root=False) == "pix-api/"


def test_next_version_from_levels() -> None:
    assert next_version(None, "") == Version(0, 1, 0)
    assert next_version(None, "patch") == Version(0, 1, 0)
    assert next_version(None, "major") == Version(1, 0, 0)
    assert next_version(Version(1, 4, 2), "minor") == Version(1, 5, 0)
    assert next_version(Version(1, 4, 2), "patch") == Version(1, 4, 3)
    assert next_version(Version(1, 4, 2), "") == Version(1, 4, 2)


@pytest.mark.parametrize(
    ("message", "unit", "level"),
    [
        ("feat: novo filtro", "pix-api", "minor"),
        ("fix(pix-api): arredonda", "pix-api", "patch"),
        ("feat(pix-api)!: troca contrato", "pix-api", "major"),
        ("fix: x\n\nBREAKING CHANGE: remove campo", "web", "major"),
        ("docs: readme", "pix-api", ""),
        ("feat(receipt-kit): só a lib", "pix-api", "patch"),
        ("feat(receipt-kit): só a lib", "receipt-kit", "minor"),
        ("fix(deps): atualiza", "web", "patch"),
        ("feat(pix-api): filtro\n\nVersao: pix-api=nenhuma", "pix-api", ""),
        ("chore: x\n\nVersao: web=major", "web", "major"),
    ],
)
def test_commit_level_rules(message: str, unit: str, level: str) -> None:
    assert commit_level(message, unit, UNITS) == level


def test_squash_body_blocks_count_as_commits() -> None:
    squash = (
        "Filtro e arredondamento (#12)\n\n"
        "* feat(pix-api): filtro por data\n\nVersao: receipt-kit=nenhuma\n\n"
        "* fix(receipt-kit,pix-api): arredondamento\n"
    )
    assert commit_level(squash, "pix-api", UNITS) == "minor"
    assert commit_level(squash, "receipt-kit", UNITS) == "patch"


def test_build_tag_is_oci_safe() -> None:
    assert build_tag(Version(1, 5, 0), 12, "abc1234def") == "1.5.0-build.12.abc1234"
    with pytest.raises(ValueError, match="inválidos"):
        build_tag("1.0.0", 1, "XYZ")
