"""CLI de ponta a ponta contra um repositório git real (temporário)."""

import json
import subprocess
from pathlib import Path

import pytest

from hermes.adapters.yaml_loader import load_yaml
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
    registry = ["--registry", "ghcr.io/acme", "--repositorio", "Loja"]
    assert main(["init", "--repo", str(repo), *ENGINE, *registry]) == 0
    base = repo / "infra/kubernetes/kustomize/apps-api/base"
    assert "image: ghcr.io/acme/loja/apps-api" in (base / "deployment.yaml").read_text()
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


def test_plan_explains_skipped_targets_in_plain_words(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    base = git(repo, "rev-parse", "HEAD")
    write(repo, "infra/kubernetes/kustomize/apps-api/overlays/dev/kustomization.yaml")
    commit(repo, "chore: digest novo em dev")
    assert main(["plan", "--repo", str(repo), "--base", base, "--json"]) == 0
    reasons = {
        t["id"]: t["reasons"] for t in json.loads(capsys.readouterr().out)["plan"]["targets"]
    }
    assert reasons["apps-api"] == [
        "só mudaram os manifestos de implantação do target (infra/): "
        "eles são conferidos à parte e não pedem build"
    ]
    assert reasons["apps-web"] == ["nenhum arquivo do target nem das dependências dele mudou"]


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


def test_rollback_restores_the_image_of_that_time_under_the_base_name(tmp_path: Path) -> None:
    """A imagem daquela época volta em ``newName``; ``name`` segue o da base atual (ADR 0039)."""
    from hermes.adapters.git import GitRepo  # noqa: PLC0415
    from hermes.services.rollback import rollback_files  # noqa: PLC0415

    git(tmp_path, "init", "-q", "-b", "main")
    git(tmp_path, "config", "user.email", "dev@example.com")
    git(tmp_path, "config", "user.name", "dev")
    path = "infra/kubernetes/kustomize/loja-api/overlays/prod/kustomization.yaml"
    old, new = "sha256:" + "1" * 64, "sha256:" + "2" * 64
    write(tmp_path, path, f"images:\n- name: ghcr.io/acme/loja-loja-api\n  digest: {old}\n")
    commit(tmp_path, "v1")
    write(tmp_path, path, f"images:\n- name: ghcr.io/acme/loja-api\n  digest: {new}\n")
    head = commit(tmp_path, "v2")
    files = rollback_files(GitRepo(tmp_path), head, "prod", ["loja-api"])
    doc = load_yaml(files[path] or "", path)
    assert doc["images"] == [
        {"name": "ghcr.io/acme/loja-api", "newName": "ghcr.io/acme/loja-loja-api", "digest": old}
    ]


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


def test_docs_inside_a_target_do_not_change_its_hash(repo: Path) -> None:
    """Documentação na pasta do target (e da dependência) não muda hash nem versão."""
    from hermes.adapters.git import GitRepo  # noqa: PLC0415
    from hermes.services.content import target_hashes  # noqa: PLC0415
    from hermes.services.snapshot import take_snapshot  # noqa: PLC0415
    from hermes.services.versioning import target_versions  # noqa: PLC0415

    gitrepo = GitRepo(repo)

    def hashes() -> dict[str, str]:
        snap = take_snapshot(gitrepo, "HEAD")
        return target_hashes(gitrepo, snap.sha, snap.targets, snap.graph)

    def levels() -> dict[str, str]:
        targets = take_snapshot(gitrepo, "HEAD").targets
        ids = [t.id for t in targets]
        return {v.target: v.level for v in target_versions(gitrepo, "HEAD", targets, ids)}

    before, levels_before = hashes(), levels()
    for path in ("apps/api/docs/index.md", "apps/api/mkdocs.yml", "libs/core/catalog-info.yaml"):
        write(repo, path)
    commit(repo, "fix: techdocs")
    assert hashes() == before
    assert levels() == levels_before
    write(repo, "apps/api/src/docs/Guia.cs")
    commit(repo, "feat: guia")
    assert hashes()["apps-api"] != before["apps-api"]
