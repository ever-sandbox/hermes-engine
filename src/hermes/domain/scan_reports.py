"""Leitura do relatório estruturado (JSON) de cada scanner.

O resultado vem do relatório, não do log nem só do código de saída: o log é resumido para o dev
(uma CRITICAL no meio sumiria) e o Semgrep, por exemplo, sai com 0 quando o achado está numa linha
com ``nosemgrep``, mesmo com o comentário desligado. Relatório ilegível não é aprovação.
"""

import json
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any

from hermes.domain.levels import Gate
from hermes.domain.recipes import SECRETS_MOUNT, SOURCE_MOUNT

__all__ = ["REPORT_READERS", "ScanHit", "ScanResult", "read_report"]

_MAX_LINES = 30
_HIT = re.compile(r"^(?P<path>[^\s:]+):(?P<line>\d+): (?P<text>.+)$")


@dataclass(frozen=True)
class ScanHit:
    """Achado com arquivo e linha: vira anotação no PR (aba *Files changed*)."""

    path: str
    line: int
    text: str


@dataclass(frozen=True)
class ScanResult:
    """Achados do scanner, um por linha, e se algum é CRITICAL (nunca dispensável)."""

    lines: tuple[str, ...]
    critical: bool = False

    def summary(self) -> str:
        """Os primeiros achados; o relatório do job não vira um despejo."""
        rest = len(self.lines) - _MAX_LINES
        shown = [*self.lines[:_MAX_LINES], *([f"... e mais {rest}"] if rest > 0 else [])]
        return "\n".join(shown)

    def hits(self) -> tuple[ScanHit, ...]:
        """Todos os achados que apontam arquivo e linha, sem corte."""
        found = (_HIT.match(line) for line in self.lines)
        return tuple(ScanHit(m["path"], int(m["line"]), m["text"]) for m in found if m)


def _relative(path: str) -> str:
    """Caminho no repositório, sem o ponto de montagem do contêiner."""
    return path.removeprefix(f"{SECRETS_MOUNT}/").removeprefix(f"{SOURCE_MOUNT}/")


def _gitleaks(doc: Any) -> ScanResult:
    return ScanResult(tuple(f"{_relative(f['File'])}:{f['StartLine']}: {f['RuleID']}" for f in doc))


def _semgrep(doc: Any) -> ScanResult:
    return ScanResult(tuple(_semgrep_line(r) for r in doc["results"]))


def _semgrep_line(found: Any) -> str:
    where = f"{_relative(found['path'])}:{found['start']['line']}"
    extra = found["extra"]
    message = " ".join(str(extra.get("message", "")).split())[:160]
    return f"{where}: {found['check_id']} ({extra['severity']}): {message}"


def _trivy_vulnerabilities(doc: Any) -> ScanResult:
    found = [
        (str(v["Severity"]).upper(), v, result["Target"])
        for result in doc.get("Results") or []
        for v in result.get("Vulnerabilities") or []
    ]
    found.sort(key=lambda item: item[0] != "CRITICAL")
    lines = tuple(
        f"{severity} {v['VulnerabilityID']}: {v['PkgName']} {v.get('InstalledVersion', '?')} "
        f"(corrigida em {v.get('FixedVersion') or '?'}) em {target}"
        for severity, v, target in found
    )
    return ScanResult(lines, any(severity == "CRITICAL" for severity, _, _ in found))


REPORT_READERS: Mapping[Gate, Callable[[Any], ScanResult]] = MappingProxyType(
    {
        Gate.SECRETS: _gitleaks,
        Gate.SAST: _semgrep,
        Gate.VULNERABILITY: _trivy_vulnerabilities,
    }
)


def read_report(gate: Gate, text: str) -> ScanResult | None:
    """Achados do relatório do gate; ``None`` se ele não está no formato esperado."""
    try:
        return REPORT_READERS[gate](json.loads(text))
    except (ValueError, KeyError, TypeError, AttributeError):
        return None
