"""DPL001 (ADR 0031): regras da confirmação, leitura dos Deployments, espera e configuração."""

import subprocess
from pathlib import Path
from typing import Any

import pytest
from ruamel.yaml import YAML

from hermes.adapters.git import GitRepo
from hermes.adapters.github import GitHubClient, GitHubError
from hermes.adapters.github_deployments import Deployments
from hermes.adapters.yaml_loader import ContractError, parse_contract
from hermes.contracts.org_config import DeployConfirmation
from hermes.contracts.repo_config import HermesRepoConfig
from hermes.domain.callers import deployments_permission
from hermes.domain.deployments import (
    DeployCheck,
    Deployment,
    DeployPrefs,
    Verdict,
    judge,
    judge_targets,
    latest_state,
    resolve_check,
)
from hermes.domain.loosening import CycleView, EnvView, loosened
from hermes.services.deploy_confirmation import (
    DeployAsk,
    DeployWatch,
    MainLine,
    deployed_targets,
    wait_deployment,
    with_org_deploy,
)
from hermes.services.doctor import _caller_permissions
from hermes.services.loosening import cycle_view
from hermes.services.promote import env_specs

ROOT = Path(__file__).resolve().parents[2]
SHA, OLD, NEW = "c" * 40, "a" * 40, "d" * 40
REPO_YML = """version: 2
produto: loja
ciclo:
  {cycle}
  ambientes:
    - {{nome: dev, automatico: true{dev}}}
    - {{nome: prod, promove_de: dev, producao: true}}
seguranca: {{nivel: wood}}
engine: {{ref: hermes/v0.34.0}}
"""


def _config(cycle: str = "", dev: str = "") -> HermesRepoConfig:
    text = REPO_YML.format(cycle=cycle or "canais: [pull_request, merge_main]", dev=dev)
    return parse_contract(text, "hermes.yml", HermesRepoConfig)


def _dep(number: int, sha: str, state: str | None, env: str = "dev") -> Deployment:
    return Deployment(number, sha, env, state)


def _covers(sha: str) -> bool:
    return sha in {SHA, NEW}


# ------------------------------------------------------------------ domínio


def test_most_specific_level_wins_field_by_field() -> None:
    assert resolve_check() == DeployCheck(False, 15)
    org, repo = DeployPrefs(True, 20), DeployPrefs(None, 5)
    assert resolve_check(org, repo, None) == DeployCheck(True, 5)
    assert resolve_check(org, repo, DeployPrefs(False)) == DeployCheck(False, 5)


def test_inactive_is_the_superseded_success() -> None:
    assert latest_state(["inactive", "success", "in_progress"]) == "success"
    assert latest_state(["inactive"]) is None
    assert latest_state([]) is None


@pytest.mark.parametrize(
    ("found", "verdict"),
    [
        ([], Verdict.PENDING),
        ([_dep(1, OLD, "success")], Verdict.PENDING),
        ([_dep(1, SHA, None)], Verdict.PENDING),
        ([_dep(1, SHA, "in_progress")], Verdict.PENDING),
        ([_dep(1, SHA, "success")], Verdict.CONFIRMED),
        ([_dep(1, NEW, "success")], Verdict.CONFIRMED),
        ([_dep(1, SHA, "failure")], Verdict.FAILED),
        ([_dep(1, SHA, "error")], Verdict.FAILED),
        # o mais novo decide a falha; um sucesso do mesmo estado confirma
        ([_dep(1, SHA, "failure"), _dep(2, NEW, "in_progress")], Verdict.PENDING),
        ([_dep(1, SHA, "success"), _dep(2, NEW, "failure")], Verdict.CONFIRMED),
    ],
)
def test_judge(found: list[Deployment], verdict: Verdict) -> None:
    assert judge(found, _covers)[0] is verdict


def test_each_target_is_confirmed_by_the_environment_or_by_its_own() -> None:
    whole = [_dep(1, SHA, "success")]
    assert judge_targets(whole, "dev", ("api", "web"), _covers)[0] is Verdict.CONFIRMED
    one = [_dep(1, SHA, "success", "dev/api")]
    assert judge_targets(one, "dev", ("api", "web"), _covers)[0] is Verdict.PENDING
    broken = [*one, _dep(2, SHA, "failure", "dev/web")]
    assert judge_targets(broken, "dev", ("api", "web"), _covers)[0] is Verdict.FAILED
    other = [_dep(1, SHA, "success", "prod")]
    assert judge_targets(other, "dev", ("api",), _covers)[0] is Verdict.PENDING


def test_only_manifests_are_deployed() -> None:
    base = "infra/kubernetes/kustomize/{}/overlays/{}/{}"
    changed = [
        base.format("api", "dev", "kustomization.yaml"),
        base.format("web", "dev", "hermes-origem.yaml"),
        base.format("pix", "prod", "kustomization.yaml"),
    ]
    assert deployed_targets(changed, "dev") == ("api",)


