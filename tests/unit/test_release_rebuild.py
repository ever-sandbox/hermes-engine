"""Reconstrução da mesma versão: ``<tag>+build.<N>`` (só metadado de build, SemVer)."""

from hermes.domain.release import REBUILD_LIMIT, rebuild_slot, rebuild_tag
from hermes.domain.versioning import latest_stable

ME, OTHER = "a" * 40, "b" * 40


def test_first_rebuild_is_two() -> None:
    assert rebuild_slot("api/v1.0.0", ME, {}.get) == 2
    assert rebuild_tag("api/v1.0.0", 2) == "api/v1.0.0+build.2"


def test_skips_rebuilds_of_other_commits_and_reuses_its_own() -> None:
    tags = {"api/v1.0.0+build.2": OTHER, "api/v1.0.0+build.3": ME}
    assert rebuild_slot("api/v1.0.0", ME, tags.get) == 3
    assert rebuild_slot("api/v1.0.0", "c" * 40, tags.get) == 4


def test_gives_up_after_the_limit() -> None:
    tags = {rebuild_tag("v1.0.0", n): OTHER for n in range(2, REBUILD_LIMIT + 2)}
    assert rebuild_slot("v1.0.0", ME, tags.get) is None


def test_rebuild_tags_never_count_as_a_new_version() -> None:
    """A próxima versão continua saindo de ``vX.Y.Z``: a reconstrução não sobe nada."""
    found = latest_stable(["api/v1.0.0", "api/v1.0.0+build.2", "api/v1.0.1+build.9"], "api/")
    assert str(found) == "1.0.0"
