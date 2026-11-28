"""Comandos de plataforma: ``hermes ci``, ``hermes status`` e ``hermes setup org``.

Lêem o ambiente do GitHub Actions (``GITHUB_*``) e delegam aos serviços.
"""

import argparse
import json
import os
import sys
from datetime import date
from functools import partial
from pathlib import Path
from typing import Any

from hermes.adapters.git import GitRepo
from hermes.adapters.github import GitHubClient, client_from_env
from hermes.adapters.github_prs import PullRequests
from hermes.adapters.worktree import Worktree, write_output
from hermes.adapters.yaml_loader import load_contract, parse_contract
from hermes.contracts.org_config import HermesOrgConfig
from hermes.contracts.repo_config import HermesRepoConfig
from hermes.contracts.report import HermesReport
from hermes.domain.ci_event import EventFacts, facts_from_event, needs_verdict
from hermes.domain.dev_mode import dev_mode_status
from hermes.domain.findings import ExitCode, Finding
from hermes.domain.org_setup import REQUIRED_CHECK
from hermes.domain.signature import SignerIdentity
from hermes.services.approvals import production_findings
from hermes.services.ci_run import CiContext, run_ci
from hermes.services.execute import ExecOptions
from hermes.services.org_setup import apply_steps, plan_setup
from hermes.services.promote import (
    PromoteHooks,
    PromoteInput,
    SmokeUnavailableError,
    env_specs,
    promote,
)
from hermes.services.release_policy import ReleaseCheck, release_findings
from hermes.services.report_markdown import report_markdown
from hermes.services.rollback import RollbackRequest, open_rollback, was_rolled_back
from hermes.services.smoke import run_smoke
from hermes.services.validation import load_org

__all__ = ["register"]


def _facts(args: argparse.Namespace) -> EventFacts:
    name = os.environ.get("GITHUB_EVENT_NAME")
    if not name:
        return EventFacts("local", GitRepo(args.repo).resolve(args.head), args.base)
    payload: dict[str, Any] = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text())
    return facts_from_event(name, payload, os.environ["GITHUB_SHA"])


def _run_url() -> str | None:
    run_id = os.environ.get("GITHUB_RUN_ID")
    if not run_id:
        return None
    server = os.environ.get("GITHUB_SERVER_URL", "https://github.com")
    return f"{server}/{os.environ['GITHUB_REPOSITORY']}/actions/runs/{run_id}"


def _oidc() -> tuple[str, str] | None:
    url, token = (os.environ.get(f"ACTIONS_ID_TOKEN_REQUEST_{k}") for k in ("URL", "TOKEN"))
    return (url, token) if url and token else None


def _exec_options(
    args: argparse.Namespace, facts: EventFacts, engine_repo: str | None
) -> ExecOptions | None:
    if not args.execute:
        return None
    product = load_contract(args.repo / "hermes.yml", HermesRepoConfig).produto
    slug = os.environ.get("GITHUB_REPOSITORY", "local/repo")
    return ExecOptions(
        product=product,
        head_sha=facts.head_sha,
        registry=args.registry,
        publish=facts.trusted and bool(args.registry),
        username=os.environ.get("GITHUB_ACTOR", "hermes"),
        token=os.environ.get("GITHUB_TOKEN"),
        signer=SignerIdentity(engine_repo, slug) if engine_repo else None,
        oidc=_oidc(),
    )


def _changed(args: argparse.Namespace, facts: EventFacts) -> list[str]:
    if facts.base_sha is None:
        return []
    return list(GitRepo(args.repo).changed_files(facts.base_sha, facts.head_sha))


def _org_text(args: argparse.Namespace, slug: str) -> tuple[str | None, str]:
    """hermes-org.yml local (--org) ou do repo ``.github`` da org (fonte da verdade no CI)."""
    if getattr(args, "org", None):
        return Path(args.org).read_text(encoding="utf-8"), args.org
    if not os.environ.get("GITHUB_TOKEN") or "/" not in slug:
        return None, "hermes-org.yml"
    owner = slug.split("/", 1)[0]
    found = client_from_env().read_file(f"{owner}/.github", "hermes-org.yml")
    return (found[0] if found else None), f"{owner}/.github:hermes-org.yml"


