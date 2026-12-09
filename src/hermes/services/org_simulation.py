"""``hermes org simular``: o ``hermes-org.yml`` proposto sobre cada repositório que usa o Hermes.

Só lê o GitHub. Para cada repositório: o ``hermes.yml`` e os waivers continuam válidos com a org
nova (o mesmo que o ``hermes validate`` confere)? O engine fixado no repositório conhece todos os
campos do arquivo novo (contrato estrito)? O que muda na política efetiva, o que afrouxa (GOV010)
e o que aperta? Quando ``trunk.modo`` vira ``block``, os PRs dos últimos 30 dias estimam quem
ficaria vermelho.
"""

import json
from collections import Counter
from collections.abc import Callable, Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import date
from functools import partial
from typing import Any

from hermes.adapters.github import GitHubClient, GitHubError
from hermes.adapters.github_engine_users import file_at
from hermes.adapters.github_history import commit_numstat, main_commits, pr_started
from hermes.adapters.yaml_loader import ContractError, load_yaml, parse_contract
from hermes.contracts.org_config import HermesOrgConfig
from hermes.contracts.repo_config import HermesRepoConfig
from hermes.contracts.waivers import WaiversFile
from hermes.domain.dora import Change, would_block
from hermes.domain.findings import Severity
from hermes.domain.governance import WAIVERS_FILE, WaiverEntry, evaluate_waivers
from hermes.domain.levels import resolve_security
from hermes.domain.org_simulation import (
    RepoOutcome,
    RepoPolicy,
    Simulation,
    TrunkEstimate,
    flat_changes,
    needs_trunk_estimate,
    repo_outcome,
)
from hermes.domain.schema_keys import unknown_keys
from hermes.domain.trail import code_pr_number
from hermes.domain.trunk import TrunkPolicy, counted_lines
from hermes.services.engine_users import CONFIG_FILE, EngineUser, engine_users
from hermes.services.loosening import cycle_view

__all__ = ["OrgVersion", "SimulationRequest", "org_version", "simulate"]

SCHEMA_FILE = "schemas/hermes-org.schema.json"
WINDOW_DAYS = 30
MAX_PRS = 60
"""Teto de PRs lidos por repositório na estimativa (cada um custa duas leituras)."""
_DAY = 86_400
_READERS = 8
"""Leituras em paralelo na estimativa (a API responde uma por vez, em ~0,3 s)."""
_Merged = tuple[tuple[str, int, str], int]


@dataclass(frozen=True)
class OrgVersion:
    """Uma versão do ``hermes-org.yml``: o texto, o que ele diz e o erro, se houver."""

    source: str
    config: HermesOrgConfig | None
    raw: Any
    error: str | None = None


def org_version(text: str, source: str) -> OrgVersion:
    """Lê e valida o arquivo; inválido não é exceção, é resultado (o PR mostra o erro)."""
    try:
        return OrgVersion(
            source, parse_contract(text, source, HermesOrgConfig), load_yaml(text, source)
        )
    except ContractError as error:
        return OrgVersion(source, None, None, str(error))


@dataclass(frozen=True)
class SimulationRequest:
    """O que simular."""

    org: str
    before: OrgVersion
    """Tem de ser válida (é a org de hoje)."""
    after: OrgVersion
    today: date
    now: int


def _waivers(text: str | None, org: HermesOrgConfig, today: date) -> list[str]:
    if text is None:
        return []
    try:
        parsed = parse_contract(text, WAIVERS_FILE, WaiversFile)
    except ContractError as error:
        return [f"CFG001: {error}"]
    entries = [WaiverEntry(w.regra, w.alvo, w.dono, w.criado, w.expira) for w in parsed.waivers]
    policy = org.waivers
    _, found = evaluate_waivers(entries, today, policy.max_dias, policy.nunca_dispensaveis)
    return [f"{f.rule_id}: {f.message}" for f in found if f.severity is Severity.BLOCK]


@dataclass(frozen=True)
class _Repo:
    """O que se lê de um repositório (igual nas duas simulações)."""

    user: EngineUser
    waivers: str | None
    version: str | None
    schema: Mapping[str, Any] | None


