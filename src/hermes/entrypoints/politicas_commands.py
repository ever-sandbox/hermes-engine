"""``hermes politicas auditar``: conformidade da org com as políticas (ADR 0023).

Só leitura no GitHub. Grava ``estado.json`` e, com o OPA, ``conformidade.json``. Sai com 0
mesmo com regras não conformes (é auditoria); falha de GitHub ou do OPA sai com 4.
"""

import argparse
import sys
from pathlib import Path
from typing import Any

from hermes.adapters.github import client_from_env
from hermes.adapters.opa import OpaError, run_container, run_local
from hermes.domain.findings import ExitCode
from hermes.services.politicas import Audit, OpaRunner, audit, summary_lines

__all__ = ["register"]


def _runner(args: argparse.Namespace) -> OpaRunner | None:
    if args.apenas_coletar:
        return None
    return run_local if args.opa == "local" else run_container


def _auditar(args: argparse.Namespace) -> int:
    request = Audit(args.org, args.catalogo, args.regras, args.saida, args.historico)
    try:
        result = audit(client_from_env(), request, _runner(args))
    except OpaError as exc:
        sys.stderr.write(f"✗ infraestrutura: OPA: {exc}\n")
        return ExitCode.INFRASTRUCTURE_ERROR
    sys.stdout.write(f"estado coletado: {result.estado}\n")
    if result.relatorio is None:
        return ExitCode.PASS
    catalog = args.catalogo.read_text(encoding="utf-8")
    for line in summary_lines(result.value, catalog, str(args.catalogo)):
        sys.stdout.write(line + "\n")
    sys.stdout.write(f"relatório: {result.relatorio}\n")
    return ExitCode.PASS


def register(sub: Any) -> None:
    """Adiciona ``hermes politicas`` ao parser do ``hermes``."""
    politicas = sub.add_parser("politicas", help="políticas da organização (só leitura)")
    actions = politicas.add_subparsers(dest="acao", required=True)
    auditar = actions.add_parser("auditar", help="coleta o estado da org e avalia no OPA")
    auditar.set_defaults(handler=_auditar)
    auditar.add_argument("--org", required=True, help="org do GitHub auditada")
    auditar.add_argument("--catalogo", type=Path, required=True, help="catalogo.yml")
    auditar.add_argument("--regras", type=Path, required=True, help="diretório policy/ (Rego)")
    auditar.add_argument("--saida", type=Path, required=True, help="onde gravar os JSON")
    auditar.add_argument(
        "--historico",
        type=Path,
        help="guarda também uma cópia datada em DIR/<org>/ (fora de repositório público)",
    )
    auditar.add_argument("--apenas-coletar", action="store_true", help="só grava estado.json")
    auditar.add_argument(
        "--opa",
        choices=["container", "local"],
        default="container",
        help="OPA em contêiner (imagem fixada) ou o binário opa do PATH",
    )
