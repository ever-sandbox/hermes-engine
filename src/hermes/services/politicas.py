"""``hermes politicas auditar``: coleta o estado da org e avalia as políticas no OPA.

Nenhuma regra mora aqui (ADR 0023): o catálogo e as checagens Rego vêm de fora; o Hermes só
grava o ``estado.json``, entrega ao OPA e grava o relatório (``conformidade.json``) como veio,
com a proveniência: com qual engine, quais regras e qual catálogo ele foi feito.
"""

import hashlib
import json
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from hermes import __version__
from hermes.adapters.git import GitError, GitRepo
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
_RULE_SUFFIXES = (".rego", ".json", ".yaml", ".yml")


@dataclass(frozen=True)
class Audit:
    """O que auditar e onde gravar."""

    org: str
    catalogo: Path
    regras: Path
    saida: Path
    historico: Path | None = None
    """Diretório local que guarda uma cópia datada de cada auditoria."""


@dataclass(frozen=True)
class AuditResult:
    """Arquivos gravados e o relatório (``None`` se só coletou)."""

    estado: Path
    relatorio: Path | None
    value: Any


def _dump(path: Path, data: Any) -> None:
    write_output(path, json.dumps(data, indent=2, ensure_ascii=False) + "\n")


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _rule_files(regras: Path) -> dict[str, Path]:
    """O que o OPA carrega de ``--regras``, por caminho relativo."""
    return {
        p.relative_to(regras).as_posix(): p
        for p in sorted(regras.rglob("*"))
        if p.is_file() and p.suffix in _RULE_SUFFIXES
    }


def _rules_sha256(regras: Path) -> str:
    """Hash das regras, igual em qualquer máquina."""
    lines = (f"{_sha256(path)}  {rel}\n" for rel, path in _rule_files(regras).items())
    return hashlib.sha256("".join(lines).encode()).hexdigest()


def _blob(path: Path) -> str:
    data = path.read_bytes()
    head = f"blob {len(data)}\0".encode()
    return hashlib.sha1(head + data, usedforsecurity=False).hexdigest()


def _rules_commit(regras: Path) -> str | None:
    """Commit das regras; ``None`` fora de um git ou com arquivo diferente do commitado."""
    repo = GitRepo(regras)
    try:
        commit = repo.resolve("HEAD")
        committed = {
            rel: blob
            for rel, blob in repo.tree_entries(commit, (".",))
            if rel.endswith(_RULE_SUFFIXES)
        }
    except GitError:
        return None
    current = {rel: _blob(path) for rel, path in _rule_files(regras).items()}
    return commit if current == committed else None


def _provenance(request: Audit, estado: Path, state: dict[str, Any]) -> dict[str, Any]:
    return {
        "engine": {"versao": __version__},
        "regras": {
            "commit": _rules_commit(request.regras),
            "sha256": _rules_sha256(request.regras),
        },
        "catalogo": {"sha256": _sha256(request.catalogo)},
        "estado": {"version": state["version"], "sha256": _sha256(estado)},
    }


def _archive(request: Audit, collected_at: str, name: str, data: Any) -> None:
    """Cópia ``<historico>/<org>/<data>-<arquivo>``; nunca troca uma que já existe."""
    if request.historico is None:
        return
    stamp = collected_at.replace(":", "").replace("-", "")
    path = request.historico / request.org / f"{stamp}-{name}"
    if path.exists():
        msg = f"histórico já tem {path}: espere um segundo e rode de novo"
        raise FileExistsError(msg)
    _dump(path, data)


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
    state = collect_org_state(gh, request.org, collected_at)
    _dump(estado, state)
    _archive(request, collected_at, ESTADO_FILE, state)
    if opa is None:
        return AuditResult(estado, None, None)
    value = opa(request.regras, request.catalogo, estado)
    if not isinstance(value, dict):
        msg = "o relatório do OPA não é um objeto: confira a versão das regras"
        raise ValueError(msg)
    report = {**value, "proveniencia": _provenance(request, estado, state)}
    relatorio = request.saida / RELATORIO_FILE
    _dump(relatorio, report)
    _archive(request, collected_at, RELATORIO_FILE, report)
    return AuditResult(estado, relatorio, report)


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


def _warnings(report: dict[str, Any]) -> list[str]:
    """Aviso de coleta incompleta, de regras antigas e até quando o relatório vale."""
    coleta = report.get("coleta")
    if not isinstance(coleta, dict):
        lines = [
            "  ⚠ estas regras não conferem se a coleta está completa: 'conforme' pode ser falso."
            " Atualize o checkout do hermes-politicas."
        ]
    elif coleta.get("completa") is not True:
        lines = [f"  ⚠ coleta incompleta: {coleta.get('motivo')}"]
    else:
        lines = []
    until = report.get("valido_ate")
    return [*lines, f"  relatório válido até {until}"] if until else lines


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
    return lines + _warnings(report)
