"""Produção não muda fora do caminho aprovado: render na base e no head (ADR 0029)."""

import json
from collections.abc import Callable, Iterator
from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path
from typing import Any, ClassVar

import pytest

from hermes.adapters.containers import RunResult
from hermes.adapters.git import GitRepo
from hermes.adapters.worktree import Worktree
from hermes.contracts.org_config import SecurityFloor
from hermes.contracts.report import HermesReport
from hermes.domain.ci_event import EventFacts
from hermes.domain.levels import Enforcement, GateMode, SecurityLevel
from hermes.domain.promotion import overlay_path
from hermes.entrypoints import platform_commands, production_context
from hermes.entrypoints.cli import main
from hermes.entrypoints.production_context import compared_revisions
from hermes.services import ci_run
from hermes.services.execute import ExecOptions, ExecOutcome
from hermes.services.production_render import RenderOutcome, RenderRequest, production_render
from tests.integration.kustomize_fake import FakeKustomize
from tests.integration.test_cli import commit, git, write
from tests.unit.fake_hub import FakeHub

ROOT = "infra/kubernetes/kustomize/api"
D1, D2, D3 = ("sha256:" + c * 64 for c in "123")
IMAGE = "ghcr.io/acme/api"
DEPLOY = f"kind: Deployment\nimage: {IMAGE}\nreplicas: 1\n"
OVERLAYS = {e: overlay_path("api", e) for e in ("dev", "prod")}
KUSTOM = "resources: [../../base]\nimages:\n- name: {name}\n  digest: {digest}\n"
HERMES_YML = """version: 2
produto: loja
ciclo:
  ambientes:
    - nome: dev
    - nome: prod
      promove_de: dev
      producao: true
seguranca: {nivel: wood}
engine: {ref: hermes/v0.33.0}
"""
ORG_YML = """version: 1
engine: {repo: acme/hermes-engine, ref: hermes/v0.33.0}
registry: ghcr.io/acme
aprovadores_padrao: [lia]
"""

Change = Callable[[Path], None]


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    git(tmp_path, "init", "-q", "-b", "main")
    git(tmp_path, "config", "user.email", "dev@example.com")
    git(tmp_path, "config", "user.name", "dev")
    write(tmp_path, "hermes.yml", HERMES_YML)
    write(tmp_path, "apps/loja/api/Api.csproj", "<Project/>")
    write(tmp_path, f"{ROOT}/base/kustomization.yaml", "resources: [deployment.yaml]\n")
    write(tmp_path, f"{ROOT}/base/deployment.yaml", DEPLOY)
    for path in OVERLAYS.values():
        write(tmp_path, path, KUSTOM.format(name=IMAGE, digest=D1))
    commit(tmp_path, "chore: base")
    return tmp_path


def _render(
    repo: Path, change: Change, frozen: tuple[str, ...] = (), **extra: Any
) -> tuple[RenderOutcome, FakeKustomize]:
    git(repo, "checkout", "-q", "-B", "pr", "main")
    change(repo)
    commit(repo, "x")
    fake = FakeKustomize()
    request = RenderRequest("main", "pr", {"prod"}, frozen, "ghcr.io/acme")
    values: dict[str, Any] = {"renderer": fake, **extra}
    return production_render(GitRepo(repo), request, **values), fake


def _file(path: str, text: str) -> Change:
    return lambda root: write(root, path, text)


def _rules(outcome: RenderOutcome) -> list[str]:
    return [f.rule_id for f in outcome.findings]


def test_pr_without_manifests_renders_nothing(repo: Path) -> None:
    outcome, fake = _render(repo, _file("apps/loja/api/X.cs", "x"))
    assert (outcome, fake.asked) == (RenderOutcome(), [])


