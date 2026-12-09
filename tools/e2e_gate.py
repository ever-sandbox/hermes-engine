"""Portão da tag: a Release só sai se o E2E passou no commit da tag (ADR 0036).

O E2E é o portão da tag, não do PR. Antes de criar a tag, dispare o workflow ``e2e`` na ``main``
(ou espere o agendado da noite) e espere verde. Este passo do workflow ``release`` procura essa
execução: sem E2E verde por disparo manual ou agendado no mesmo SHA, falha e a Release não sai.

    python -m tools.e2e_gate <sha> --repo dono/repo
"""

import argparse
import json
import subprocess  # noqa: TID251 - ferramenta do CI, fora do engine
import sys
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

__all__ = ["green_run", "main"]

WORKFLOW = "e2e.yml"
# Execuções de PR rodam no commit do PR, não no da main, e podem ter pulado o E2E (escopo).
_GATE_EVENTS = frozenset({"workflow_dispatch", "schedule"})


def green_run(runs: Iterable[Mapping[str, Any]], sha: str) -> Mapping[str, Any] | None:
    """A execução do E2E que aprova o SHA, se houver."""
    for run in runs:
        if (
            run.get("head_sha") == sha
            and run.get("event") in _GATE_EVENTS
            and run.get("conclusion") == "success"
        ):
            return run
    return None


def _runs(repo: str, sha: str) -> list[Mapping[str, Any]]:
    path = f"repos/{repo}/actions/workflows/{WORKFLOW}/runs?head_sha={sha}&per_page=100"
    command = ["gh", "api", path]
    done = subprocess.run(command, capture_output=True, text=True, check=True)  # noqa: S603
    runs: list[Mapping[str, Any]] = json.loads(done.stdout)["workflow_runs"]
    return runs


def main(argv: Sequence[str] | None = None) -> int:
    """0 se há E2E verde no SHA; 1 com a instrução de como liberar."""
    parser = argparse.ArgumentParser(prog="e2e_gate")
    parser.add_argument("sha", help="commit da tag")
    parser.add_argument("--repo", required=True, help="dono/repo")
    args = parser.parse_args(argv)
    run = green_run(_runs(args.repo, args.sha), args.sha)
    if run is None:
        sys.stderr.write(
            f"ERRO nenhum E2E verde (disparo manual ou agendado) no commit {args.sha}. "
            "Dispare Actions -> e2e -> Run workflow na main, espere verde e rode este job de "
            "novo (Re-run jobs).\n"
        )
        return 1
    sys.stdout.write(f"E2E verde no commit {args.sha}: {run.get('html_url', '')}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
