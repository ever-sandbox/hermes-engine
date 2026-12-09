"""Versão SemVer e liberação contra um repositório git real (temporário)."""

from pathlib import Path
from typing import Any

import pytest

from hermes.domain.overlay_images import ImageRef
from tests.integration.test_cli import commit, git, repo, write

__all__ = ["repo"]


def test_target_versions_from_tags_and_commits(repo: Path) -> None:
    from hermes.adapters.git import GitRepo  # noqa: PLC0415
    from hermes.domain.targets import discover_targets  # noqa: PLC0415
    from hermes.services.versioning import target_versions  # noqa: PLC0415

    write(repo, "apps/api/A.cs")
    commit(repo, "feat(api): primeira")
    git(repo, "tag", "apps-api/v1.2.0")
    write(repo, "apps/api/B.cs")
    commit(repo, "fix(api): ajuste")
    write(repo, "apps/web/x.ts")
    head = commit(repo, "feat(web): tela")
    gitrepo = GitRepo(repo)
    targets = discover_targets(gitrepo.list_files(head))
    found = {v.target: v for v in target_versions(gitrepo, head, targets, [t.id for t in targets])}
    assert (found["apps-api"].previous, found["apps-api"].version) == ("1.2.0", "1.2.1")
    assert (found["apps-web"].previous, found["apps-web"].version) == (None, "0.1.0")
    assert found["apps-web"].level == "minor"


class FakeReleases:
    def __init__(self, existing: dict[str, str] | None = None) -> None:
        self.tags = dict(existing or {})
        self.releases: dict[str, tuple[str, str]] = {}

    def tagged(self, tag: str) -> str | None:
        return self.tags.get(tag)

    def tag_commit(self, tag: str, sha: str) -> str:
        if tag in self.tags:
            return "exists" if self.tags[tag] == sha else "conflict"
        self.tags[tag] = sha
        return "created"

    def released_digest(self, tag: str) -> str | None:
        import re  # noqa: PLC0415

        found = re.search(r"@(sha256:[0-9a-f]{64})", self.releases.get(tag, ("", ""))[1])
        return found[1] if found else None

    def create_release(self, tag: str, name: str, body: str) -> str:
        self.releases[tag] = (name, body)
        return f"https://example/releases/{tag}"


def _candidate_items(repo: Path) -> tuple[list[Any], str]:
    """Candidata 1 em prod com apps-api 0.1.0 no commit do build: (itens, commit)."""
    from hermes.adapters.worktree import Worktree  # noqa: PLC0415
    from hermes.adapters.yaml_loader import dump_yaml  # noqa: PLC0415
    from hermes.domain.promotion import Origin, origin_path  # noqa: PLC0415
    from hermes.domain.release import Candidate, candidate_path  # noqa: PLC0415
    from hermes.services.release import release_items  # noqa: PLC0415

    write(repo, "apps/api/A.cs")
    build = commit(repo, "feat(api): filtro por data")
    digest = "sha256:" + "a" * 64
    origin = Origin("apps-api", "ghcr.io/acme/loja-apps-api", digest, build, None, True, 1, "0.1.0")
    write(repo, origin_path("apps-api", "prod"), dump_yaml(origin.to_doc()))
    manifest = Candidate(1, "homolog", "prod", build, {"apps-api": ImageRef(origin.image, digest)})
    write(repo, candidate_path(1), dump_yaml(manifest.to_doc()))
    commit(repo, "chore(hermes): promover prod com a candidata 1")
    items, notes = release_items(Worktree(repo), "prod", 1)
    assert notes == []
    return items, build


def test_release_tags_commit_image_and_publishes_notes(repo: Path) -> None:
    from hermes.adapters.git import GitRepo  # noqa: PLC0415
    from hermes.services.release import publish_release  # noqa: PLC0415

    items, build = _candidate_items(repo)
    tagged: list[str] = []
    announced: list[object] = []
    releases = FakeReleases()
    lines = publish_release(
        releases,  # type: ignore[arg-type]
        GitRepo(repo),
        lambda tags: [f"{t.tag} gravada em {t.target}" for t in tags if not tagged.append(t.tag)],
        items,
        ["apps-api", "apps-web", "libs-core"],
        announced.append,
    )
    assert announced == [
        [("apps-api", "apps-api v0.1.0", "https://example/releases/apps-api/v0.1.0")]
    ]
    assert releases.tags["apps-api/v0.1.0"] == build
    assert tagged == ["v0.1.0"]
    name, body = releases.releases["apps-api/v0.1.0"]
    assert name == "apps-api v0.1.0"
    assert "### Novidades\n\n- filtro por data" in body
    assert lines[0] == "tag apps-api/v0.1.0 criada"