def test_base_change_reaches_production_and_only_the_checked_environments(repo: Path) -> None:
    replicas = _file(f"{ROOT}/base/deployment.yaml", DEPLOY.replace("1\n", "3\n"))
    outcome, fake = _render(repo, replicas)
    assert outcome.touched == ((f"{ROOT}/overlays/prod", "prod"),)
    assert (outcome.refs, outcome.findings) == ((), ())  # a mesma imagem já estava em produção
    assert [a.split("/", 1)[0] for a in fake.asked] == ["base", "head"]
    frozen, _ = _render(repo, replicas, frozen=("dev",))
    assert frozen.environments == {"dev", "prod"}


def test_change_that_does_not_reach_the_render_does_not_count(repo: Path) -> None:
    outcome, _ = _render(repo, _file(f"{ROOT}/base/LEIAME.txt", "x"))
    assert outcome.environments == frozenset()


def test_dev_overlay_does_not_touch_production(repo: Path) -> None:
    outcome, fake = _render(repo, _file(OVERLAYS["dev"], KUSTOM.format(name=IMAGE, digest=D2)))
    assert (outcome.touched, fake.asked) == ((), [])


def test_without_containers_any_change_in_reach_counts(repo: Path) -> None:
    outcome, _ = _render(repo, _file(f"{ROOT}/base/LEIAME.txt", "x"), renderer=None)
    assert outcome.environments == {"prod"}


@pytest.mark.parametrize(
    "image",
    ["docker.io/evil/api:1", f"docker.io/evil/api@{D2}", f"{IMAGE}:v1@{D2}", "ghcr.io/acme/api:1"],
)
def test_image_out_of_the_registry_or_without_digest_is_refused(repo: Path, image: str) -> None:
    sidecar = f"kind: Pod\nspec: {{initContainers: [{{image: '{image}'}}]}}\n"

    def change(root: Path) -> None:
        write(root, f"{ROOT}/base/sidecar.yaml", sidecar)
        resources = "resources: [deployment.yaml, sidecar.yaml]\n"
        write(root, f"{ROOT}/base/kustomization.yaml", resources)

    assert "CFG011" in _rules(_render(repo, change)[0])


def test_patch_and_new_name_are_seen_as_they_run(repo: Path) -> None:
    def patch(root: Path) -> None:
        write(root, f"{ROOT}/overlays/prod/p.yaml", f"image: {IMAGE}x@{D2}\n")
        write(root, OVERLAYS["prod"], "resources: [../../base]\npatches: [{path: p.yaml}]\n")

    outcome, _ = _render(repo, patch)
    assert outcome.verify == (("api", f"{IMAGE}x@{D2}"),)
    renamed = KUSTOM.format(name=IMAGE, digest=D2) + "  newName: ghcr.io/evil/x\n"
    outcome, _ = _render(repo, _file(OVERLAYS["prod"], renamed))
    assert _rules(outcome) == ["CFG011"]
    assert outcome.verify == ()  # recusada: nada é consultado no registry que o PR escolheu


