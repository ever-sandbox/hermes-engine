"""Caso de uso ``hermes setup org``: aplica a configuração do Hermes numa org do GitHub.

Sem ``--apply`` só mostra o plano. Com ``--apply`` executa exatamente o mesmo plano.
Idempotente: rodar de novo só mostra "ok". Valores de secrets nunca passam por aqui.
"""

from collections.abc import Callable, Iterator
from dataclasses import dataclass, replace
from datetime import date
from functools import partial
from typing import Any

from hermes.adapters.github import GitHubClient
from hermes.adapters.worktree import read_template
from hermes.adapters.yaml_loader import ContractError, parse_contract
from hermes.contracts.org_config import HermesOrgConfig
from hermes.contracts.repo_config import HermesRepoConfig
from hermes.domain.branch_protection import desired_lines_ruleset
from hermes.domain.callers import TEAMS_SECRETS, missing_teams_secrets
from hermes.domain.dev_mode import ruleset_approvals
from hermes.domain.maintenance import lines_on
from hermes.domain.org_setup import (
    GovernanceSpec,
    contains,
    desired_ruleset,
    desired_variables,
)
from hermes.services.scaffold import CALLER_FILES

__all__ = ["ORG_FILE", "Step", "apply_steps", "plan_setup"]

ORG_FILE = "hermes-org.yml"
PAT_SECRET = "HERMES_PAT"  # noqa: S105 - nome do secret, não o valor


@dataclass(frozen=True)
class Step:
    """Uma linha do plano. ``apply`` é ``None`` quando não há nada a fazer."""

    status: str  # ok | criar | atualizar | pular | pendente
    target: str
    detail: str
    apply: Callable[[], object] | None = None


def _org_file(gh: GitHubClient, org: str, text: str) -> Step:
    repo = f"{org}/.github"
    current = gh.read_file(repo, ORG_FILE)
    if current is not None and current[0] == text:
        return Step("ok", f"{repo}:{ORG_FILE}", "igual ao local")

    message = "chore: hermes-org.yml via hermes setup org"
    write = partial(gh.write_file, repo, ORG_FILE, text, message)
    return Step("criar" if current is None else "atualizar", f"{repo}:{ORG_FILE}", "", write)


GOVERNANCE_WORKFLOW = ".github/workflows/hermes-governanca.yml"


def _governance_workflow(gh: GitHubClient, org: str, config: HermesOrgConfig) -> Step:
    """Workflow agendado no repo ``.github`` que reaplica a governança todo dia."""
    repo = f"{org}/.github"
    values = {"ENGINE_REPO": config.engine.repo, "ENGINE_REF": config.engine.ref}
    text = read_template("governance-caller.yml.tmpl")
    for key, value in values.items():
        text = text.replace(f"@@{key}@@", value)
    current = gh.read_file(repo, GOVERNANCE_WORKFLOW)
    target = f"{repo}:{GOVERNANCE_WORKFLOW}"
    if current is not None and current[0] == text:
        return Step("ok", target, "reaplica a governança todo dia")
    message = "chore: governança diária via hermes setup org"
    write = partial(gh.write_file, repo, GOVERNANCE_WORKFLOW, text, message)
    return Step("criar" if current is None else "atualizar", target, "todo dia", write)


def _variables(gh: GitHubClient, org: str, config: HermesOrgConfig) -> Iterator[Step]:
    wanted = desired_variables(
        config.engine.repo, config.engine.ref, config.registry, config.runner
    )
    for name, value in wanted.items():
        current = gh.get(f"/orgs/{org}/actions/variables/{name}")
        if current is not None and current.get("value") == value:
            yield Step("ok", f"variable {name}", value)
            continue
        body = {"name": name, "value": value, "visibility": "all"}
        if current is None:
            yield Step(
                "criar",
                f"variable {name}",
                value,
                partial(gh.call, "POST", f"/orgs/{org}/actions/variables", body),
            )
        else:
            yield Step(
                "atualizar",
                f"variable {name}",
                value,
                partial(gh.call, "PATCH", f"/orgs/{org}/actions/variables/{name}", body),
            )