def test_rebuild_of_the_same_content_gets_no_new_tag_nor_release(repo: Path) -> None:
    """Versão é conteúdo, imagem é digest (ADR 0033): a imagem reconstruída fica com a versão."""
    from hermes.adapters.git import GitRepo  # noqa: PLC0415
    from hermes.services.release import publish_release  # noqa: PLC0415

    items, _ = _candidate_items(repo)
    same = git(repo, "rev-parse", "HEAD")  # o commit da promoção: o mesmo conteúdo do target
    releases = FakeReleases({"apps-api/v0.1.0": same})
    image_tags: list[str] = []
    announced: list[object] = []
    out = publish_release(
        releases,  # type: ignore[arg-type]
        GitRepo(repo),
        lambda tags: image_tags.extend(t.tag for t in tags) or [],
        items,
        ["apps-api"],
        announced.append,
    )
    assert out[0].startswith("apps-api: imagem reconstruída da versão 0.1.0 (mesmo conteúdo")
    assert "sem tag nem Release novos" in out[0]
    assert releases.tags == {"apps-api/v0.1.0": same}
    assert releases.releases == {}
    assert image_tags == []  # a etiqueta v0.1.0 continua no digest da liberação
    assert announced == []


def test_new_content_with_a_taken_version_gets_the_next_free_one(repo: Path) -> None:
    from hermes.adapters.git import GitRepo  # noqa: PLC0415
    from hermes.services.release import publish_release  # noqa: PLC0415

    items, build = _candidate_items(repo)
    write(repo, "apps/api/A.cs", "outro conteúdo")
    other = commit(repo, "fix(api): outra coisa")
    releases = FakeReleases({"apps-api/v0.1.0": other, "apps-api/v0.1.1": "e" * 40})
    image_tags: list[str] = []
    out = publish_release(
        releases,  # type: ignore[arg-type]
        GitRepo(repo),
        lambda tags: image_tags.extend(t.tag for t in tags) or [],
        items,
        ["apps-api"],
        None,
    )
    assert out[0] == "tag apps-api/v0.1.2 criada (a 0.1.0 já era de outro conteúdo)"
    assert releases.tags["apps-api/v0.1.2"] == build
    assert image_tags == ["v0.1.2"]
    name, body = releases.releases["apps-api/v0.1.2"]
    assert name == "apps-api v0.1.2"
    assert "a 0.1.0 já era de outro conteúdo" in body
    # Reexecução: a versão nova já é deste commit, nada novo.
    again = publish_release(releases, GitRepo(repo), lambda _: [], items, ["apps-api"], None)  # type: ignore[arg-type]
    assert again[0].startswith("tag apps-api/v0.1.2 já existia")
    # Commit da tag que o clone não conhece: sem como comparar, vai sem tag nem Release.
    unknown = FakeReleases({"apps-api/v0.1.0": "f" * 40})
    out = publish_release(unknown, GitRepo(repo), lambda _: [], items, ["apps-api"], None)  # type: ignore[arg-type]
    assert out[0].startswith("⚠ apps-api: a versão 0.1.0 já existe (tag apps-api/v0.1.0 ")
    assert unknown.releases == {}


