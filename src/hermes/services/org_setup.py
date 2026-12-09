"""Caso de uso ``hermes setup org``: aplica a configuração do Hermes numa org do GitHub.

Sem ``--apply`` só mostra o plano. Com ``--apply`` executa exatamente o mesmo plano.
Idempotente: rodar de novo só mostra "ok". Valores de secrets nunca passam por aqui.
"""

import re
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, replace
from datetime import date
from functools import partial
from typing import Any

from hermes.adapters.github import GitHubClient, GitHubError
from hermes.adapters.worktree import read_template
from hermes.adapters.yaml_loader import ContractError, parse_contract
from hermes.contracts.org_config import HermesOrgConfig
from hermes.contracts.repo_config import HermesRepoConfig
from hermes.domain.branch_protection import desired_lines_ruleset
from hermes.domain.callers import TEAMS_SECRETS, missing_teams_secrets
from hermes.domain.dev_mode import TOTAL_DAYS, ruleset_approvals, used_days
from hermes.domain.environments import LINE_PATTERNS
from hermes.domain.maintenance import lines_on
from hermes.domain.new_repo_request import LABELS
from hermes.domain.org_setup import (
    GovernanceSpec,
    contains,
    desired_org_ruleset,
    desired_ruleset,
    desired_tags_ruleset,
    desired_variables,
    effective_merge_queue,
)
from hermes.services.app_setup import (
    DELIVERY,
    GOVERNANCE,
    REFUSED,
    AppPlace,
    app_ready,
    app_steps,
    pat_steps,
)
from hermes.services.break_glass_setup import audit_caller, emergency_team
from hermes.services.dev_history import api_history
from hermes.services.org_proposal import needs_pr, proposal_step
from hermes.services.scaffold import CALLER_FILES
from hermes.services.setup_step import Step

__all__ = [
    "MERGE_SETTINGS",
    "ORG_FILE",
    "PRIVATE_PLAN_DETAIL",
    "SECURITY_FEATURES",
    "Step",
    "apply_steps",
    "enable_security",
    "plan_setup",
    "rulesets_blocked_by_plan",
]

ORG_FILE = "hermes-org.yml"


GOVERNANCE_WORKFLOW = ".github/workflows/hermes-governanca.yml"
NEW_REPO_WORKFLOW = ".github/workflows/hermes-novo-repo.yml"
NEW_REPO_SINCE = (0, 43, 0)
"""Primeira versão do engine com o ``novo-repo.yml`` reutilizável (ADR 0038)."""


def _caller(name: str, config: HermesOrgConfig) -> str:
    values = {"ENGINE_REPO": config.engine.repo, "ENGINE_REF": config.engine.ref}
    workflow = read_template(name)
    for key, value in values.items():
        workflow = workflow.replace(f"@@{key}@@", value)
    return workflow


def _has_new_repo(ref: str) -> bool:
    """O engine fixado no hermes-org.yml já tem o ``novo-repo.yml``? (caller antes dele quebra)"""
    found = re.fullmatch(r"hermes/v(\d+)\.(\d+)\.(\d+)", ref)
    return found is None or tuple(int(n) for n in found.groups()) >= NEW_REPO_SINCE


def _org_files(config: HermesOrgConfig, text: str) -> dict[str, tuple[str, str]]:
    """Arquivos do repo ``.github``: caminho -> (conteúdo, mensagem do commit)."""
    files = {
        ORG_FILE: (text, "chore: hermes-org.yml via hermes setup org"),
        GOVERNANCE_WORKFLOW: (
            _caller("governance-caller.yml.tmpl", config),
            "chore: governança diária via hermes setup org",
        ),
    }
    if _has_new_repo(config.engine.ref):
        files[NEW_REPO_WORKFLOW] = (
            _caller("novo-repo-caller.yml.tmpl", config),
            "chore: pedido de repositório por issue via hermes setup org",
        )
    return files


def _labels(gh: GitHubClient, org: str) -> Iterator[Step]:
    """Etiquetas do pedido de repositório por issue no ``.github`` (ADR 0038)."""
    repo = f"{org}/.github"
    if gh.get(f"/repos/{repo}") is None:
        return
    found = {str(label.get("name", "")) for label in gh.get_all(f"/repos/{repo}/labels") or []}
    for name, (color, description) in LABELS.items():
        target = f"{repo} etiqueta {name}"
        if name in found:
            yield Step("ok", target, "existe")
            continue
        body = {"name": name, "color": color, "description": description}
        yield Step(
            "criar", target, description, partial(gh.call, "POST", f"/repos/{repo}/labels", body)
        )


