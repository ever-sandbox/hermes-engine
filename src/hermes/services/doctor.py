"""Caso de uso ``hermes doctor``: por que o Hermes não funciona neste repositório?

Cada verificação diz o que está errado e como corrigir. Verificações que dependem da API do
GitHub (secrets, rulesets, Environments) entram com ``hermes setup org``.
"""

import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date

from hermes.adapters.git import GitError, GitRepo
from hermes.adapters.worktree import Worktree
from hermes.adapters.yaml_loader import ContractError, parse_contract
from hermes.contracts.repo_config import HermesRepoConfig
from hermes.domain.callers import (
    comment_permission,
    deployments_permission,
    missing_teams_secrets,
    passes_secret,
)
from hermes.domain.config_check import base_file, targets_without_base
from hermes.domain.findings import Severity
from hermes.domain.targets import discover_targets
from hermes.services.app_setup import DELIVERY
from hermes.services.scaffold import CALLER_FILE, CALLER_FILES, PROMOTE_CALLER_FILE
from hermes.services.snapshot import CONFIG_FILE
from hermes.services.validation import validate_worktree

__all__ = ["Check", "run_doctor"]


@dataclass(frozen=True)
class Check:
    """Resultado de uma verificação."""

    name: str
    ok: bool
    detail: str
    blocking: bool = True
    skipped: bool = False


def _skip(name: str, why: str) -> Check:
    """Nada a conferir (sem caller, sem targets): nem ✓ nem ✗."""
    return Check(name, True, f"pulado ({why})", blocking=False, skipped=True)


def _no_callers(tree: Worktree) -> bool:
    return all(tree.read(path) is None for path in CALLER_FILES)


def _git(repo: GitRepo) -> Check:
    try:
        repo.ensure_full_history()
    except GitError as exc:
        return Check("git", False, str(exc))
    return Check("git", True, "repositório com histórico completo")


def _contracts(tree: Worktree, org_text: str | None, today: date) -> Check:
    findings = validate_worktree(tree, org_text, today)
    blocking = [f for f in findings if f.severity is Severity.BLOCK]
    if blocking:
        return Check("contratos", False, "; ".join(f"{f.rule_id} {f.message}" for f in blocking))
    return Check("contratos", True, f"hermes.yml e waivers válidos ({len(findings)} aviso(s))")


def _caller_permissions(caller: str) -> str | None:
    if not re.search(r"^\s*id-token:\s*write", caller, re.MULTILINE):
        return "caller sem 'id-token: write': o gate signature não consegue assinar imagens"
    if not comment_permission(caller):
        return "caller sem 'pull-requests: write': o GitHub recusa iniciar o workflow do engine"
    if not deployments_permission(caller):
        return "caller sem 'deployments: read': o GitHub recusa iniciar o workflow do engine"
    return None


def _caller(tree: Worktree) -> Check:
    caller = tree.read(CALLER_FILE)
    if caller is None:
        return Check("caller", False, f"{CALLER_FILE} não existe. Rode: hermes init")
    try:
        config = parse_contract(tree.read(CONFIG_FILE) or "", CONFIG_FILE, HermesRepoConfig)
    except ContractError:
        return Check("caller", False, "hermes.yml inválido; veja a verificação 'contratos'")
    used = re.search(r"/\.github/workflows/ci\.yml@(\S+)", caller)
    if used is None:
        return Check("caller", False, f"{CALLER_FILE} não chama o workflow do engine")
    if used.group(1) != config.engine.ref:
        detail = f"caller usa {used.group(1)} e hermes.yml diz {config.engine.ref}; alinhe"
        return Check("caller", False, detail)
    missing = _caller_permissions(caller)
    if missing:
        return Check("caller", False, missing + "; adicione em permissions do caller")
    return Check("caller", True, f"usa o engine {config.engine.ref}")


