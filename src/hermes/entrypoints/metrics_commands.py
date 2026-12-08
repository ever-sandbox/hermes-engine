"""``hermes metricas``: DORA e trunk-based do repositório (ADR 0035).

Sem token, só o que o git sabe; com ``GITHUB_TOKEN``/``GH_TOKEN``, também a idade das branches e
o tempo com a main verde. ``--saida`` grava o JSON que o portal lê (artefato da entrega).
"""

import argparse
import json
import os
import sys
import time
from datetime import UTC, datetime
from functools import cache
from pathlib import Path
from typing import Any

from hermes.adapters.git import GitRepo
from hermes.adapters.github import GitHubClient, GitHubError, client_from_env
from hermes.adapters.worktree import Worktree, write_output
from hermes.adapters.yaml_loader import ContractError, parse_contract
from hermes.contracts.repo_config import HermesRepoConfig
from hermes.domain.findings import ExitCode
from hermes.domain.org_setup import REQUIRED_CHECK
from hermes.entrypoints.event_context import brand, org_text
from hermes.entrypoints.repository import repo_slug
from hermes.entrypoints.trunk_context import trunk_policy
from hermes.services.metricas import (
    WINDOW_DAYS,
    GitHubFacts,
    MetricsRequest,
    metrics_doc,
    metrics_text,
)
from hermes.services.promote import env_specs

__all__ = ["register"]


def _org(args: argparse.Namespace, slug: str) -> tuple[str | None, str]:
    try:
        return org_text(args, slug)
    except (GitHubError, ContractError, OSError, ValueError):
        return None, ""


def _github(slug: str) -> GitHubFacts:
    """Leituras do GitHub, se houver token. Cada falha vira "não se sabe", nunca erro."""
    try:
        gh = client_from_env()
    except GitHubError:
        return GitHubFacts()
    return GitHubFacts(state=_state_reader(gh, slug), started=_start_reader(gh, slug))


def _state_reader(gh: GitHubClient, slug: str) -> Any:
    @cache
    def read(sha: str) -> str | None:
        try:
            found = gh.get(f"/repos/{slug}/commits/{sha}/status?per_page=100") or {}
        except GitHubError:
            return None
        statuses = found.get("statuses") or []
        return next((s.get("state") for s in statuses if s.get("context") == REQUIRED_CHECK), None)

    return read


def _start_reader(gh: GitHubClient, slug: str) -> Any:
    def read(number: int) -> int | None:
        try:
            commits = gh.get_all(f"/repos/{slug}/pulls/{number}/commits") or []
        except GitHubError:
            return None
        dates = [
            datetime.fromisoformat(str(c["commit"]["author"]["date"]).replace("Z", "+00:00"))
            for c in commits
            if (c.get("commit") or {}).get("author", {}).get("date")
        ]
        return int(min(dates).astimezone(UTC).timestamp()) if dates else None

    return read


def _run(args: argparse.Namespace) -> int:
    text = Worktree(args.repo).read("hermes.yml")
    if text is None:
        sys.stderr.write("✗ hermes.yml não encontrado\n")
        return ExitCode.CONFIG_ERROR
    try:
        config = parse_contract(text, "hermes.yml", HermesRepoConfig)
    except ContractError as exc:
        sys.stderr.write(f"✗ {exc}\n")
        return ExitCode.CONFIG_ERROR
    slug = repo_slug(args)
    if os.environ.get("GH_TOKEN") and not os.environ.get("GITHUB_TOKEN"):
        # Local (GH_TOKEN=$(gh auth token)): a leitura do hermes-org.yml usa o GITHUB_TOKEN.
        os.environ["GITHUB_TOKEN"] = os.environ["GH_TOKEN"]
    org = _org(args, slug)
    request = MetricsRequest(
        repo=GitRepo(args.repo),
        rev="HEAD",
        envs=env_specs(config),
        policy=trunk_policy(org, text),
        now=int(time.time()),
        days=args.dias,
        github=_github(slug) if not args.sem_github else GitHubFacts(),
    )
    doc = {"repositorio": slug, **metrics_doc(request)}
    if args.saida:
        write_output(args.saida, json.dumps(doc, ensure_ascii=False, indent=2) + "\n")
    if args.json:
        sys.stdout.write(json.dumps(doc, ensure_ascii=False, indent=2) + "\n")
        return ExitCode.PASS
    markdown = metrics_text(brand(*org, slug), doc)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        write_output(Path(summary), markdown, append=True)
    else:
        sys.stdout.write(markdown)
    return ExitCode.PASS


def register(sub: Any) -> None:
    """Adiciona ``hermes metricas``."""
    cmd = sub.add_parser(
        "metricas", help="DORA (lead time, entregas, falhas, MTTR) e indicadores trunk-based"
    )
    cmd.set_defaults(handler=_run)
    cmd.add_argument("--repo", type=Path, default=Path(), help="clone completo na branch padrão")
    cmd.add_argument("--dias", type=int, default=WINDOW_DAYS, help="janela (padrão: 30)")
    cmd.add_argument("--json", action="store_true", help="saída em JSON")
    cmd.add_argument("--saida", type=Path, help="grava o JSON neste arquivo (o portal lê)")
    cmd.add_argument(
        "--sem-github", action="store_true", help="só o git (sem idade de branch e main verde)"
    )
