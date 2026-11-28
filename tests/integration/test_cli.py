"""CLI de ponta a ponta contra um repositório git real (temporário)."""

import json
import subprocess
from pathlib import Path

import pytest

from hermes.entrypoints.cli import main

ENGINE = ["--engine-repo", "acme/hermes-engine", "--engine-ref", "hermes/v0.1.0"]


def git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True
    ).stdout.strip()


def write(repo: Path, rel: str, content: str = "x\n") -> None:
    path = repo / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def commit(repo: Path, message: str) -> str:
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", message)
    return git(repo, "rev-parse", "HEAD")


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    git(tmp_path, "init", "-q", "-b", "main")
    git(tmp_path, "config", "user.email", "dev@example.com")
    git(tmp_path, "config", "user.name", "dev")
    write(tmp_path, "libs/core/Core.csproj", "<Project/>")
    write(
        tmp_path,
        "apps/api/Api.csproj",
        '<Project><ProjectReference Include="../../libs/core/Core.csproj"/></Project>',
    )
    write(tmp_path, "apps/web/angular.json", "{}")
    assert main(["init", "--repo", str(tmp_path), "--produto", "loja", *ENGINE]) == 0
    commit(tmp_path, "chore: init")
    return tmp_path


def test_init_is_idempotent(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["init", "--repo", str(repo), *ENGINE]) == 0
    assert "+ " not in capsys.readouterr().out


