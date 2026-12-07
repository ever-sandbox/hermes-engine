"""``hermes relatorio juntar``: o relatório de todos os jobs de gate num só (ADR 0032).

Roda no job ``relatorio``, que não executa código do PR: só lê os relatórios que os jobs de gate
enviaram como artefato. O código de saída é o do relatório juntado, para o job ficar vermelho
quando algum gate reprovou.
"""

import argparse
import os
import sys
from pathlib import Path
from typing import Any

from hermes.adapters.github import GitHubError
from hermes.adapters.worktree import write_output
from hermes.contracts.report import HermesReport
from hermes.domain.findings import ExitCode
from hermes.domain.gate_jobs import parse_gate_list
from hermes.entrypoints.event_context import brand, org_text
from hermes.entrypoints.signing_commands import write_job_outputs
from hermes.services.report_markdown import report_markdown
from hermes.services.report_merge import merge_reports

__all__ = ["register"]

_PREFIX = "hermes-report-"


def _parts(folder: Path) -> dict[str, HermesReport]:
    """``hermes-report-<job>.json`` da pasta -> relatório de cada job."""
    return {
        path.stem.removeprefix(_PREFIX): HermesReport.model_validate_json(
            path.read_text(encoding="utf-8")
        )
        for path in sorted(folder.glob(f"{_PREFIX}*.json"))
    }


def _merge(args: argparse.Namespace) -> int:
    expected = parse_gate_list(os.environ.get("HERMES_GATES", ""))
    report = merge_reports(_parts(args.partes), expected)
    write_output(args.report, report.model_dump_json(by_alias=True, indent=2) + "\n")
    write_job_outputs(args.report)
    slug = os.environ.get("GITHUB_REPOSITORY", "local/repo")
    try:
        org, source = org_text(args, slug)
    except (GitHubError, OSError, ValueError):
        org, source = None, "hermes-org.yml"
    markdown = report_markdown(report, brand(org, source, slug))
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    write_output(Path(summary), markdown, append=True) if summary else sys.stdout.write(markdown)
    return int(report.exit_code) if report.exit_code else ExitCode.PASS


def register(sub: Any) -> None:
    """Adiciona ``hermes relatorio juntar``."""
    cmd = sub.add_parser("relatorio", help="relatório do Hermes").add_subparsers(
        dest="acao", required=True
    )
    merge = cmd.add_parser("juntar", help="junta os relatórios dos jobs de gate (ADR 0032)")
    merge.set_defaults(handler=_merge)
    merge.add_argument("--partes", type=Path, default=Path(), help="pasta com hermes-report-*.json")
    merge.add_argument("--report", type=Path, default=Path("hermes-report.json"))
    merge.add_argument("--repo", type=Path, default=Path())
    merge.add_argument("--org", help="caminho do hermes-org.yml")