@pytest.mark.parametrize(
    ("path", "text", "problem"),
    [
        (f"{ROOT}/overlays/prod/kustomization.yml", "resources: []\n", "um só kustomization"),
        (f"{ROOT}/base/Kustomization", "resources: []\n", "um só kustomization"),
        (OVERLAYS["prod"], "resources: ['https://x.example/d.yaml']\n", "referência remota"),
        (OVERLAYS["prod"], "resources: [github.com/acme/x]\n", "referência remota"),
        (OVERLAYS["prod"], "resources: ['git@x.example:a/b']\n", "referência remota"),
        (OVERLAYS["prod"], "components: ['../../base?ref=main']\n", "referência remota"),
        (OVERLAYS["prod"], "patches: [{path: 'https://x.example/p.yaml'}]\n", "referência remota"),
        (
            OVERLAYS["prod"],
            "configMapGenerator: [{name: x, files: ['a=https://x.example/p']}]\n",
            "referência remota",
        ),
        (OVERLAYS["prod"], "openapi: {path: 'https://x.example/p'}\n", "referência remota"),
        (OVERLAYS["prod"], "Resources: [../../base]\n", "fora do padrão"),
        (OVERLAYS["prod"], "patches: [{Path: x}]\n", "fora do padrão"),
        (OVERLAYS["prod"], "helmCharts: [{name: x}]\n", "fora do padrão"),
        (OVERLAYS["prod"], "resources: [../../../../../../../fora]\n", "fora do repositório"),
        (OVERLAYS["prod"], "resources: [/etc]\n", "fora do repositório"),
        (OVERLAYS["prod"], "resources: [../../base/deployment.yaml]\n", "fora da pasta"),
        (OVERLAYS["prod"], "patches: [{path: ../dev/kustomization.yaml}]\n", "fora da pasta"),
        (OVERLAYS["prod"], "resources: [sumiu.yaml]\n", "não existe"),
        (OVERLAYS["prod"], "resources: [", "YAML inválido"),
        (OVERLAYS["prod"], "- x\n", "não é um kustomization"),
    ],
)
def test_structure_that_cannot_be_checked_is_refused(
    repo: Path, path: str, text: str, problem: str
) -> None:
    outcome, _ = _render(repo, _file(path, text))
    assert outcome.environments == {"prod"}
    assert "CFG015" in _rules(outcome)
    assert any(problem in f.message for f in outcome.findings)


def test_symlink_in_reach_is_refused(repo: Path) -> None:
    write(repo, "fora.yaml", DEPLOY)
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "fora")

    def change(root: Path) -> None:
        (root / f"{ROOT}/base/deployment.yaml").unlink()
        (root / f"{ROOT}/base/deployment.yaml").symlink_to(root / "fora.yaml")

    outcome, _ = _render(repo, change)
    assert "link simbólico" in outcome.findings[0].message


def test_component_outside_the_usual_folder_is_followed(repo: Path) -> None:
    write(repo, "shared/k8s/kustomization.yaml", "kind: Component\nresources: [c.yaml]\n")
    write(repo, "shared/k8s/c.yaml", "kind: X\nvalor: 1\n")
    write(
        repo,
        OVERLAYS["prod"],
        "resources: [../../base]\ncomponents: [../../../../../../shared/k8s]\n",
    )
    commit(repo, "chore: componente")
    outcome, _ = _render(repo, _file("shared/k8s/c.yaml", "kind: X\nvalor: 2\n"))
    assert outcome.environments == {"prod"}


def test_broken_render_blocks_and_infrastructure_is_infrastructure(repo: Path) -> None:
    broken = _file(f"{ROOT}/base/deployment.yaml", "a: [")
    assert _rules(_render(repo, broken)[0]) == ["CFG010"]

    def down(_root: Path, dirs: Any) -> dict[str, RunResult]:
        return {d: RunResult(False, -1, "dial tcp", 0, infra=True) for d in dirs}

    outcome, _ = _render(repo, _file(f"{ROOT}/base/deployment.yaml", "a: 1\n"), renderer=down)
    assert (_rules(outcome), outcome.environments) == (["INF001"], {"prod"})


def test_removed_overlay_is_a_change_of_production(repo: Path) -> None:
    outcome, _ = _render(repo, lambda root: (root / OVERLAYS["prod"]).unlink())
    assert outcome.environments == {"prod"}


def test_text_is_compared_not_yaml(repo: Path) -> None:
    """`on` vira booleano no cluster; o YAML 1.2 diria que nada mudou."""

    def raw(root: Path, dirs: Any) -> dict[str, RunResult]:
        text = {
            d: (root / d.split("/")[0] / ROOT / "base/deployment.yaml").read_text() for d in dirs
        }
        return {d: RunResult(True, 0, "", 0, report=t) for d, t in text.items()}

    base = _file(f"{ROOT}/base/deployment.yaml", 'kind: X\nvalor: "on"\n')
    base(repo)
    commit(repo, "chore: on")
    changed = _file(f"{ROOT}/base/deployment.yaml", "kind: X\nvalor: on\n")
    assert _render(repo, changed, renderer=raw)[0].environments == {"prod"}


