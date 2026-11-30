"""Versão SemVer e liberação contra um repositório git real (temporário)."""

from pathlib import Path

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

    def tag_commit(self, tag: str, sha: str) -> str:
        if tag in self.tags:
            return "exists" if self.tags[tag] == sha else "conflict"
        self.tags[tag] = sha
        return "created"

    def create_release(self, tag: str, name: str, body: str) -> str:
        self.releases[tag] = (name, body)
        return f"https://example/releases/{tag}"


def test_release_tags_commit_image_and_publishes_notes(repo: Path) -> None:
    from hermes.adapters.git import GitRepo  # noqa: PLC0415
    from hermes.adapters.worktree import Worktree  # noqa: PLC0415
    from hermes.adapters.yaml_loader import dump_yaml  # noqa: PLC0415
    from hermes.domain.promotion import Origin, origin_path  # noqa: PLC0415
    from hermes.domain.release import Candidate, candidate_path  # noqa: PLC0415
    from hermes.services.release import publish_release, release_items  # noqa: PLC0415

    write(repo, "apps/api/A.cs")
    build = commit(repo, "feat(api): filtro por data")
    digest = "sha256:" + "a" * 64
    origin = Origin("apps-api", "ghcr.io/acme/loja-apps-api", digest, build, None, True, 1, "0.1.0")
    write(repo, origin_path("apps-api", "prod"), dump_yaml(origin.to_doc()))
    manifest = Candidate(1, "homolog", "prod", build, {"apps-api": (origin.image, digest)})
    write(repo, candidate_path(1), dump_yaml(manifest.to_doc()))
    commit(repo, "chore(hermes): promover prod com a candidata 1")
    items, notes = release_items(Worktree(repo), "prod", 1)
    assert notes == []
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
    conflict = FakeReleases({"apps-api/v0.1.0": "f" * 40})
    out = publish_release(
        conflict, GitRepo(repo), lambda _: [], items, ["apps-api"], announced.append
    )  # type: ignore[arg-type]
    assert len(announced) == 1  # nada criado: nenhum aviso novo
    assert out[0].startswith("⚠ apps-api: a versão 0.1.0 já existe (tag apps-api/v0.1.0")
    assert "com outro digest" in out[0]
    assert "título fix: (patch) ou feat: (minor)" in out[0]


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
    assert preview("chore: arruma")["apps-api"] == "1.2.0"
