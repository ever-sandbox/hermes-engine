"""``hermes ambientes``: o que roda em cada ambiente e quem precisa agir (Fase C)."""

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any

from hermes.adapters.github import GitHubError
from hermes.adapters.worktree import Worktree
from hermes.adapters.yaml_loader import ContractError, parse_contract
from hermes.contracts.repo_config import HermesRepoConfig
from hermes.domain.findings import ExitCode
from hermes.entrypoints.repository import repo_slug
from hermes.entrypoints.tokens import pull_requests
from hermes.services.env_matrix import OpenFamilies, env_matrix, matrix_doc, matrix_text
from hermes.services.promote import env_specs

__all__ = ["register"]


def _families(args: argparse.Namespace) -> OpenFamilies | None:
    """PRs abertos do Hermes, se houver token; sem token, a matriz sai sem eles."""
    if not (os.environ.get("GITHUB_TOKEN") or os.environ.get("HERMES_TOKEN")):
        return None
    try:
        prs = pull_requests(repo_slug(args))
    except (GitHubError, SystemExit, ValueError):
        return None
    cache: dict[str, int | None] = {}

    def find(prefix: str) -> int | None:
        if prefix not in cache:
            try:
                found = prs.open_prs_with_prefix(prefix)
            except GitHubError:
                found = []
            cache[prefix] = max((n for n, _ in found), default=None)
        return cache[prefix]

    return find


def _show(args: argparse.Namespace) -> int:
    tree = Worktree(args.repo)
    text = tree.read("hermes.yml")
    if text is None:
        sys.stderr.write(
            "✗ CFG002 hermes.yml não encontrado. Rode `hermes init` ou use --repo <pasta>.\n"
        )
        return ExitCode.CONFIG_ERROR
    try:
        config = parse_contract(text, "hermes.yml", HermesRepoConfig)
    except ContractError as exc:
        sys.stderr.write(f"✗ {exc}\n")
        return ExitCode.CONFIG_ERROR
    matrix = env_matrix(tree, env_specs(config), _families(args))
    if args.json:
        sys.stdout.write(json.dumps(matrix_doc(matrix), ensure_ascii=False, indent=2) + "\n")
    else:
        sys.stdout.write(matrix_text(matrix))
    return ExitCode.PASS


def register(sub: Any) -> None:
    """Adiciona ``hermes ambientes``."""
    cmd = sub.add_parser(
        "ambientes", help="o que roda em cada ambiente e o que espera aprovação ou merge"
    )
    cmd.set_defaults(handler=_show)
    cmd.add_argument("--repo", type=Path, default=Path(), help="clone na branch padrão")
    cmd.add_argument("--json", action="store_true", help="saída em JSON")
