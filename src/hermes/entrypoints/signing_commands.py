"""``hermes assinar``: assina as imagens publicadas pelo ``hermes ci`` (ADR 0011 e 0027)."""

import argparse
import os
import sys
from pathlib import Path
from typing import Any

from hermes.adapters.containers import CosignAccess
from hermes.adapters.worktree import write_output
from hermes.adapters.yaml_loader import parse_contract
from hermes.contracts.org_config import HermesOrgConfig
from hermes.contracts.report import HermesReport, ImageKind
from hermes.domain.ci_event import EventFacts, delivers
from hermes.domain.findings import ExitCode
from hermes.domain.signature import SignerIdentity
from hermes.entrypoints.event_context import event_facts, org_text, run_url
from hermes.entrypoints.maintenance_context import line_event
from hermes.services.report_trust import (
    ReportOrigin,
    ReportRefusedError,
    report_sha256,
    trusted_report,
)
from hermes.services.signing import sign_report

__all__ = ["checked_report", "engine_repo", "register", "write_job_outputs"]


def engine_repo(org: str | None, source: str) -> str | None:
    """Repositório do engine (quem assina): o do hermes-org.yml ou o do workflow."""
    if org is None:
        return os.environ.get("HERMES_ENGINE_REPO") or None
    return parse_contract(org, source, HermesOrgConfig).engine.repo


def write_job_outputs(report: Path, **values: str) -> None:
    """Saídas do job: o SHA-256 do relatório e o que mais o workflow precisar."""
    target = os.environ.get("GITHUB_OUTPUT")
    if not target or not report.is_file():
        return
    pairs = {"relatorio-sha256": report_sha256(report), **values}
    text = "".join(f"{name}={value}\n" for name, value in pairs.items())
    write_output(Path(target), text, append=True)


def checked_report(path: Path, facts: EventFacts) -> HermesReport:
    """Relatório produzido por outro job desta execução, conferido contra o evento."""
    origin = ReportOrigin(
        os.environ.get("HERMES_RELATORIO_SHA256", ""),
        os.environ.get("GITHUB_REPOSITORY", ""),
        facts.head_sha,
        run_url(),
    )
    return trusted_report(path, origin)


def _oidc() -> tuple[str, str] | None:
    url, token = (os.environ.get(f"ACTIONS_ID_TOKEN_REQUEST_{k}") for k in ("URL", "TOKEN"))
    return (url, token) if url and token else None


def _sign(args: argparse.Namespace) -> int:
    facts = event_facts(args)
    slug = os.environ.get("GITHUB_REPOSITORY", "local/repo")
    org = org_text(args, slug)
    line = line_event(args, facts, org) is not None
    if not delivers(facts, line):
        sys.stderr.write("✗ só push na branch padrão ou numa linha de manutenção assina\n")
        return ExitCode.BLOCKED_BY_POLICY
    try:
        report = checked_report(args.report, facts)
    except ReportRefusedError as exc:
        sys.stderr.write(f"✗ nada assinado: {exc}\n")
        return ExitCode.BLOCKED_BY_POLICY
    repo, token = engine_repo(*org), os.environ.get("GITHUB_TOKEN")
    if repo is None and report.artifacts:
        sys.stderr.write("✗ config: repositório do engine desconhecido (hermes-org.yml)\n")
        return ExitCode.CONFIG_ERROR
    auth = (os.environ.get("GITHUB_ACTOR", "hermes"), token) if token else None
    identity = SignerIdentity(repo or "", slug, facts.default_branch)
    signed = sign_report(args.repo, report, identity, CosignAccess(auth, _oidc()))
    write_output(args.report, signed.model_dump_json(by_alias=True, indent=2) + "\n")
    write_job_outputs(args.report)
    for artifact in signed.artifacts:
        state = "assinada" if artifact.signed else "sem assinatura"
        banco = " (banco)" if artifact.kind is ImageKind.MIGRATION else ""
        sys.stdout.write(f"{artifact.target}{banco}: {state}\n")
    failed = [f for f in signed.findings if f.rule_id == "SIG001"]
    sys.stdout.write("".join(f"{f.severity} {f.rule_id} {f.message}\n" for f in failed))
    return int(signed.exit_code)


def register(sub: Any) -> None:
    """Adiciona ``hermes assinar``."""
    cmd = sub.add_parser("assinar", help="assina as imagens do relatório (job com id-token)")
    cmd.set_defaults(handler=_sign)
    cmd.add_argument("--repo", type=Path, default=Path())
    cmd.add_argument("--base", help="só local: base de comparação")
    cmd.add_argument("--head", default="HEAD", help="só local")
    cmd.add_argument("--report", type=Path, default=Path("hermes-report.json"))
