"""Caso de uso ``hermes setup org``: aplica a configuração do Hermes numa org do GitHub.

Sem ``--apply`` só mostra o plano. Com ``--apply`` executa exatamente o mesmo plano.
Idempotente: rodar de novo só mostra "ok". Valores de secrets nunca passam por aqui.
"""

from collections.abc import Callable, Iterator
from dataclasses import dataclass
from functools import partial
from typing import Any

from hermes.adapters.github import GitHubClient
from hermes.adapters.yaml_loader import ContractError, parse_contract
from hermes.contracts.org_config import HermesOrgConfig
from hermes.contracts.repo_config import HermesRepoConfig
from hermes.domain.org_setup import (
    RULESET_NAME,
    GovernanceSpec,
    contains,
    desired_ruleset,
    desired_variables,
)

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


def _ruleset(gh: GitHubClient, repo: str, wanted: dict[str, Any]) -> Step:
    summaries = gh.get(f"/repos/{repo}/rulesets") or []
    found = next((r for r in summaries if r.get("name") == RULESET_NAME), None)
    if found is None:
        return Step(
            "criar",
            f"{repo} ruleset",
            "Hermes CI obrigatório, sem bypass",
            partial(gh.call, "POST", f"/repos/{repo}/rulesets", wanted),
        )
    path = f"/repos/{repo}/rulesets/{found['id']}"
    if contains(gh.get(path), wanted):
        return Step("ok", f"{repo} ruleset", RULESET_NAME)
    return Step(
        "atualizar",
        f"{repo} ruleset",
        "divergente do desejado",
        partial(gh.call, "PUT", path, wanted),
    )


def _environments(gh: GitHubClient, repo: str) -> Iterator[Step]:
    found = gh.read_file(repo, "hermes.yml")
    if found is None:
        yield Step("pular", f"{repo} environments", "sem hermes.yml (rode hermes init)")
        return
    try:
        config = parse_contract(found[0], f"{repo}:hermes.yml", HermesRepoConfig)
    except ContractError as exc:
        yield Step("pular", f"{repo} environments", f"hermes.yml inválido: {exc}")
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


def _repo_steps(gh: GitHubClient, repo: str, wanted: dict[str, Any]) -> Iterator[Step]:
    info = gh.get(f"/repos/{repo}")
    if info is None:
        yield Step("pular", repo, "repositório não existe")
        return
    if not gh.get(f"/repos/{repo}/branches"):
        yield Step("pular", repo, "repositório vazio; rode de novo depois do primeiro push")
        return
    yield _merge_settings(gh, repo, info)
    yield _ruleset(gh, repo, wanted)
    yield from _environments(gh, repo)


def plan_setup(gh: GitHubClient, org: str, config_text: str) -> list[Step]:
    """Plano completo, na ordem de aplicação (arquivo da org antes das proteções)."""
    config = parse_contract(config_text, ORG_FILE, HermesOrgConfig)
    gov = config.governanca
    wanted = desired_ruleset(
        GovernanceSpec(gov.aprovacoes_minimas, gov.code_owners, gov.fila_de_merge)
    )
    steps = [_org_file(gh, org, config_text), *_variables(gh, org, config), _secret(gh, org)]
    for name in gov.repositorios:
        steps.extend(_repo_steps(gh, f"{org}/{name}", wanted))
    return steps


def apply_steps(steps: list[Step]) -> int:
    """Executa os passos com ação. Retorna quantos foram aplicados."""
    applied = 0
    for step in steps:
        if step.apply is not None:
            step.apply()
            applied += 1
    return applied