# ------------------------------------------------------------------ espera


class _Clock:
    def __init__(self) -> None:
        self.at, self.naps = 1000.0, []

    def now(self) -> float:
        return self.at

    def sleep(self, seconds: float) -> None:
        self.naps.append(seconds)
        self.at += seconds


def _watch(clock: _Clock, answers: list[Any], merged: float = 1000.0) -> DeployWatch:
    def read(_names: object, _wanted: object) -> list[Deployment]:
        found = answers.pop(0) if len(answers) > 1 else answers[0]
        if isinstance(found, Exception):
            raise found
        return list(found)

    return DeployWatch(
        read, lambda c, s: s in (c, NEW), lambda _c: merged, clock.sleep, clock.now, 15
    )


def test_polls_every_interval_until_the_deadline() -> None:
    clock = _Clock()
    found = wait_deployment(_watch(clock, [[]]), DeployAsk("dev", SHA, ("api",), 1))
    assert not found.ok
    assert "DPL001 dev (api)" in found.line and "1 min" in found.line
    assert clock.naps == [15, 15, 15, 15]


def test_success_after_a_while_goes_on() -> None:
    clock = _Clock()
    answers: list[Any] = [[], [_dep(1, SHA, "in_progress")], [_dep(1, SHA, "success")]]
    found = wait_deployment(_watch(clock, answers), DeployAsk("dev", SHA, (), 15))
    assert found.ok and "confirmada em dev" in found.line
    assert clock.naps == [15, 15]


def test_deadline_counts_from_the_merge() -> None:
    clock = _Clock()
    watch = _watch(clock, [[]], merged=clock.at - 3600)
    assert not wait_deployment(watch, DeployAsk("dev", SHA, (), 15)).ok
    assert clock.naps == []


def test_wait_never_exceeds_the_deadline_even_with_a_commit_from_the_future() -> None:
    clock = _Clock()
    watch = _watch(clock, [[]], merged=clock.at + 3600)  # relógio de quem fez o commit adiantado
    assert not wait_deployment(watch, DeployAsk("dev", SHA, (), 1)).ok
    assert sum(clock.naps) == 60


def test_missing_permission_fails_at_once_with_the_fix() -> None:
    clock = _Clock()
    denied = GitHubError("HTTP 403", 403)
    found = wait_deployment(_watch(clock, [denied]), DeployAsk("dev", SHA, (), 15))
    assert not found.ok and "deployments: read" in found.line
    assert clock.naps == []


def test_api_down_is_retried_until_the_deadline() -> None:
    clock = _Clock()
    answers: list[Any] = [GitHubError("HTTP 502", 502), [_dep(1, SHA, "success")]]
    assert wait_deployment(_watch(clock, answers), DeployAsk("dev", SHA, (), 15)).ok
    clock = _Clock()
    found = wait_deployment(
        _watch(clock, [GitHubError("HTTP 502", 502)]), DeployAsk("dev", SHA, (), 1)
    )
    assert not found.ok and "HTTP 502" in found.line


# ------------------------------------------------------------------ git


def _git(root: Path, *args: str) -> str:
    done = subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True)
    return done.stdout.decode().strip()


def _commit(root: Path, name: str) -> str:
    (root / name).write_text(name)
    _git(root, "add", "-A")
    _git(root, "-c", "user.name=a", "-c", "user.email=a@b", "commit", "-qm", name)
    return _git(root, "rev-parse", "HEAD")


def test_main_line_counts_the_commit_and_what_came_after_it_on_main(tmp_path: Path) -> None:
    remote, work = tmp_path / "remote", tmp_path / "work"
    remote.mkdir()
    _git(remote, "init", "-q", "-b", "main")
    old = _commit(remote, "a")
    promoted = _commit(remote, "b")
    _git(tmp_path, "clone", "-q", str(remote), str(work))
    later = _commit(remote, "c")
    _git(remote, "checkout", "-qb", "outra", promoted)
    side = _commit(remote, "d")  # descende do promovido, mas é de um PR, não da main
    _git(remote, "checkout", "-q", "main")
    _git(work, "fetch", "-q", "origin", "outra")
    repo = GitRepo(work)
    line = MainLine(repo, promoted, lambda: repo.fetch_branch("main"))
    assert line.covers(promoted, promoted)
    assert not line.covers(promoted, old)
    assert line.covers(promoted, later), "commit novo da main: busca e conta"
    assert line.tip == later
    assert not line.covers(promoted, side), "fora da main não conta"
    assert not line.covers(promoted, "f" * 40)
    assert line.asked == {later, "f" * 40}


# ------------------------------------------------------------------ GitHub


class _Gh(GitHubClient):
    def __init__(self, routes: dict[str, Any]) -> None:
        super().__init__("t")
        self.__dict__["routes"] = routes
        self.__dict__["asked"] = []

    def get(self, path: str) -> Any:
        self.asked.append(path)
        return self.routes.get(path)


