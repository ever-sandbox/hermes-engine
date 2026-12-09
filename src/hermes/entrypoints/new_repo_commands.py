"""``hermes novo``: repositório novo pronto para o Hermes e seguro desde o primeiro commit.

    hermes novo --spec novo.json --org ORG [--config hermes-org.yml] [--apply]
                [--issue N --issue-repo OWNER/REPO] [--saida-md ARQ] [--materializar DIR]

Sem ``--apply`` só valida o pedido, monta a árvore em memória e mostra o plano (nada é escrito no
GitHub). Com ``--apply`` cria o repositório com o token de governança (``GH_TOKEN``: App Hermes
Governança; PAT só como reserva, se a org permitir) e abre o PR de governança no ``.github``.
"""

import argparse
import os
import re
import sys
from pathlib import Path
from typing import Any

from hermes import __version__
from hermes.adapters.github import GitHubClient, GitHubError, client_from_env
from hermes.adapters.github_prs import PullRequests
from hermes.adapters.worktree import write_files, write_output
from hermes.adapters.yaml_loader import load_contract, parse_contract
from hermes.contracts.new_repo import NewRepoSpec
from hermes.contracts.org_config import HermesOrgConfig
from hermes.domain.findings import ExitCode
from hermes.domain.tokens import fallback_warning
from hermes.entrypoints.tokens import setup_token_problem
from hermes.services.new_repo import build_tree
from hermes.services.new_repo_apply import apply_new_repo
from hermes.services.new_repo_context import NewRepoContext
from hermes.services.new_repo_text import (
    PLAN_MARKER,
    RESULT_MARKER,
    governance_body,
    plan_markdown,
    plan_text,
    result_markdown,
)

__all__ = ["register"]


def _context(args: argparse.Namespace) -> NewRepoContext:
    if not args.config.is_file():
        msg = f"{args.config}: hermes-org.yml não encontrado (informe --config)"
        raise FileNotFoundError(msg)
    org = parse_contract(args.config.read_text(encoding="utf-8"), str(args.config), HermesOrgConfig)
    return NewRepoContext(
        org=args.org,
        engine_repo=org.engine.repo,
        engine_version=args.versao_engine or __version__,
        registry=org.registry,
        docs_url=org.identidade.documentacao or "",
        liquibase_base=org.banco.imagem_base or "",
    )


def _issue_client(issue_repo: str) -> GitHubClient:
    """No Actions do próprio repositório da issue, o ``GITHUB_TOKEN`` comenta; fora, o GH_TOKEN."""
    token = os.environ.get("GITHUB_TOKEN")
    if token and os.environ.get("GITHUB_REPOSITORY") == issue_repo:
        return client_from_env({"GITHUB_TOKEN": token})
    return client_from_env()


def _comment(args: argparse.Namespace, marker: str, body: str) -> None:
    """Comentário na issue do pedido (um por marcador). Falha vira aviso: o repositório vale."""
    if args.issue is None:
        return
    try:
        prs = PullRequests(_issue_client(args.issue_repo), args.issue_repo)
        prs.upsert_comment(args.issue, marker, body)
    except GitHubError as error:
        sys.stderr.write(f"⚠ comentário na issue não publicado: {error}\n")
        return
    sys.stdout.write(f"comentário atualizado na issue {args.issue_repo}#{args.issue}\n")


def _apply(args: argparse.Namespace, spec: NewRepoSpec, tree: dict[str, str]) -> int:
    gh = client_from_env()
    actions_token = os.environ.get("GITHUB_TOKEN") if os.environ.get("GITHUB_ACTIONS") else None
    problem = setup_token_problem(gh, args.org, actions_token)
    if problem:
        sys.stderr.write(f"✗ token recusado: {problem}\n")
        return ExitCode.BLOCKED_BY_POLICY
    warning = fallback_warning(gh.token, os.environ.get("HERMES_APP_RESULTADO", ""))
    if warning:
        sys.stdout.write(f"{warning}\n")
    applied = apply_new_repo(
        gh, spec, args.org, tree, lambda missing: governance_body(spec, args.org, missing)
    )
    for line in applied.lines:
        sys.stdout.write(f"✓ {line}\n")
    for line in applied.warnings:
        sys.stdout.write(f"⚠ {line}\n")
    body = result_markdown(spec, applied)
    if args.saida_md:
        write_output(args.saida_md, body)
    _comment(args, RESULT_MARKER, body)
    return ExitCode.PASS


def _novo(args: argparse.Namespace) -> int:
    args.issue_repo = args.issue_repo or f"{args.org}/.github"
    if args.versao_engine and not re.fullmatch(r"\d+\.\d+\.\d+", args.versao_engine):
        msg = f"--versao-engine {args.versao_engine!r}: use X.Y.Z (sem o 'v')"
        raise ValueError(msg)
    spec = load_contract(args.spec, NewRepoSpec)
    tree = build_tree(spec, _context(args))
    sys.stdout.write(plan_text(spec, args.org, tree))
    if args.materializar:
        write_files(args.materializar, {path: text.encode() for path, text in tree.items()})
        sys.stdout.write(f"árvore gravada em {args.materializar}\n")
    if not args.apply:
        body = plan_markdown(spec, args.org, tree)
        if args.saida_md:
            write_output(args.saida_md, body)
        _comment(args, PLAN_MARKER, body)
        sys.stdout.write("Plano apenas: nada foi criado. Para criar: --apply\n")
        return ExitCode.PASS
    try:
        return _apply(args, spec, tree)
    except ValueError as exc:
        sys.stderr.write(f"✗ {exc}\n")
        return ExitCode.BLOCKED_BY_POLICY


def register(sub: Any) -> None:
    """Adiciona ``hermes novo`` ao parser do ``hermes``."""
    cmd = sub.add_parser(
        "novo", help="cria um repositório (monorepo ou single) pronto para o Hermes"
    )
    cmd.set_defaults(handler=_novo)
    cmd.add_argument("--spec", type=Path, required=True, help="pedido (hermes-novo.schema.json)")
    cmd.add_argument("--org", required=True, help="org do GitHub onde o repositório nasce")
    cmd.add_argument(
        "--config",
        type=Path,
        default=Path("hermes-org.yml"),
        help="hermes-org.yml da org (engine, registry, documentação)",
    )
    cmd.add_argument("--apply", action="store_true", help="cria de verdade (requer GH_TOKEN)")
    cmd.add_argument("--issue", type=int, help="issue do pedido, para o comentário")
    cmd.add_argument("--issue-repo", help="repositório da issue (padrão: <org>/.github)")
    cmd.add_argument("--saida-md", type=Path, help="grava o resumo Markdown neste arquivo")
    cmd.add_argument("--materializar", type=Path, help="grava a árvore gerada nesta pasta")
    cmd.add_argument(
        "--versao-engine",
        help="versão do engine fixada no repositório (padrão: a deste engine, ex.: 0.43.0)",
    )