def _promote_caller(tree: Worktree) -> Check:
    """Caller da promoção sob demanda (o portal dispara este workflow). Não bloqueia."""
    caller = tree.read(PROMOTE_CALLER_FILE)
    if caller is None:
        detail = f"{PROMOTE_CALLER_FILE} não existe: ninguém pede promoção. Rode: hermes init"
        return Check("promover", False, detail, blocking=False)
    if not re.search(r"/\.github/workflows/promote\.yml@\S+", caller):
        detail = f"{PROMOTE_CALLER_FILE} não chama o workflow promote.yml do engine"
        return Check("promover", False, detail, blocking=False)
    return Check("promover", True, "promoção sob demanda disponível (Actions ou portal)")


def _teams(tree: Worktree) -> Check:
    """Callers que não repassam os secrets do Teams. Não bloqueia: os avisos são opcionais."""
    if _no_callers(tree):
        return _skip("teams", "sem caller")
    missing = [
        f"{path} ({', '.join(found)})"
        for path in CALLER_FILES
        if (found := missing_teams_secrets(tree.read(path) or ""))
    ]
    if missing:
        detail = "callers que não repassam os secrets do Teams: " + "; ".join(missing)
        return Check("teams", False, detail + "; sem eles não há avisos", blocking=False)
    return Check("teams", True, "callers repassam os secrets do Teams (opcionais)")


def _app(tree: Worktree) -> Check:
    """Callers que não repassam a chave da App Hermes Entrega. Não bloqueia: há o PAT."""
    if _no_callers(tree):
        return _skip("app", "sem caller")
    missing = [
        path
        for path in CALLER_FILES
        if (text := tree.read(path)) is not None and not passes_secret(text, DELIVERY.secret)
    ]
    if missing:
        detail = f"não repassam {DELIVERY.secret}: {', '.join(missing)} (só o PAT funciona)"
        return Check("app", False, detail, blocking=False)
    return Check("app", True, "callers repassam a chave da App Hermes Entrega")


def _targets(tree: Worktree) -> Check:
    try:
        targets = discover_targets(tree.list_files())
    except ValueError as exc:
        return Check("targets", False, str(exc))
    if not targets:
        detail = "nenhum target encontrado (.csproj, pom.xml, build.gradle, angular.json)"
        return Check("targets", False, detail, blocking=False)
    return Check("targets", True, ", ".join(f"{t.id} ({t.stack})" for t in targets))


_STANDARD_ROOTS = ("apps/", "shared/libraries/")


def _layout(tree: Worktree) -> Check:
    try:
        targets = discover_targets(tree.list_files())
    except ValueError as exc:
        return Check("padrão", False, str(exc))
    if not targets:
        return _skip("padrão", "sem targets para conferir")
    outside = [t.path or "." for t in targets if not t.path.startswith(_STANDARD_ROOTS)]
    if outside:
        detail = f"targets fora de apps/<categoria>/ ou shared/libraries/: {', '.join(outside)}"
        return Check("padrão", False, detail, blocking=False)
    return Check("padrão", True, "targets nas pastas do padrão de monorepo")


def _bases(tree: Worktree) -> Check:
    files = tree.list_files()
    try:
        targets = discover_targets(files)
    except ValueError as exc:
        return Check("kustomize", False, str(exc))
    if not targets:
        return _skip("kustomize", "sem targets para conferir")
    present = set(files)
    missing = targets_without_base([t.id for t in targets if t.dockerfile in present], files)
    if missing:
        paths = ", ".join(base_file(t) for t in missing)
        return Check(
            "kustomize", False, f"targets com Dockerfile sem base: {paths}. Rode: hermes init"
        )
    return Check("kustomize", True, "todo target implantável tem base do Kustomize")


def run_doctor(tree: Worktree, repo: GitRepo, org_text: str | None, today: date) -> list[Check]:
    """Roda todas as verificações locais, na ordem em que um humano as corrigiria."""
    checks: list[Callable[[], Check]] = [
        lambda: _git(repo),
        lambda: _contracts(tree, org_text, today),
        lambda: _caller(tree),
        lambda: _promote_caller(tree),
        lambda: _teams(tree),
        lambda: _app(tree),
        lambda: _targets(tree),
        lambda: _layout(tree),
        lambda: _bases(tree),
    ]
    return [check() for check in checks]
