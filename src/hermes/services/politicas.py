"""``hermes politicas auditar``: coleta o estado da org e avalia as políticas no OPA.

Nenhuma regra mora aqui (ADR 0023): o catálogo e as checagens Rego vêm de fora; o Hermes só
grava o ``estado.json``, entrega ao OPA e grava o relatório (``conformidade.json``) como veio.
"""

import json
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from hermes.adapters.github import GitHubClient
from hermes.adapters.github_org_state import collect_org_state
from hermes.adapters.worktree import write_output
from hermes.adapters.yaml_loader import load_yaml

__all__ = ["STATUSES", "Audit", "AuditResult", "OpaRunner", "audit", "summary_lines"]

OpaRunner = Callable[[Path, Path, Path], Any]
"""(regras, catálogo, estado) → valor de ``data.hermes.politicas.relatorio``."""

STATUSES = ("conforme", "parcial", "nao_conforme", "a_verificar", "nao_aplicavel")
ESTADO_FILE = "estado.json"
RELATORIO_FILE = "conformidade.json"


@dataclass(frozen=True)
class Audit:
    """O que auditar e onde gravar."""

    org: str
    catalogo: Path
    regras: Path
    saida: Path


@dataclass(frozen=True)
class AuditResult:
    """Arquivos gravados e o relatório (``None`` se só coletou)."""

    estado: Path
    relatorio: Path | None
    value: Any


def _dump(path: Path, data: Any) -> None:
    write_output(path, json.dumps(data, indent=2, ensure_ascii=False) + "\n")


def _check_inputs(request: Audit) -> None:
    if not request.regras.is_dir():
        msg = f"--regras não é um diretório: {request.regras}"
        raise FileNotFoundError(msg)
    catalog = load_yaml(request.catalogo.read_text(encoding="utf-8"), str(request.catalogo))
    if not isinstance(catalog, dict) or not isinstance(catalog.get("regras"), list):
        msg = f"{request.catalogo}: catálogo sem a lista 'regras'"
        raise ValueError(msg)


def audit(
    gh: GitHubClient, request: Audit, opa: OpaRunner | None, now: datetime | None = None
) -> AuditResult:
    """Coleta e grava o estado; com ``opa``, avalia e grava o relatório."""
    if opa is not None:
        _check_inputs(request)
    collected_at = (now or datetime.now(UTC)).strftime("%Y-%m-%dT%H:%M:%SZ")
    estado = request.saida / ESTADO_FILE
    _dump(estado, collect_org_state(gh, request.org, collected_at))
    if opa is None:
        return AuditResult(estado, None, None)
    value = opa(request.regras, request.catalogo, estado)
    if not isinstance(value, dict):
        msg = "o relatório do OPA não é um objeto: confira a versão das regras"
        raise ValueError(msg)
    relatorio = request.saida / RELATORIO_FILE
    _dump(relatorio, value)
    return AuditResult(estado, relatorio, value)


def _domains(catalog_text: str, source: str) -> dict[str, str]:
    catalog = load_yaml(catalog_text, source)
    rules = catalog.get("regras") if isinstance(catalog, dict) else None
    return {
        str(r["id"]): str(r.get("dominio"))
        for r in rules or []
        if isinstance(r, dict) and "id" in r and r.get("dominio")
    }


def _domain_of(rule_id: str, domains: dict[str, str]) -> str:
    parts = rule_id.split("-")
    return domains.get(rule_id) or (parts[1] if len(parts) > 2 else "?")


def summary_lines(report: dict[str, Any], catalog_text: str, source: str) -> list[str]:
    """Resumo curto: contagem por status e, por domínio, as regras não conformes."""
    rules = [r for r in report.get("regras") or [] if isinstance(r, dict)]
    counts = report.get("resumo") or {}
    if not counts:
        counts = {s: sum(1 for r in rules if r.get("status") == s) for s in STATUSES}
    lines = [
        f"Conformidade da org {report.get('org', '?')}: "
        + " · ".join(f"{s.replace('_', ' ')} {counts.get(s, 0)}" for s in STATUSES)
    ]
    domains = _domains(catalog_text, source)
    failing: dict[str, list[str]] = {}
    for rule in rules:
        if rule.get("status") == "nao_conforme":
            rule_id = str(rule.get("id"))
            failing.setdefault(_domain_of(rule_id, domains), []).append(rule_id)
    lines.extend(f"  {d}: {', '.join(sorted(ids))}" for d, ids in sorted(failing.items()))
    if not failing:
        lines.append("  nenhuma regra não conforme")
    return lines