def _engine_repo(org_text: str | None, source: str) -> str | None:
    if org_text is None:
        return os.environ.get("HERMES_ENGINE_REPO") or None
    return parse_contract(org_text, source, HermesOrgConfig).engine.repo


def _dev_mode(org_text: str | None, source: str) -> tuple[bool, tuple[Finding, ...]]:
    if org_text is None:
        return False, ()
    org = parse_contract(org_text, source, HermesOrgConfig)
    dev = org.governanca.modo_dev
    if dev is None or not dev.autoaprovacao:
        return False, ()
    return dev_mode_status(dev.expira, date.today())


def _approval_findings(
    args: argparse.Namespace, facts: EventFacts, slug: str, dev_mode: bool
) -> list[Finding]:
    if facts.pr_number is None or not os.environ.get("GITHUB_TOKEN"):
        return []
    config = load_contract(args.repo / "hermes.yml", HermesRepoConfig)
    prs = PullRequests(client_from_env(), slug)
    changed, repo, tree = _changed(args, facts), GitRepo(args.repo), Worktree(args.repo)
    base = facts.base_sha or facts.head_sha
    check = ReleaseCheck(
        config=config,
        pr_number=facts.pr_number,
        changed=changed,
        base_files=frozenset(repo.list_files(base)),
        head_files=frozenset(tree.list_files()),
        read_base=partial(repo.read_file, base),
        read_head=tree.read,
        dev_mode=dev_mode,
    )
    return [
        *production_findings(prs, config, facts.pr_number, changed, dev_mode),
        *release_findings(prs, check),
    ]


def _ci(args: argparse.Namespace) -> int:
    slug = os.environ.get("GITHUB_REPOSITORY", "local/repo")
    org_text, org_source = _org_text(args, slug)
    floor, policy = load_org(org_text, org_source)
    dev_mode, dev_findings = _dev_mode(org_text, org_source)
    facts = _facts(args)
    extra = (*dev_findings, *_approval_findings(args, facts, slug, dev_mode))
    exec_options = _exec_options(args, facts, _engine_repo(org_text, org_source))
    ctx = CiContext(slug, facts, args.engine_ref, _run_url(), floor, policy, exec_options, extra)
    report = run_ci(GitRepo(args.repo), Worktree(args.repo), ctx, date.today())
    write_output(args.report, report.model_dump_json(by_alias=True, indent=2) + "\n")
    markdown = report_markdown(report)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    write_output(Path(summary), markdown, append=True) if summary else sys.stdout.write(markdown)
    return int(report.exit_code)


def _status(args: argparse.Namespace) -> int:
    failures = needs_verdict(json.loads(os.environ.get("NEEDS_JSON", "{}")))
    facts = _facts(args)
    state = "failure" if failures else "success"
    body = {
        "state": state,
        "context": REQUIRED_CHECK,
        "description": ("; ".join(failures) or "todos os jobs passaram")[:140],
        "target_url": _run_url(),
    }
    slug = os.environ["GITHUB_REPOSITORY"]
    client_from_env().call("POST", f"/repos/{slug}/statuses/{facts.head_sha}", body)
    sys.stdout.write(f"{REQUIRED_CHECK}: {state} em {facts.head_sha[:7]}\n")
    return ExitCode.CHECK_FAILED if failures else ExitCode.PASS


def _automation(args: argparse.Namespace) -> tuple[PullRequests, HermesRepoConfig, str] | None:
    token = os.environ.get("HERMES_TOKEN")
    if not token:
        sys.stderr.write("✗ HERMES_TOKEN ausente: PR aberto com GITHUB_TOKEN não dispara o CI.\n")
        return None
    config = load_contract(args.repo / "hermes.yml", HermesRepoConfig)
    prs = PullRequests(GitHubClient(token), os.environ["GITHUB_REPOSITORY"])
    return prs, config, os.environ.get("GITHUB_REF_NAME", "main")


def _registry_auth() -> tuple[str, str] | None:
    token = os.environ.get("GITHUB_TOKEN")
    return (os.environ.get("GITHUB_ACTOR", "hermes"), token) if token else None