def test_pr_version_preview_uses_the_pr_title(repo: Path) -> None:
    from hermes.adapters.git import GitRepo  # noqa: PLC0415
    from hermes.domain.targets import discover_targets  # noqa: PLC0415
    from hermes.services.versioning import PrPreview, target_versions  # noqa: PLC0415

    write(repo, "apps/api/A.cs")
    commit(repo, "feat(api): primeira")
    git(repo, "tag", "apps-api/v1.2.0")
    git(repo, "tag", "apps-web/v2.0.0")
    write(repo, "apps/web/x.ts")
    base = commit(repo, "fix(web): na base")
    git(repo, "checkout", "-q", "-b", "feature")
    write(repo, "apps/api/B.cs")
    head = commit(repo, "fix(api): commit da branch")
    gitrepo = GitRepo(repo)
    targets = discover_targets(gitrepo.list_files(head))
    ids = [t.id for t in targets]

    def preview(title: str | None) -> dict[str, str]:
        pr = PrPreview(base, title) if title else None
        return {v.target: v.version for v in target_versions(gitrepo, head, targets, ids, pr)}

    assert preview(None)["apps-api"] == "1.2.1"
    assert preview("fix: ajuste")["apps-api"] == "1.2.1"
    assert preview("feat: tela nova")["apps-api"] == "1.3.0"
    # Alvo que o PR não toca não ganha o título; os commits da base continuam contando.
    assert preview("feat: tela nova")["apps-web"] == "2.0.1"
    # Mudou arquivo do target: pelo menos PATCH, mesmo com chore: (ADR 0033).
    assert preview("chore: arruma")["apps-api"] == "1.2.1"


@pytest.mark.parametrize("digest", ["a", "b"])
def test_same_image_as_the_last_release_gets_no_new_tag_nor_release(
    repo: Path, digest: str
) -> None:
    """produção com o mesmo digest da última liberação (revert que volta ao conteúdo
    anterior) não cria tag nem Release, como a reconstrução."""
    from hermes.adapters.git import GitRepo  # noqa: PLC0415
    from hermes.adapters.worktree import Worktree  # noqa: PLC0415
    from hermes.services.release import (  # noqa: PLC0415
        Tags,
        publish_release,
        taken_notice,
        taken_versions,
    )

    items, build = _candidate_items(repo)
    git(repo, "tag", "apps-api/v0.0.9", f"{build}~1")
    releases = FakeReleases({"apps-api/v0.0.9": git(repo, "rev-parse", f"{build}~1")})
    footer = f"imagem `ghcr.io/acme/loja-apps-api@sha256:{digest * 64}` · commit"
    releases.releases["apps-api/v0.0.9"] = ("apps-api v0.0.9", f"notas\n\n---\n{footer}")
    image_tags: list[str] = []
    out = publish_release(
        releases,  # type: ignore[arg-type]
        GitRepo(repo),
        lambda tags: image_tags.extend(t.tag for t in tags) or [],
        items,
        ["apps-api"],
        None,
    )
    lookup = Tags(
        releases.tagged, released_digest=releases.released_digest, listed=GitRepo(repo).tags
    )
    digests = {"apps-api": ImageRef("ghcr.io/acme/loja-apps-api", "sha256:" + "a" * 64)}
    ahead = taken_versions(lookup, Worktree(repo), "prod", digests)
    if digest == "a":
        assert out == [
            "apps-api: mesma imagem da apps-api/v0.0.9 (sha256:aaaaaaaaaaaa…): sem tag nem "
            "Release novos; a versão 0.1.0 não é criada"
        ]
        assert "apps-api/v0.1.0" not in releases.tags
        assert image_tags == []
        assert [taken_notice(i) for i in ahead] == [
            "apps-api vai para produção com a mesma imagem da apps-api/v0.0.9: sem tag nem "
            "Release novos (a versão 0.1.0 não é criada)."
        ]
    else:
        assert out[0] == "tag apps-api/v0.1.0 criada"
        assert image_tags == ["v0.1.0"]
        assert ahead == []


def test_released_digest_reads_the_hermes_footer() -> None:
    from hermes.adapters.github_releases import Releases  # noqa: PLC0415

    digest = "sha256:" + "c" * 64

    class Gh:
        def get(self, path: str) -> Any:
            bodies = {
                "v1.0.0": f"x\n\n---\nCandidata 3 · imagem `r/a@{digest}` · commit",
                "v0.9.0": "à mão",
            }
            tag = path.rsplit("/", 1)[-1]
            return {"body": bodies[tag]} if tag in bodies else None

    releases = Releases(Gh(), "acme/loja")  # type: ignore[arg-type]
    assert releases.released_digest("v1.0.0") == digest
    assert releases.released_digest("v0.9.0") is None
    assert releases.released_digest("v2.0.0") is None
