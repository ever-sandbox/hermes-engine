"""Etiquetas de imagem não são movidas para outro digest."""

from hermes.domain.release import existing_tag_digest, tag_conflict

A = "sha256:" + "a" * 64
B = "sha256:" + "b" * 64


def test_reads_digest_from_last_log_line() -> None:
    assert existing_tag_digest(f"pulling...\n{A}\n") == A


def test_missing_tag_has_no_digest() -> None:
    assert existing_tag_digest("MANIFEST_UNKNOWN: manifest unknown") == ""
    assert existing_tag_digest("") == ""


def test_conflict_only_when_tag_points_elsewhere() -> None:
    assert tag_conflict(A, B)
    assert not tag_conflict(A, A)
    assert not tag_conflict("", B)