def _promote(args: argparse.Namespace) -> int:
    auto = _automation(args)
    if auto is None:
        return ExitCode.INFRASTRUCTURE_ERROR
    prs, config, base = auto
    facts, repo = _facts(args), GitRepo(args.repo)
    report = (
        HermesReport.model_validate_json(args.report.read_text(encoding="utf-8"))
        if args.report.is_file()
        else None
    )
    hooks = PromoteHooks(
        smoke=lambda env, digests: run_smoke(
            args.repo, env, digests, config.alvos.smoke, _registry_auth()
        ),
        rollback=lambda env, targets, reason: open_rollback(
            prs, repo, RollbackRequest(env, targets, reason, facts.head_sha, base)
        ),
        was_rolled_back=lambda env: was_rolled_back(repo, facts.head_sha, env),
    )
    slug = os.environ.get("GITHUB_REPOSITORY", "local/repo")
    dev_mode, _ = _dev_mode(*_org_text(args, slug))
    data = PromoteInput(
        config, facts, report, _changed(args, facts), base, repo.subject(facts.head_sha), dev_mode
    )
    try:
        lines = promote(prs, Worktree(args.repo), data, hooks)
    except SmokeUnavailableError as exc:
        sys.stderr.write(f"✗ infraestrutura: smoke não pôde rodar; nada promovido.\n{exc}\n")
        return ExitCode.INFRASTRUCTURE_ERROR
    sys.stdout.write("\n".join(lines) + "\n")
    return ExitCode.PASS


def _rollback(args: argparse.Namespace) -> int:
    auto = _automation(args)
    if auto is None:
        return ExitCode.INFRASTRUCTURE_ERROR
    prs, config, base = auto
    env = next((e for e in env_specs(config) if e.name == args.ambiente), None)
    if env is None:
        sys.stderr.write(f"✗ ambiente '{args.ambiente}' não existe no hermes.yml\n")
        return ExitCode.CONFIG_ERROR
    repo = GitRepo(args.repo)
    head = repo.resolve("HEAD")
    req = RollbackRequest(env, args.target or [], args.motivo, head, base)
    sys.stdout.write("\n".join(open_rollback(prs, repo, req)) + "\n")
    return ExitCode.PASS


def _setup(args: argparse.Namespace) -> int:
    steps = plan_setup(client_from_env(), args.org_name, args.config.read_text(encoding="utf-8"))
    for step in steps:
        sys.stdout.write(f"[{step.status:9}] {step.target}  {step.detail}\n")
    if not args.apply:
        sys.stdout.write("Plano apenas (dry-run). Para aplicar: --apply\n")
        return ExitCode.PASS
    sys.stdout.write(f"aplicados: {apply_steps(steps)} passo(s)\n")
    return ExitCode.PASS


def register(sub: Any) -> None:
    """Adiciona os comandos de plataforma ao parser do ``hermes``."""
    for name, handler in (("ci", _ci), ("status", _status), ("promote", _promote)):
        cmd = sub.add_parser(name)
        cmd.set_defaults(handler=handler)
        cmd.add_argument("--repo", type=Path, default=Path())
        cmd.add_argument("--base", help="só local: base de comparação")
        cmd.add_argument("--head", default="HEAD", help="só local")
    ci = sub.choices["ci"]
    ci.add_argument("--report", type=Path, default=Path("hermes-report.json"))
    ci.add_argument("--engine-ref", default="local")
    ci.add_argument("--org", help="caminho do hermes-org.yml")
    ci.add_argument("--execute", action="store_true", help="roda testes e scans em contêiner")
    ci.add_argument("--registry", help="prefixo de imagens; publica só em push no branch padrão")
    rollback_cmd = sub.add_parser("rollback")
    rollback_cmd.set_defaults(handler=_rollback)
    rollback_cmd.add_argument("--repo", type=Path, default=Path())
    rollback_cmd.add_argument("--ambiente", required=True)
    rollback_cmd.add_argument("--target", action="append", help="repita para vários")
    rollback_cmd.add_argument("--motivo", default="rollback solicitado manualmente")
    promote_cmd = sub.choices["promote"]
    promote_cmd.add_argument("--report", type=Path, default=Path("hermes-report.json"))
    setup = sub.add_parser("setup").add_subparsers(dest="scope", required=True)
    org = setup.add_parser("org")
    org.set_defaults(handler=_setup)
    org.add_argument("org_name")
    org.add_argument("--config", type=Path, required=True, help="hermes-org.yml local")
    org.add_argument("--apply", action="store_true")
