"""Quarentena nos comandos: as regras do PR e ``hermes quarentena`` (ADR 0028)."""

import argparse
import os
import sys
from pathlib import Path
from typing import Any

from hermes.adapters.git import GitError, GitRepo
from hermes.adapters.worktree import Worktree
from hermes.adapters.yaml_loader import dump_yaml
from hermes.domain.ci_event import EventFacts
from hermes.domain.findings import ExitCode, Finding
from hermes.domain.freeze import PrIdentity
from hermes.domain.quarantine import release_name
from hermes.entrypoints.event_context import changed_files, eyes_mode, repo_config
from hermes.entrypoints.maintenance_context import is_proven_rollback
from hermes.entrypoints.tokens import pull_requests
from hermes.services.quarantine import load_quarantine
from hermes.services.quarantine_rules import QuarantineCheck, quarantine_findings

__all__ = ["pr_quarantine_findings", "register"]

_REASON = "descreva por que o digest pode voltar (mínimo de 20 caracteres)"


def _base(repo: GitRepo, facts: EventFacts) -> str:
    """Branch padrão de agora, se a base do PR ficou para trás: um rollback que entrou depois da
    abertura do PR também vale. Na fila de merge, a base já é a ponta."""
    base = facts.base_sha or facts.head_sha
    try:
        tip = repo.resolve(f"refs/remotes/origin/{facts.default_branch}")
    except GitError:
        return base
    return tip if repo.is_ancestor(base, tip) else base


def pr_quarantine_findings(
    args: argparse.Namespace, facts: EventFacts, org: tuple[str | None, str], dev_mode: bool
) -> list[Finding]:
    """QUA001 a QUA003 do PR para a branch padrão."""
    if facts.pr_number is None or facts.base_sha is None or not facts.targets_default:
        return []
    repo = GitRepo(args.repo)
    base = _base(repo, facts)
    check = QuarantineCheck(
        repo=repo,
        base=base,
        config=repo_config(args, *org, base_text=repo.read_file(base, "hermes.yml")),
        pr=PrIdentity(facts.pr_number, facts.pr_title, facts.pr_branch),
        changed=changed_files(args, facts),
        read_head=Worktree(args.repo).read,
        dev_mode=dev_mode,
        rollback=is_proven_rollback(args, facts),
        eyes=eyes_mode(*org),
    )
    slug = os.environ.get("GITHUB_REPOSITORY", "local/repo")
    return quarantine_findings(
        pull_requests(slug) if os.environ.get("GITHUB_TOKEN") else None, check
    )


def _list(args: argparse.Namespace) -> int:
    found = load_quarantine(GitRepo(args.repo), args.rev)
    if not found.active:
        sys.stdout.write("nenhum digest em quarentena\n")
        return ExitCode.PASS
    for item in found.active:
        sys.stdout.write(f"{item.target}@{item.env}: {item.describe()}\n")
        doc = {
            "ambiente": item.env,
            "alvo": item.target,
            "digest": item.digest,
            "rollback": item.rollback,
            "motivo": _REASON,
        }
        body = "".join(f"    {line}\n" for line in dump_yaml(doc).splitlines())
        sys.stdout.write(f"  para liberar, num PR próprio, {release_name(item)}:\n{body}")
    return ExitCode.PASS


def register(sub: Any) -> None:
    """Adiciona ``hermes quarentena``."""
    cmd = sub.add_parser("quarentena", help="digests rejeitados por rollback e como liberar")
    cmd.set_defaults(handler=_list)
    cmd.add_argument("--repo", type=Path, default=Path())
    cmd.add_argument("--rev", default="HEAD", help="revisão da branch padrão")