def _secret(gh: GitHubClient, org: str) -> Step:
    if gh.get(f"/orgs/{org}/actions/secrets/{PAT_SECRET}") is not None:
        return Step("ok", f"secret {PAT_SECRET}", "existe (valor nunca é lido)")
    hint = f"rode: gh secret set {PAT_SECRET} --org {org} --visibility all < ~/.pat"
    return Step("pendente", f"secret {PAT_SECRET}", hint)


def _ruleset(
    gh: GitHubClient, repo: str, wanted: dict[str, Any], note: str, label: str = "ruleset"
) -> Step:
    summaries = gh.get(f"/repos/{repo}/rulesets") or []
    found = next((r for r in summaries if r.get("name") == wanted["name"]), None)
    target = f"{repo} {label}"
    if found is None:
        return Step(
            "criar",
            target,
            f"Hermes CI obrigatório, sem bypass{note}",
            partial(gh.call, "POST", f"/repos/{repo}/rulesets", wanted),
        )
    path = f"/repos/{repo}/rulesets/{found['id']}"
    if contains(gh.get(path), wanted):
        return Step("ok", target, f"{wanted['name']}{note}")
    return Step(
        "atualizar",
        target,
        f"divergente do desejado{note}",
        partial(gh.call, "PUT", path, wanted),
    )


def _repo_config(gh: GitHubClient, repo: str) -> HermesRepoConfig | str:
    """hermes.yml do branch padrão, ou o motivo de não ter um válido."""
    found = gh.read_file(repo, "hermes.yml")
    if found is None:
        return "sem hermes.yml (rode hermes init)"
    try:
        return parse_contract(found[0], f"{repo}:hermes.yml", HermesRepoConfig)
    except ContractError as exc:
        return f"hermes.yml inválido: {exc}"


def _environments(gh: GitHubClient, repo: str, config: HermesRepoConfig | str) -> Iterator[Step]:
    if isinstance(config, str):
        yield Step("pular", f"{repo} environments", config)
        return
    for env in config.ciclo.ambientes:
        path = f"/repos/{repo}/environments/{env.nome}"
        if gh.get(path) is not None:
            yield Step("ok", f"{repo} env {env.nome}", "")
        else:
            yield Step("criar", f"{repo} env {env.nome}", "", partial(gh.call, "PUT", path, {}))


_MERGE_SETTINGS = {
    "allow_auto_merge": True,
    "allow_squash_merge": True,
    "allow_merge_commit": False,
    "allow_rebase_merge": False,
    "delete_branch_on_merge": True,
    # O squash usa o título (validado pelo CMT001) e o corpo do PR, onde ficam os rodapés
    # ``Versão:``/``BREAKING CHANGE:``; mensagens de commits intermediários ficam de fora.
    "squash_merge_commit_title": "PR_TITLE",
    "squash_merge_commit_message": "PR_BODY",
}


def _merge_settings(gh: GitHubClient, repo: str, info: dict[str, Any]) -> Step:
    if all(info.get(k) == v for k, v in _MERGE_SETTINGS.items()):
        return Step("ok", f"{repo} merge", "só squash (título + corpo do PR) + auto-merge")
    wrong = sorted(k for k, v in _MERGE_SETTINGS.items() if info.get(k) != v)
    return Step(
        "atualizar",
        f"{repo} merge",
        f"ajustar {', '.join(wrong)} (squash com título e corpo do PR, auto-merge, apagar branch)",
        partial(gh.call, "PATCH", f"/repos/{repo}", _MERGE_SETTINGS),
    )


def _teams_secrets(gh: GitHubClient, org: str, repo: str) -> list[str]:
    """Secrets do Teams criados na org ou no repo (só o nome; o valor nunca é lido)."""
    places = (f"/orgs/{org}", f"/repos/{repo}")
    return [
        name
        for name in TEAMS_SECRETS
        if any(gh.get(f"{place}/actions/secrets/{name}") is not None for place in places)
    ]


def _teams(gh: GitHubClient, repo: str) -> Iterator[Step]:
    """Secret do Teams criado, mas algum caller do repo não o repassa."""
    wanted = _teams_secrets(gh, repo.split("/", maxsplit=1)[0], repo)
    if not wanted:
        return
    for path in CALLER_FILES:
        found = gh.read_file(repo, path)
        missing = missing_teams_secrets(found[0], wanted) if found else []
        if missing:
            lines = ", ".join(
                f"{TEAMS_SECRETS[name]}: ${{{{ secrets.{name} }}}}" for name in missing
            )
            yield Step("pendente", f"{repo} teams", f"{path} não repassa; adicione {lines}")