def test_before_is_the_parent_of_the_merge_checkout(repo: Path) -> None:
    git(repo, "checkout", "-q", "-B", "pr", "main")
    write(repo, "a.txt")
    head = commit(repo, "x")
    old = GitRepo(repo).resolve("main")
    git(repo, "checkout", "-q", "main")
    write(repo, f"{ROOT}/base/deployment.yaml", DEPLOY + "outro: pr\n")
    tip = commit(repo, "chore: outro PR")
    git(repo, "checkout", "-q", "--detach")
    git(repo, "merge", "-q", "--no-ff", "-m", "m", "pr")
    facts = EventFacts("pull_request", head, old, 1)
    merged = GitRepo(repo).resolve("HEAD")
    assert compared_revisions(GitRepo(repo), facts) == (tip, merged)
    git(repo, "checkout", "-q", "pr")
    assert compared_revisions(GitRepo(repo), facts) == (old, head)


# ----------------------------------------------------------------- no hermes ci


class Hub(FakeHub):
    """API do GitHub com as revisões do PR e o hermes-org.yml."""

    current: ClassVar[dict[str, Any]] = {}

    def get(self, path: str) -> Any:
        if path.endswith("/pulls/5"):
            return {**self.current["pr"], "user": {"login": "ana"}}
        if "/issues/5/events" in path:
            label = {"name": "hermes:aprovado"}
            return [{"event": "labeled", "label": label, "actor": {"login": "ana"}}]
        if "/activity" in path:
            return [
                {"actor": {"login": u}, "after": self.current["pr"]["head"]["sha"]}
                for u in self.__dict__["pushers"]
            ]
        if "/pulls/5/reviews" in path:
            sha = self.current["pr"]["head"]["sha"]
            return [{"commit_id": sha, **r} for r in self.__dict__.get("reviews", [])]
        return None

    def call(self, method: str, path: str, body: Any = None) -> Any:
        commit = {"message": "x", "authors": {"nodes": []}, "committer": None}
        page = {"hasNextPage": False, "endCursor": None}
        commits = {"pageInfo": page, "nodes": [{"commit": commit}]}
        return {"data": {"repository": {"pullRequest": {"commits": commits}}}}

    def read_file(self, repo: str, path: str) -> tuple[str, str] | None:
        return (self.__dict__.get("org", ORG_YML), "s") if path == "hermes-org.yml" else None


@pytest.fixture
def hub(monkeypatch: pytest.MonkeyPatch) -> Iterator[Hub]:
    found = Hub()
    for module in ("event_context", "live_pr"):
        monkeypatch.setattr(f"hermes.entrypoints.{module}.client_from_env", lambda *_: found)
    monkeypatch.setattr("hermes.entrypoints.tokens.client_from_env", lambda *_: found)
    monkeypatch.setattr(production_context, "kustomize_renderer", FakeKustomize())
    plan = platform_commands.run_ci

    def without_containers(repo: Any, tree: Any, ctx: Any, today: Any) -> Any:
        found.__dict__["ctx"] = ctx
        return plan(repo, tree, replace(ctx, exec_options=None), today)

    monkeypatch.setattr(platform_commands, "run_ci", without_containers)
    yield found