def _policy(repo: _Repo, org: HermesOrgConfig, raw: Any, today: date) -> RepoPolicy:
    name = repo.user.repo.name
    ring = org.hermes.schedule().ring_of(name)
    governed = name.lower() in {r.lower() for r in org.governanca.repositorios}
    team = org.governanca.quebra_vidro
    bypass = team.time if governed and team is not None else None
    unknown = unknown_keys(repo.schema, raw) if repo.schema is not None else []
    schema = (
        [f"CFG001: o engine {repo.version} deste repositório não conhece {', '.join(unknown)}"]
        if unknown
        else []
    )
    try:
        config = parse_contract(repo.user.config or "", CONFIG_FILE, HermesRepoConfig)
    except ContractError as error:
        problem = (
            "CFG002: hermes.yml não encontrado" if repo.user.config is None else f"CFG001: {error}"
        )
        return RepoPolicy(
            ring=ring, governed=governed, break_glass=bypass, problems=(*schema, problem)
        )
    floor = org.seguranca
    security = resolve_security(
        floor.nivel_minimo, floor.modo_minimo, config.seguranca.nivel, config.seguranca.modo
    )
    cycle = cycle_view(
        config,
        org.aprovadores_padrao,
        org.governanca.linhas_de_manutencao,
        org.implantacao.prefs(),
        org.trunk.prefs(),
        org.banco.prefs(),
    )
    problems = [f"{f.rule_id}: {f.message}" for f in security.findings]
    return RepoPolicy(
        security.level,
        security.mode,
        security.effective_gates(),
        cycle,
        ring,
        governed,
        bypass,
        (*schema, *problems, *_waivers(repo.waivers, org, today)),
    )


def _schemas(gh: GitHubClient, engine: str) -> Callable[[str | None], Mapping[str, Any] | None]:
    cache: dict[str, Mapping[str, Any] | None] = {}

    def read(version: str | None) -> Mapping[str, Any] | None:
        if version is None:
            return None
        if version not in cache:
            try:
                text = file_at(gh, engine, SCHEMA_FILE, version)
                cache[version] = json.loads(text) if text else None
            except (GitHubError, ValueError):
                cache[version] = None
        return cache[version]

    return read


def _change(gh: GitHubClient, slug: str, policy: TrunkPolicy, merged: _Merged) -> Change:
    (sha, at, subject), number = merged
    return Change(
        pr=number,
        commit=sha,
        title=subject,
        merged=at,
        lines=counted_lines(commit_numstat(gh, slug, sha), policy.ignore),
        started=pr_started(gh, slug, number),
    )


def _estimate(gh: GitHubClient, repo: _Repo, policy: TrunkPolicy, now: int) -> TrunkEstimate | None:
    """PRs que entraram na main nos últimos 30 dias contra o trunk novo; ``None`` sem leitura."""
    slug, branch = repo.user.repo.slug, repo.user.repo.default_branch
    try:
        commits = main_commits(gh, slug, branch, now - WINDOW_DAYS * _DAY)
        merged = [(c, n) for c in commits if (n := code_pr_number(c[2])) is not None][-MAX_PRS:]
        with ThreadPoolExecutor(max_workers=_READERS) as pool:
            changes = list(pool.map(partial(_change, gh, slug, policy), merged))
    except (GitHubError, KeyError, ValueError):
        return None
    blocked = [would_block(c, policy) for c in changes]
    rules = Counter(rule for found in blocked for rule in found)
    ages = all(c.started is not None for c in changes)
    return TrunkEstimate(len(changes), sum(1 for b in blocked if b), dict(rules), WINDOW_DAYS, ages)


def _outcome(
    gh: GitHubClient, repo: _Repo, request: SimulationRequest, before: HermesOrgConfig
) -> RepoOutcome:
    after = request.after.config
    if after is None:
        problem = f"hermes-org.yml inválido: {request.after.error}"
        return repo_outcome(repo.user.repo.name, RepoPolicy(), RepoPolicy(problems=(problem,)), ())
    old = _policy(repo, before, request.before.raw, request.today)
    new = _policy(repo, after, request.after.raw, request.today)
    estimate = (
        _estimate(gh, repo, new.cycle.trunk, request.now)
        if needs_trunk_estimate(old, new)
        else None
    )
    targets = set(old.cycle.smoke_checks)
    return repo_outcome(repo.user.repo.name, old, new, targets, estimate)


def simulate(gh: GitHubClient, request: SimulationRequest) -> Simulation:
    """Simula a org nova sobre cada repositório da org que usa o Hermes."""
    before = request.before.config
    if before is None:
        msg = f"{request.before.source}: a org de hoje é inválida: {request.before.error}"
        raise ContractError(msg)
    engine = (request.after.config or before).engine.repo
    schema = _schemas(gh, engine)
    outcomes, skipped = [], []
    for user in engine_users(gh, request.org, engine):
        if (
            user.config is None
        ):  # só chama o engine (ex.: a governança do .github): sem PR a avaliar
            skipped.append(user.repo.name)
            continue
        version = user.current(engine)
        waivers = file_at(gh, user.repo.slug, WAIVERS_FILE, user.repo.default_branch)
        repo = _Repo(user, waivers, version, schema(version))
        outcomes.append(_outcome(gh, repo, request, before))
    after = request.after.config
    changes = (
        flat_changes(before.model_dump(mode="json"), after.model_dump(mode="json"))
        if after is not None
        else []
    )
    return Simulation(
        request.org, tuple(outcomes), tuple(changes), request.after.error, tuple(skipped)
    )
