"""CLI ``hermes``. Cada comando só lê argumentos, chama um serviço e renderiza.

hermes validate            contratos da cópia de trabalho
hermes plan --base REV     o que roda e por quê (--why, --json)
hermes init                prepara o repositório (não sobrescreve nada)
hermes doctor              diagnóstico local
hermes novo --spec F       repositório novo pronto para o Hermes (ADR 0038)
"""

import argparse
import os
import re
import sys
from collections.abc import Callable, Sequence
from datetime import date, timedelta
from pathlib import Path

from hermes import __version__
from hermes.adapters.containers import ContainerInfraError
from hermes.adapters.git import GitError, GitRepo
from hermes.adapters.github import GitHubError
from hermes.adapters.worktree import Worktree
from hermes.adapters.yaml_loader import ContractError, parse_contract
from hermes.contracts.org_config import HermesOrgConfig
from hermes.contracts.repo_config import HermesRepoConfig
from hermes.domain.dev_mode import MAX_DAYS
from hermes.domain.findings import ExitCode, exit_code_for
from hermes.domain.levels import GateMode, SecurityLevel
from hermes.entrypoints import (
    apps_commands,
    break_glass_commands,
    bump_commands,
    delivery_commands,
    env_commands,
    metrics_commands,
    new_repo_commands,
    new_repo_request_commands,
    notify_commands,
    org_commands,
    platform_commands,
    politicas_commands,
    quarantine_commands,
    reading_commands,
    render,
    report_commands,
    signing_commands,
)
from hermes.entrypoints.tokens import engine_identity_problem
from hermes.services.doctor import run_doctor
from hermes.services.planning import PlanPolicy, make_plan
from hermes.services.scaffold import InitOptions, scaffold
from hermes.services.validation import load_org, validate_worktree

__all__ = ["main"]


def _org_text(args: argparse.Namespace) -> str | None:
    return Path(args.org).read_text(encoding="utf-8") if args.org else None


def _validate(args: argparse.Namespace) -> int:
    findings = validate_worktree(Worktree(args.repo), _org_text(args), date.today())
    render.render_findings(findings, sys.stdout)
    return exit_code_for(findings)


def _plan(args: argparse.Namespace) -> int:
    floor, policy = load_org(_org_text(args), args.org or "hermes-org.yml")
    plan_policy = PlanPolicy(floor, policy)
    outcome = make_plan(GitRepo(args.repo), args.base, args.head, date.today(), plan_policy)
    if args.json:
        render.render_plan_json(outcome, sys.stdout)
    else:
        render.render_plan(outcome, args.why, sys.stdout)
    return exit_code_for(outcome.findings)


def _current_product(repo: Path) -> str | None:
    """Produto do hermes.yml existente (rodar o init de novo não muda o nome das imagens)."""
    path = repo / "hermes.yml"
    if not path.is_file():
        return None
    return parse_contract(path.read_text(encoding="utf-8"), "hermes.yml", HermesRepoConfig).produto


def _init_options(args: argparse.Namespace) -> InitOptions:
    engine_repo, engine_ref, registry = args.engine_repo, args.engine_ref, args.registry
    if args.org:
        org = parse_contract(_org_text(args) or "", args.org, HermesOrgConfig)
        engine_repo, engine_ref = engine_repo or org.engine.repo, engine_ref or org.engine.ref
        registry = registry or org.registry
    if not engine_repo:
        msg = "informe --engine-repo <owner>/<repo> ou --org hermes-org.yml"
        raise ContractError(msg)
    produto = args.produto or _current_product(args.repo)
    produto = produto or re.sub(r"[^a-z0-9-]+", "-", args.repo.resolve().name.lower())
    return InitOptions(
        produto,
        engine_repo,
        engine_ref or f"hermes/v{__version__}",
        SecurityLevel(args.nivel),
        GateMode(args.modo),
        registry,
        None if args.sem_modo_dev else date.today() + timedelta(days=args.dias_modo_dev),
    )


def _init(args: argparse.Namespace) -> int:
    result = scaffold(Worktree(args.repo), _init_options(args), args.dry_run)
    render.render_init(result, args.dry_run, sys.stdout)
    return ExitCode.PASS


def _doctor(args: argparse.Namespace) -> int:
    checks = run_doctor(Worktree(args.repo), GitRepo(args.repo), _org_text(args), date.today())
    render.render_checks(checks, sys.stdout)
    failed = any(not c.ok and c.blocking for c in checks)
    return ExitCode.CONFIG_ERROR if failed else ExitCode.PASS


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="hermes", description="Hermes CI/CD")
    parser.add_argument("--version", action="version", version=f"hermes {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)
    commands: dict[str, Callable[[argparse.Namespace], int]] = {
        "validate": _validate,
        "plan": _plan,
        "init": _init,
        "doctor": _doctor,
    }
    for name, handler in commands.items():
        cmd = sub.add_parser(name)
        cmd.set_defaults(handler=handler)
        cmd.add_argument("--repo", type=Path, default=Path())
        cmd.add_argument("--org", help="caminho do hermes-org.yml (pisos e engine da org)")
    plan = sub.choices["plan"]
    plan.add_argument("--base", required=True)
    plan.add_argument("--head", default="HEAD")
    plan.add_argument("--why", action="store_true")
    plan.add_argument("--json", action="store_true")
    init = sub.choices["init"]
    init.add_argument("--produto")
    init.add_argument("--engine-repo")
    init.add_argument("--engine-ref")
    init.add_argument("--nivel", choices=[lv.value for lv in SecurityLevel], default="bronze")
    init.add_argument("--modo", choices=[m.value for m in GateMode], default="observe")
    init.add_argument("--registry", help="prefixo das imagens (padrão: o do hermes-org.yml)")
    init.add_argument(
        "--sem-modo-dev", action="store_true", help="não começa em modo desenvolvimento"
    )
    init.add_argument(
        "--dias-modo-dev",
        type=int,
        choices=range(1, MAX_DAYS + 1),
        default=MAX_DAYS,
        metavar=f"1..{MAX_DAYS}",
        help=f"validade do modo desenvolvimento do projeto novo (padrão: {MAX_DAYS})",
    )
    init.add_argument("--dry-run", action="store_true")
    platform_commands.register(sub)
    delivery_commands.register(sub)
    signing_commands.register(sub)
    politicas_commands.register(sub)
    notify_commands.register(sub)
    apps_commands.register(sub)
    bump_commands.register(sub)
    quarantine_commands.register(sub)
    env_commands.register(sub)
    metrics_commands.register(sub)
    reading_commands.register(sub)
    report_commands.register(sub)
    org_commands.register(sub)
    break_glass_commands.register(sub)
    new_repo_commands.register(sub)
    new_repo_request_commands.register(sub)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Executa o comando; erros viram o código de saída documentado."""
    args = _parser().parse_args(argv)
    problem = engine_identity_problem(os.environ)
    if problem:
        sys.stderr.write(f"✗ config: {problem}; use a mesma tag no uses e no engine-ref\n")
        return ExitCode.CONFIG_ERROR
    try:
        code: int = args.handler(args)
    except (GitError, GitHubError, ContainerInfraError) as exc:
        sys.stderr.write(f"✗ infraestrutura: {exc}\n")
        return ExitCode.INFRASTRUCTURE_ERROR
    except (ContractError, FileNotFoundError, ValueError) as exc:
        sys.stderr.write(f"✗ config: {exc}\n")
        return ExitCode.CONFIG_ERROR
    return code


if __name__ == "__main__":
    raise SystemExit(main())