@dataclass(frozen=True)
class _Gov:
    """Governança da org para os rulesets; ``today`` decide se o modo dev do repo vale."""

    spec: GovernanceSpec
    repo_dev_allowed: bool
    today: date
    lines: bool = False
    """Padrão da org para as linhas de manutenção (ADR 0026)."""


def _repo_spec(gov: _Gov, config: HermesRepoConfig | str) -> tuple[GovernanceSpec, str]:
    """Governança do repo: em modo dev (ADR 0022), sem aprovação obrigatória."""
    dev = None if isinstance(config, str) else config.modo_dev
    until = dev.expira if dev is not None and dev.autoaprovacao else None
    approvals, active = ruleset_approvals(
        gov.spec.approvals, until, gov.repo_dev_allowed, gov.today
    )
    note = f"; 0 aprovações (modo desenvolvimento até {active})" if active else ""
    return replace(gov.spec, approvals=approvals), note


def _line_ruleset(
    gh: GitHubClient, repo: str, gov: _Gov, config: HermesRepoConfig | str
) -> Iterator[Step]:
    """Proteção de ``release/**``, só com as linhas ligadas (desligar não a remove)."""
    own = None if isinstance(config, str) else config.ciclo.linhas_de_manutencao
    if lines_on(gov.lines, own):
        spec, note = _repo_spec(gov, config)
        yield _ruleset(gh, repo, desired_lines_ruleset(spec), note, "ruleset das linhas")


_SECURITY = ("secret_scanning", "secret_scanning_push_protection")


def _security(gh: GitHubClient, repo: str, info: dict[str, Any]) -> Step:
    """Varredura de segredos e bloqueio no push ligados (GOV-SEC-001 da política da org)."""
    current = info.get("security_and_analysis") or {}
    off = [k for k in _SECURITY if (current.get(k) or {}).get("status") != "enabled"]
    if not off:
        return Step("ok", f"{repo} segredos", "secret scanning + push protection")
    body = {"security_and_analysis": {k: {"status": "enabled"} for k in _SECURITY}}
    return Step(
        "atualizar",
        f"{repo} segredos",
        f"ligar {', '.join(off)}",
        partial(gh.call, "PATCH", f"/repos/{repo}", body),
    )


def _repo_steps(gh: GitHubClient, repo: str, gov: _Gov) -> Iterator[Step]:
    info = gh.get(f"/repos/{repo}")
    if info is None:
        yield Step("pular", repo, "repositório não existe")
        return
    if not gh.get(f"/repos/{repo}/branches"):
        yield Step("pular", repo, "repositório vazio; rode de novo depois do primeiro push")
        return
    config = _repo_config(gh, repo)
    yield _merge_settings(gh, repo, info)
    yield _security(gh, repo, info)
    spec, note = _repo_spec(gov, config)
    yield _ruleset(gh, repo, desired_ruleset(spec), note)
    yield from _line_ruleset(gh, repo, gov, config)
    yield from _environments(gh, repo, config)
    if not isinstance(config, str):
        yield from _teams(gh, repo)


def plan_setup(
    gh: GitHubClient, org: str, config_text: str, today: date | None = None
) -> list[Step]:
    """Plano completo, na ordem de aplicação (arquivo da org antes das proteções)."""
    config = parse_contract(config_text, ORG_FILE, HermesOrgConfig)
    gov = config.governanca
    rules = _Gov(
        GovernanceSpec(gov.aprovacoes_minimas, gov.code_owners, gov.fila_de_merge),
        gov.modo_dev_no_repo,
        today or date.today(),
        gov.linhas_de_manutencao,
    )
    steps = [
        _org_file(gh, org, config_text),
        _governance_workflow(gh, org, config),
        *_variables(gh, org, config),
        _secret(gh, org),
    ]
    for name in gov.repositorios:
        steps.extend(_repo_steps(gh, f"{org}/{name}", rules))
    return steps


def apply_steps(steps: list[Step]) -> int:
    """Executa os passos com ação. Retorna quantos foram aplicados."""
    applied = 0
    for step in steps:
        if step.apply is not None:
            step.apply()
            applied += 1
    return applied