def _files_steps(gh: GitHubClient, org: str, files: dict[str, tuple[str, str]]) -> Iterator[Step]:
    """Grava os arquivos no ``.github``; com a branch padrão protegida, propõe um PR."""
    repo = f"{org}/.github"
    current = {path: gh.read_file(repo, path) for path in files}
    changed = {
        path: text
        for path, (text, _) in files.items()
        if (found := current[path]) is None or found[0] != text
    }
    by_pr = bool(changed) and needs_pr(gh, repo)
    for path, (text, message) in files.items():
        target = f"{repo}:{path}"
        if path not in changed:
            yield Step("ok", target, "igual ao desejado")
            continue
        status = "criar" if current[path] is None else "atualizar"
        write = partial(gh.write_file, repo, path, text, message)
        yield Step(status, target, "pelo PR abaixo" if by_pr else "", None if by_pr else write)
    if by_pr:
        yield proposal_step(gh, repo, changed)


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


def _ruleset(
    gh: GitHubClient, repo: str, wanted: dict[str, Any], note: str, label: str = "ruleset"
) -> Step:
    summaries = gh.get(f"/repos/{repo}/rulesets") or []
    found = next((r for r in summaries if r.get("name") == wanted["name"]), None)
    target = f"{repo} {label}"
    if found is None:
        bypass = "bypass do quebra-vidro" if wanted["bypass_actors"] else "sem bypass"
        return Step(
            "criar",
            target,
            f"{wanted['name']}, {bypass}{note}",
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


MERGE_SETTINGS = {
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
    if all(info.get(k) == v for k, v in MERGE_SETTINGS.items()):
        return Step("ok", f"{repo} merge", "só squash (título + corpo do PR) + auto-merge")
    wrong = sorted(k for k, v in MERGE_SETTINGS.items() if info.get(k) != v)
    return Step(
        "atualizar",
        f"{repo} merge",
        f"ajustar {', '.join(wrong)} (squash com título e corpo do PR, auto-merge, apagar branch)",
        partial(gh.call, "PATCH", f"/repos/{repo}", MERGE_SETTINGS),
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
    engine_repo: str = ""
    repo_dev_total: int = TOTAL_DAYS
    """Total acumulado de dias do modo dev de um repo (ADR 0030)."""
    break_glass: bool = False
    """Quebra-vidro ligado na org (ADR 0036): cada repo precisa do caller da auditoria."""
    repo_queue_allowed: bool = True
    """Repos escolhem a própria fila de merge no ``hermes.yml`` (ADR 0040)."""


def _exhausted(gh: GitHubClient, repo: str, gov: _Gov, declared: bool) -> bool:
    """O repo já gastou o total acumulado do modo dev? (só lê o histórico se ele o declara)"""
    if not (declared and gov.repo_dev_allowed):
        return False
    return used_days(api_history(gh, repo), gov.today) > gov.repo_dev_total


def _repo_spec(
    gh: GitHubClient, repo: str, gov: _Gov, config: HermesRepoConfig | str
) -> tuple[GovernanceSpec, str]:
    """Governança do repo: em modo dev (ADR 0022), sem aprovação obrigatória."""
    dev = None if isinstance(config, str) else config.modo_dev
    until = dev.expira if dev is not None and dev.autoaprovacao else None
    spent = _exhausted(gh, repo, gov, until is not None)
    approvals, active = ruleset_approvals(
        gov.spec.approvals, until, gov.repo_dev_allowed, gov.today, spent
    )
    note = f"; 0 aprovações (modo desenvolvimento até {active})" if active else ""
    own = None if isinstance(config, str) else config.fila_de_merge
    queue, queue_note = effective_merge_queue(gov.spec.merge_queue, own, gov.repo_queue_allowed)
    return replace(gov.spec, approvals=approvals, merge_queue=queue), note + queue_note


def _line_ruleset(
    gh: GitHubClient, repo: str, gov: _Gov, config: HermesRepoConfig | str
) -> Iterator[Step]:
    """Proteção de ``release/**``, só com as linhas ligadas (desligar não a remove)."""
    own = None if isinstance(config, str) else config.ciclo.linhas_de_manutencao
    if lines_on(gov.lines, own):
        spec, note = _repo_spec(gh, repo, gov, config)
        yield _ruleset(gh, repo, desired_lines_ruleset(spec), note, "ruleset das linhas")


SECURITY_FEATURES = ("secret_scanning", "secret_scanning_push_protection")
GHAS = "advanced_security"


def enable_security(gh: GitHubClient, repo: str, info: Mapping[str, Any]) -> None:
    """Liga secret scanning + push protection. Repositório privado ou interno de org com GitHub
    Advanced Security traz o campo ``advanced_security`` (público e planos sem GHAS, não): ele
    vai junto, desligado não deixa ligar a varredura. Se a org usa só o Secret Protection (que
    recusa o campo), tenta de novo sem ele."""
    wanted = {k: {"status": "enabled"} for k in SECURITY_FEATURES}
    current = info.get("security_and_analysis") or {}
    if GHAS in current and (current.get(GHAS) or {}).get("status") != "enabled":
        try:
            body = {"security_and_analysis": {GHAS: {"status": "enabled"}, **wanted}}
            gh.call("PATCH", f"/repos/{repo}", body)
        except GitHubError:
            pass
        else:
            return
    gh.call("PATCH", f"/repos/{repo}", {"security_and_analysis": wanted})


def _security(gh: GitHubClient, repo: str, info: dict[str, Any]) -> Step:
    """Varredura de segredos e bloqueio no push ligados (GOV-SEC-001 da política da org)."""
    current = info.get("security_and_analysis") or {}
    off = [k for k in SECURITY_FEATURES if (current.get(k) or {}).get("status") != "enabled"]
    if not off:
        return Step("ok", f"{repo} segredos", "secret scanning + push protection")
    return Step(
        "atualizar",
        f"{repo} segredos",
        f"ligar {', '.join(off)}",
        partial(enable_security, gh, repo, info),
    )


def _delivery_branches(
    info: dict[str, Any], gov: _Gov, config: HermesRepoConfig
) -> tuple[str, ...]:
    """Branches que alcançam a chave: a padrão e, só com as linhas ligadas, as linhas."""
    default = str(info.get("default_branch") or "main")
    on = lines_on(gov.lines, config.ciclo.linhas_de_manutencao)
    return (default, *LINE_PATTERNS) if on else (default,)


@dataclass
class _Plan:
    """Passos acumulados e os repositórios de produto sem App pronta."""

    steps: list[Step]
    not_ready: list[str]

    def app(self, gh: GitHubClient, repo: str, place: AppPlace, branches: tuple[str, ...]) -> None:
        self.steps.extend(app_steps(gh, repo, place, branches))
        if not app_ready(gh, repo, place, branches):
            self.not_ready.append(repo)


PRIVATE_PLAN_DETAIL = (
    "repositório privado num plano sem rulesets (GitHub Free): ruleset hermes-main, fila de "
    "merge, environments e secret scanning não se aplicam; torne o repositório público ou "
    "use GitHub Team/Enterprise"
)


def rulesets_blocked_by_plan(gh: GitHubClient, repo: str, info: Mapping[str, Any]) -> bool:
    """Repositório privado cujo plano da org não tem rulesets (o GitHub responde 403)."""
    if not info.get("private"):
        return False
    try:
        gh.get(f"/repos/{repo}/rulesets")
    except GitHubError as exc:
        return exc.status == 403 and "public" in str(exc)
    return False


def _repo_steps(gh: GitHubClient, repo: str, gov: _Gov, plan: _Plan) -> None:
    info = gh.get(f"/repos/{repo}")
    if info is None:
        plan.steps.append(Step("pular", repo, "repositório não existe"))
        return
    if not gh.get(f"/repos/{repo}/branches"):
        detail = "repositório vazio; rode de novo depois do primeiro push"
        plan.steps.append(Step("pular", repo, detail))
        return
    if rulesets_blocked_by_plan(gh, repo, info):
        # Um repo nessas condições não derruba a governança dos outros (exit 4 antes).
        plan.steps += [_merge_settings(gh, repo, info), Step("pendente", repo, PRIVATE_PLAN_DETAIL)]
        return
    config = _repo_config(gh, repo)
    spec, note = _repo_spec(gh, repo, gov, config)
    plan.steps += [
        _merge_settings(gh, repo, info),
        _security(gh, repo, info),
        _ruleset(gh, repo, desired_ruleset(spec), note),
        *_line_ruleset(gh, repo, gov, config),
        *_environments(gh, repo, config),
    ]
    if isinstance(config, str):
        return
    plan.steps += _teams(gh, repo)
    if gov.break_glass:
        plan.steps += audit_caller(gh, repo)
    if repo != gov.engine_repo:
        # A chave de entrega nunca vai para o engine (nem para o .github).
        plan.app(gh, repo, DELIVERY, _delivery_branches(info, gov, config))


def _engine_tags(gh: GitHubClient, org: str, repo: str) -> Step:
    """Tags do engine imutáveis: é o código que todos os repositórios executam."""
    target = f"{repo} ruleset das tags"
    if repo.split("/", 1)[0].lower() != org.lower():
        return Step("pular", target, "o engine é de outra org: proteja as tags lá")
    if gh.get(f"/repos/{repo}") is None:
        return Step("pular", target, "repositório não existe ou sem acesso")
    return _ruleset(gh, repo, desired_tags_ruleset(), "", "ruleset das tags")


def _org_repo(gh: GitHubClient, org: str, spec: GovernanceSpec, plan: _Plan) -> None:
    """Repo ``.github``: proteção da branch e a App Hermes Governança."""
    repo = f"{org}/.github"
    info = gh.get(f"/repos/{repo}")
    if info is None:
        plan.steps.append(Step("pular", f"{repo} ruleset", "repositório não existe"))
        plan.not_ready.append(repo)
        return
    plan.steps.append(_ruleset(gh, repo, desired_org_ruleset(spec), ""))
    plan.app(gh, repo, GOVERNANCE, (str(info.get("default_branch") or "main"),))


def _pat_published(gh: GitHubClient, org: str) -> bool:
    """``permitir_pat`` do hermes-org.yml publicado (ausente ou inválido = padrão, permitido)."""
    found = gh.read_file(f"{org}/.github", ORG_FILE)
    try:
        config = parse_contract(found[0] if found else "", ORG_FILE, HermesOrgConfig)
    except ContractError:
        return True
    return config.governanca.permitir_pat


def plan_setup(
    gh: GitHubClient, org: str, config_text: str, today: date | None = None
) -> list[Step]:
    """Plano completo, na ordem de aplicação (arquivo da org antes das proteções)."""
    config = parse_contract(config_text, ORG_FILE, HermesOrgConfig)
    gov = config.governanca
    team, team_steps = emergency_team(gh, org, gov.quebra_vidro)
    rules = _Gov(
        GovernanceSpec(gov.aprovacoes_minimas, gov.code_owners, gov.fila_de_merge, team),
        gov.modo_dev_no_repo,
        today or date.today(),
        gov.linhas_de_manutencao,
        config.engine.repo,
        gov.modo_dev_total_dias,
        gov.quebra_vidro is not None,
        gov.fila_de_merge_no_repo,
    )
    plan = _Plan([], [])
    for name in gov.repositorios:
        _repo_steps(gh, f"{org}/{name}", rules, plan)
    plan.steps.append(_engine_tags(gh, org, config.engine.repo))
    _org_repo(gh, org, rules.spec, plan)
    repos = [f"{org}/{name}" for name in (*gov.repositorios, ".github")]
    pat = list(pat_steps(gh, org, repos, gov.permitir_pat, plan.not_ready))
    if not gov.permitir_pat and _pat_published(gh, org):
        # Desligar o PAT agora deixaria estes sem token: o --apply recusa (salvo flag).
        pat = [replace(s, status=REFUSED) if s.target.endswith(" token") else s for s in pat]
    return [
        *_files_steps(gh, org, _org_files(config, config_text)),
        *_labels(gh, org),
        *_variables(gh, org, config),
        *team_steps,
        *pat,
        *plan.steps,
    ]


def apply_steps(steps: list[Step]) -> int:
    """Executa os passos com ação. Retorna quantos foram aplicados."""
    applied = 0
    for step in steps:
        if step.apply is not None:
            step.apply()
            applied += 1
    return applied