def test_reads_states_only_of_the_deployments_that_matter() -> None:
    base = "/repos/acme/loja/deployments"
    gh = _Gh(
        {
            f"{base}?environment=dev%2Fapi&per_page=30": [
                {"id": 7, "sha": SHA, "environment": "dev/api"},
                {"id": 6, "sha": OLD, "environment": "dev/api"},
            ],
            f"{base}/7/statuses?per_page=30": [
                {"state": "inactive"},
                {"state": "failure", "description": "sync falhou", "log_url": "https://cd/7"},
            ],
        }
    )
    found = Deployments(gh, "acme/loja").recent(["dev", "dev/api"], lambda s: s == SHA)
    assert found == [Deployment(7, SHA, "dev/api", "failure", "sync falhou", "https://cd/7")]
    assert not any("/6/" in path for path in gh.asked)


# ------------------------------------------------------------------ configuração


def test_configuration_org_then_cycle_then_environment() -> None:
    config = _config("implantacao: {prazo_minutos: 5}", ", implantacao: {confirmar: false}")
    org = DeployConfirmation(confirmar=True, prazo_minutos=20)
    dev, prod = env_specs(with_org_deploy(config, org))
    assert (dev.deploy, prod.deploy) == (DeployCheck(False, 5), DeployCheck(True, 5))
    assert {e.deploy for e in env_specs(_config())} == {DeployCheck(False, 15)}


@pytest.mark.parametrize("minutes", [0, 31])
def test_deadline_has_a_ceiling(minutes: int) -> None:
    with pytest.raises(ContractError):
        _config(f"implantacao: {{prazo_minutos: {minutes}}}")


def test_turning_the_confirmation_off_loosens_the_cycle() -> None:
    on = cycle_view(_config("implantacao: {confirmar: true}"), (), False)
    off = cycle_view(_config(), (), False)
    assert "desliga a confirmação da implantação de prod" in loosened(on, off, ())
    org = DeployPrefs(confirm=True)
    assert loosened(cycle_view(_config(), (), False, org), on, ()) == []
    assert (
        loosened(CycleView({"dev": EnvView()}), CycleView({"dev": EnvView(deploy=True)}), ()) == []
    )


def test_caller_must_grant_deployments_read() -> None:
    text = (ROOT / "src/hermes/templates/caller.yml.tmpl").read_text()
    assert deployments_permission(text)
    assert _caller_permissions(text) is None
    old = text.replace("  deployments: read", "")
    assert _caller_permissions(old) is not None
    assert "deployments: read" in str(_caller_permissions(old))


def test_only_the_delivery_job_reads_deployments_and_the_caller_grants_every_job() -> None:
    yaml = YAML(typ="safe")
    jobs = yaml.load((ROOT / ".github/workflows/ci.yml").read_text())["jobs"]
    readers = {n for n, j in jobs.items() if "deployments" in j.get("permissions", {})}
    assert readers == {"entrega"}
    assert jobs["entrega"]["permissions"]["deployments"] == "read"
    template = (ROOT / "src/hermes/templates/caller.yml.tmpl").read_text()
    text = template.replace("@@ENGINE_REPO@@", "acme/engine").replace("@@ENGINE_REF@@", "v1")
    caller = yaml.load(text)["permissions"]
    rank = {"none": 0, "read": 1, "write": 2}
    for name, job in jobs.items():
        for scope, level in job.get("permissions", {}).items():
            assert rank[caller.get(scope, "none")] >= rank[level], (name, scope)


def test_cause_hint_names_the_code_prs_not_the_promotion() -> None:
    from hermes.domain.deployments import cause_hint  # noqa: PLC0415

    assert "o PR de código que a promoção levou, #249 (botão Revert" in cause_hint([249])
    many = cause_hint([249, 250])
    assert "entre os que a promoção levou (#249, #250)" in many
    assert "Reverter o commit da promoção não resolve" in cause_hint([])


@pytest.mark.parametrize("name", ["base-deployment.yaml.tmpl", "novo/base-deployment.yaml.tmpl"])
def test_generated_rollout_fails_well_inside_the_default_deadline(name: str) -> None:
    """Com o PostSync do Liquibase, a falha do rollout só aparece no progressDeadlineSeconds: ela
    precisa chegar bem antes do prazo padrão da confirmação (DPL001 com o 'failure' do CD)."""
    import hermes  # noqa: PLC0415
    from hermes.domain.deployments import DEFAULT_MINUTES  # noqa: PLC0415

    text = (Path(hermes.__file__).parent / "templates" / name).read_text()
    doc = YAML(typ="safe").load(text.replace("@@", "x"))
    assert doc["spec"]["progressDeadlineSeconds"] * 2 <= DEFAULT_MINUTES * 60