def _ci(repo: Path, monkeypatch: pytest.MonkeyPatch, change: Change) -> list[str]:
    git(repo, "checkout", "-q", "-B", "pr", "main")
    change(repo)
    head = commit(repo, "x")
    event = repo.parent / "event.json"
    pr = {
        "number": 5,
        "title": "chore: x",
        "user": {"login": "ana"},
        "head": {"sha": head, "ref": "pr", "repo": {"full_name": "acme/loja"}},
        "base": {"sha": GitRepo(repo).resolve("main"), "ref": "main"},
    }
    event.write_text(json.dumps({"pull_request": pr, "repository": {"default_branch": "main"}}))
    Hub.current["pr"] = pr
    env = {
        "GITHUB_EVENT_NAME": "pull_request",
        "GITHUB_EVENT_PATH": str(event),
        "GITHUB_SHA": head,
        "GITHUB_REPOSITORY": "acme/loja",
        "GITHUB_TOKEN": "t",
    }
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    path = repo.parent / "hermes-report.json"
    main(["ci", "--execute", "--repo", str(repo), "--report", str(path)])
    report = HermesReport.model_validate_json(path.read_text())
    return sorted({f.rule_id for f in report.findings if f.severity == "block"})


@pytest.mark.usefixtures("hub")
def test_ci_asks_production_approval_for_a_base_change(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    replicas = _file(f"{ROOT}/base/deployment.yaml", DEPLOY.replace("1\n", "3\n"))
    assert _ci(repo, monkeypatch, replicas) == ["PRD001"]
    assert _ci(repo, monkeypatch, _file(f"{ROOT}/base/LEIAME.txt", "x")) == []


@pytest.mark.usefixtures("hub")
def test_ci_refuses_a_digest_never_accepted_that_comes_from_the_base(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pinned = _file(f"{ROOT}/base/deployment.yaml", f"kind: X\nimage: ghcr.io/acme/y@{D3}\n")
    assert _ci(repo, monkeypatch, pinned) == ["PRD001", "REL002"]


@pytest.mark.usefixtures("hub")
def test_ci_refuses_a_base_change_of_a_frozen_environment(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    paused = HERMES_YML.replace("ciclo:\n", "ciclo:\n  entrega: {pausar: [dev]}\n")
    write(repo, "hermes.yml", paused)
    commit(repo, "chore: congela dev")
    replicas = _file(f"{ROOT}/base/deployment.yaml", DEPLOY.replace("1\n", "3\n"))
    assert _ci(repo, monkeypatch, replicas) == ["ENV001", "PRD001"]


@pytest.mark.usefixtures("hub")
def test_overlay_name_outside_ascii_is_not_invisible(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    extra = _file(f"{ROOT}/overlays/prod/ajusté.yaml", "kind: X\n")
    assert _ci(repo, monkeypatch, extra) == ["PRD001"]


@pytest.mark.usefixtures("hub")
def test_second_kustomization_is_refused_in_any_environment(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def change(root: Path) -> None:
        (root / OVERLAYS["dev"]).rename(root / f"{ROOT}/overlays/dev/kustomization.yml")

    assert _ci(repo, monkeypatch, change) == ["CFG015"]


@pytest.mark.usefixtures("hub")
def test_ci_asks_the_org_for_a_looser_cycle(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    looser = HERMES_YML.replace("      producao: true\n", "")
    assert _ci(repo, monkeypatch, _file("hermes.yml", looser)) == ["GOV010"]
    frozen = HERMES_YML.replace("ciclo:\n", "ciclo:\n  entrega: {pausar: [dev]}\n")
    assert _ci(repo, monkeypatch, _file("hermes.yml", frozen)) == []


@pytest.mark.lento
def test_ci_only_counts_an_approver_who_did_not_push(
    repo: Path, hub: Hub, monkeypatch: pytest.MonkeyPatch
) -> None:
    replicas = _file(f"{ROOT}/base/deployment.yaml", DEPLOY.replace("1\n", "3\n"))
    review = {"user": {"login": "lia"}, "state": "APPROVED"}
    hub.__dict__.update(reviews=[review], pushers=["ana"])
    assert _ci(repo, monkeypatch, replicas) == []
    hub.__dict__["pushers"] = ["ana", "Lia"]
    assert _ci(repo, monkeypatch, replicas) == ["PRD001"]
    hub.__dict__.update(reviews=[{**review, "commit_id": "velho"}], pushers=["ana"])
    assert _ci(repo, monkeypatch, replicas) == ["PRD001"]


def test_only_the_org_dev_mode_approves_a_looser_cycle(
    repo: Path, hub: Hub, monkeypatch: pytest.MonkeyPatch
) -> None:
    looser = _file("hermes.yml", HERMES_YML.replace("      producao: true\n", ""))
    until = date.today() + timedelta(days=5)
    dev = f"modo_dev: {{expira: {until}, motivo: projeto novo em adoção}}"
    hub.__dict__["org"] = ORG_YML + f"governanca:\n  {dev}\n"
    assert _ci(repo, monkeypatch, looser) == []
    hub.__dict__["org"] = ORG_YML + "governanca: {modo_dev_no_repo: true}\n"
    write(repo, "hermes.yml", HERMES_YML + dev + "\n")
    commit(repo, "chore: modo dev do repo")
    again = _file("hermes.yml", HERMES_YML.replace("      producao: true\n", "") + dev + "\n")
    assert _ci(repo, monkeypatch, again) == ["GOV010"]


def test_findings_and_images_of_the_render_reach_the_report_and_the_signature(
    repo: Path, hub: Hub, monkeypatch: pytest.MonkeyPatch
) -> None:
    sidecar = f"kind: X\nimage: ghcr.io/acme/y@{D3}\noutro: {{image: 'docker.io/x:1'}}\n"
    found = _ci(repo, monkeypatch, _file(f"{ROOT}/base/deployment.yaml", sidecar))
    assert found == ["CFG011", "PRD001", "REL002"]
    ctx = hub.__dict__["ctx"]
    assert ctx.rendered_refs == (("api", f"ghcr.io/acme/y@{D3}"),)
    seen: list[ExecOptions] = []

    def execute(_root: Any, _waves: Any, _enforcement: Any, opts: ExecOptions) -> ExecOutcome:
        seen.append(opts)
        return ExecOutcome((), (), ())

    monkeypatch.setattr(ci_run, "execute_plan", execute)
    recorded = {"api": (D1,)}
    monkeypatch.setattr(ci_run, "recorded_digests", lambda *_: recorded)
    silver = SecurityFloor(nivel_minimo=SecurityLevel.SILVER, modo_minimo=GateMode.WARN)
    ci_run.run_ci(GitRepo(repo), Worktree(repo), replace(ctx, floor=silver), date.today())
    (opts,) = seen
    assert ("api", f"ghcr.io/acme/y@{D3}") in opts.verify
    assert (opts.signature, opts.recorded) == (Enforcement.BLOCK, recorded)


_JOB = "kind: Job\nmetadata: {name: api-banco, labels: {hermes/banco: pre}}\n"
_MARKER = "kind: PodTemplate\nmetadata: {name: api-banco-versao, labels: {hermes/banco: versao}}\n"


@pytest.mark.parametrize(("files", "expected"), [((_JOB,), ["DB007"]), ((_JOB, _MARKER), [])])
def test_migration_jobs_without_the_tracked_marker_warn_db007(
    repo: Path, files: tuple[str, ...], expected: list[str]
) -> None:
    """Sem o marcador, uma promoção que só troca o digest de migração não sincroniza (os Jobs
    são hooks, fora da comparação do Argo CD)."""
    names = [f"banco{i}.yaml" for i in range(len(files))]

    def change(root: Path) -> None:
        for name, text in zip(names, files, strict=True):
            write(root, f"{ROOT}/base/{name}", text)
        write(
            root,
            f"{ROOT}/base/kustomization.yaml",
            f"resources: [deployment.yaml, {', '.join(names)}]\n",
        )

    outcome, _ = _render(repo, change)
    assert _rules(outcome) == expected
    assert all(f.severity.value == "warn" for f in outcome.findings)