def test_init_creates_kustomize_base_and_doctor_checks_it(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    write(repo, "apps/api/Dockerfile", "FROM scratch\n")
    assert main(["doctor", "--repo", str(repo)]) == 2
    assert "✗ kustomize: targets com Dockerfile sem base" in capsys.readouterr().out
    assert main(["init", "--repo", str(repo), *ENGINE]) == 0
    assert "sem registry" in capsys.readouterr().out
    assert main(["init", "--repo", str(repo), *ENGINE, "--registry", "ghcr.io/acme"]) == 0
    base = repo / "infra/kubernetes/kustomize/apps-api/base"
    assert "image: ghcr.io/acme/loja-apps-api" in (base / "deployment.yaml").read_text()
    assert (base / "kustomization.yaml").is_file()
    assert not (repo / "infra/kubernetes/kustomize/apps-web").exists()
    capsys.readouterr()
    assert main(["doctor", "--repo", str(repo)]) == 0
    assert "✓ kustomize" in capsys.readouterr().out


def test_validate_and_doctor_pass(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["validate", "--repo", str(repo)]) == 0
    assert main(["doctor", "--repo", str(repo)]) == 0
    out = capsys.readouterr().out
    assert "✓ caller: usa o engine hermes/v0.1.0" in out


def test_plan_selects_lib_consumers(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    base = git(repo, "rev-parse", "HEAD")
    write(repo, "libs/core/Util.cs")
    commit(repo, "feat: util")
    assert main(["plan", "--repo", str(repo), "--base", base, "--json"]) == 0
    plan = json.loads(capsys.readouterr().out)["plan"]
    assert plan["waves"] == [["libs-core"], ["apps-api"]]
    selected = {t["id"] for t in plan["targets"] if t["selected"]}
    assert selected == {"libs-core", "apps-api"}


def test_pr_weakening_security_is_blocked(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    base = git(repo, "rev-parse", "HEAD")
    config = (repo / "hermes.yml").read_text().replace("nivel: bronze", "nivel: wood")
    write(repo, "hermes.yml", config)
    commit(repo, "chore: relax")
    assert main(["plan", "--repo", str(repo), "--base", base, "--why"]) == 3
    out = capsys.readouterr().out
    assert "GOV009" in out
    assert "nível bronze" in out


def test_shallow_clone_fails_closed(repo: Path, tmp_path_factory: pytest.TempPathFactory) -> None:
    write(repo, "apps/api/X.cs")
    commit(repo, "feat: x")
    clone = tmp_path_factory.mktemp("shallow") / "c"
    subprocess.run(["git", "clone", "-q", "--depth", "1", f"file://{repo}", str(clone)], check=True)
    assert main(["plan", "--repo", str(clone), "--base", "HEAD"]) == 4


def test_invalid_config_exits_2(repo: Path) -> None:
    write(repo, "hermes.yml", "version: 2\nprodutoo: x\n")
    assert main(["validate", "--repo", str(repo)]) == 2


def test_standard_layout_sln_and_shared_library(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    git(tmp_path, "init", "-q", "-b", "main")
    git(tmp_path, "config", "user.email", "dev@example.com")
    git(tmp_path, "config", "user.name", "dev")
    write(tmp_path, "shared/libraries/loja-core/loja-core.sln", "")
    write(tmp_path, "shared/libraries/loja-core/src/Loja.Core/Loja.Core.csproj", "<Project/>")
    write(tmp_path, "apps/backend/loja-api/loja-api.sln", "")
    ref = "../../../../../shared/libraries/loja-core/src/Loja.Core/Loja.Core.csproj"
    write(
        tmp_path,
        "apps/backend/loja-api/src/Loja.Api/Loja.Api.csproj",
        f'<Project><ProjectReference Include="{ref}"/></Project>',
    )
    write(
        tmp_path, "apps/backend/loja-api/tests/Loja.Api.Tests/Loja.Api.Tests.csproj", "<Project/>"
    )
    assert main(["init", "--repo", str(tmp_path), "--produto", "loja", *ENGINE]) == 0
    base = commit(tmp_path, "chore: init")
    write(tmp_path, "shared/libraries/loja-core/src/Loja.Core/Util.cs")
    commit(tmp_path, "feat: util")
    capsys.readouterr()
    assert main(["plan", "--repo", str(tmp_path), "--base", base, "--json"]) == 0
    plan = json.loads(capsys.readouterr().out)["plan"]
    assert plan["waves"] == [["loja-core"], ["loja-api"]]
    assert main(["doctor", "--repo", str(tmp_path)]) == 0
    assert "✓ padrão" in capsys.readouterr().out


def test_rollback_files_restore_previous_digest(tmp_path: Path) -> None:
    from hermes.adapters.git import GitRepo  # noqa: PLC0415
    from hermes.services.rollback import rollback_files  # noqa: PLC0415

    git(tmp_path, "init", "-q", "-b", "main")
    git(tmp_path, "config", "user.email", "dev@example.com")
    git(tmp_path, "config", "user.name", "dev")
    path = "infra/kubernetes/kustomize/loja-api/overlays/prod/kustomization.yaml"
    old, new = "sha256:" + "1" * 64, "sha256:" + "2" * 64
    origin = path.replace("kustomization.yaml", "hermes-origem.yaml")
    write(tmp_path, path, f"images:\n- name: img\n  digest: {old}\n")
    write(tmp_path, origin, f"alvo: loja-api\nimagem: img\ndigest: {old}\ncommit: aaa\n")
    commit(tmp_path, "v1")
    write(tmp_path, path, f"images:\n- name: img\n  digest: {new}\n")
    write(tmp_path, origin, f"alvo: loja-api\nimagem: img\ndigest: {new}\ncommit: bbb\n")
    head = commit(tmp_path, "v2")
    files = rollback_files(GitRepo(tmp_path), head, "prod", ["loja-api"])
    assert old in files[path]
    assert new not in files[path]
    assert "commit: aaa" in files[origin]


def test_rollback_removes_origin_of_the_leaving_digest(tmp_path: Path) -> None:
    """Estado anterior sem origem (engine antigo): a origem atual sai junto com o digest."""
    from hermes.adapters.git import GitRepo  # noqa: PLC0415
    from hermes.services.rollback import rollback_files  # noqa: PLC0415

    git(tmp_path, "init", "-q", "-b", "main")
    git(tmp_path, "config", "user.email", "dev@example.com")
    git(tmp_path, "config", "user.name", "dev")
    path = "infra/kubernetes/kustomize/loja-api/overlays/prod/kustomization.yaml"
    old, new = "sha256:" + "1" * 64, "sha256:" + "2" * 64
    origin = path.replace("kustomization.yaml", "hermes-origem.yaml")
    write(tmp_path, path, f"images:\n- name: img\n  digest: {old}\n")
    commit(tmp_path, "v1")
    write(tmp_path, path, f"images:\n- name: img\n  digest: {new}\n")
    write(tmp_path, origin, f"alvo: loja-api\nimagem: img\ndigest: {new}\ncommit: bbb\n")
    head = commit(tmp_path, "v2")
    files = rollback_files(GitRepo(tmp_path), head, "prod", ["loja-api"])
    assert old in (files[path] or "")
    assert files[origin] is None


def test_was_rolled_back_from_overlay_history(tmp_path: Path) -> None:
    from hermes.adapters.git import GitRepo  # noqa: PLC0415
    from hermes.services.rollback import was_rolled_back  # noqa: PLC0415

    git(tmp_path, "init", "-q", "-b", "main")
    git(tmp_path, "config", "user.email", "dev@example.com")
    git(tmp_path, "config", "user.name", "dev")
    path = "infra/kubernetes/kustomize/loja-api/overlays/dev/kustomization.yaml"
    d1, d2 = "sha256:" + "1" * 64, "sha256:" + "2" * 64
    write(tmp_path, path, f"images:\n- name: img\n  digest: {d1}\n")
    commit(tmp_path, "promover d1")
    write(tmp_path, path, f"images:\n- name: img\n  digest: {d2}\n")
    promoted = commit(tmp_path, "promover d2")
    assert not was_rolled_back(GitRepo(tmp_path), promoted, "dev")
    write(tmp_path, path, f"images:\n- name: img\n  digest: {d1}\n")
    back = commit(tmp_path, "volta")
    assert was_rolled_back(GitRepo(tmp_path), back, "dev")


def test_trusted_push_is_governed_by_merged_config(repo: Path) -> None:
    """Regressão: após merge de 'nivel: silver', o push na main deve rodar em silver."""
    from hermes.adapters.git import GitRepo  # noqa: PLC0415
    from hermes.services.planning import PlanPolicy, make_plan  # noqa: PLC0415

    base = git(repo, "rev-parse", "HEAD")
    write(
        repo,
        "hermes.yml",
        (repo / "hermes.yml").read_text().replace("nivel: bronze", "nivel: silver"),
    )
    head = commit(repo, "chore: silver")
    from datetime import date  # noqa: PLC0415

    pr = make_plan(GitRepo(repo), base, head, date.today(), PlanPolicy())
    push = make_plan(GitRepo(repo), base, head, date.today(), PlanPolicy(trusted=True))
    assert (pr.security.level, push.security.level) == ("bronze", "silver")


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
    releases = FakeReleases()
    lines = publish_release(
        releases,  # type: ignore[arg-type]
        GitRepo(repo),
        lambda tags: [f"{t.tag} gravada em {t.target}" for t in tags if not tagged.append(t.tag)],
        items,
        ["apps-api", "apps-web", "libs-core"],
    )
    assert releases.tags["apps-api/v0.1.0"] == build
    assert tagged == ["v0.1.0"]
    name, body = releases.releases["apps-api/v0.1.0"]
    assert name == "apps-api v0.1.0"
    assert "### Novidades\n\n- filtro por data" in body
    assert lines[0] == "tag apps-api/v0.1.0 criada"
    conflict = FakeReleases({"apps-api/v0.1.0": "f" * 40})
    out = publish_release(conflict, GitRepo(repo), lambda _: [], items, ["apps-api"])  # type: ignore[arg-type]
    assert out[0].startswith("! apps-api/v0.1.0 já foi liberada em outro commit")


def test_content_hash_changes_with_code_and_dependencies_only(repo: Path) -> None:
    from hermes.adapters.git import GitRepo  # noqa: PLC0415
    from hermes.services.content import target_hashes  # noqa: PLC0415
    from hermes.services.snapshot import take_snapshot  # noqa: PLC0415

    gitrepo = GitRepo(repo)

    def hashes() -> dict[str, str]:
        snap = take_snapshot(gitrepo, "HEAD")
        return target_hashes(gitrepo, snap.sha, snap.targets, snap.graph)

    before = hashes()
    write(repo, "hermes.yml", (repo / "hermes.yml").read_text() + "# comentário\n")
    commit(repo, "chore: config")
    assert hashes() == before
    write(repo, "libs/core/Util.cs")
    commit(repo, "feat: util")
    after = hashes()
    assert after["libs-core"] != before["libs-core"]
    assert after["apps-api"] != before["apps-api"]
    assert after["apps-web"] == before["apps-web"]
