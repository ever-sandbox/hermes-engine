"""Níveis de segurança (wood → gold), modos de gate e a política "só endurece".

Cada nível é um superconjunto do anterior: subir de nível só acrescenta gates, nunca remove.
O repositório pode pedir mais rigor que a org, nunca menos. Pedir menos não rebaixa nada:
o piso da org vale e um achado de política (não dispensável) é emitido.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from types import MappingProxyType

from hermes.domain.findings import Finding, FindingClass, Severity

__all__ = [
    "Enforcement",
    "Gate",
    "GateMode",
    "ResolvedSecurity",
    "SecurityLevel",
    "check_name",
    "gates_for",
    "resolve_security",
]


class SecurityLevel(StrEnum):
    """Nível de exigência de segurança de um repositório, do mais leve ao mais rígido."""

    WOOD = "wood"
    BRONZE = "bronze"
    SILVER = "silver"
    GOLD = "gold"


class GateMode(StrEnum):
    """Como um gate bloqueante se comporta durante a adoção: observa, avisa ou bloqueia."""

    OBSERVE = "observe"
    WARN = "warn"
    BLOCK = "block"


class Gate(StrEnum):
    """Gates com nome agnóstico de ferramenta: o check é o contrato, a ferramenta é detalhe."""

    COMPLIANCE = "compliance"
    SECRETS = "secrets"
    SAST = "sast"
    TEST = "test"
    BUILD = "build"
    VULNERABILITY = "vulnerability"
    SIGNATURE = "signature"
    SCA = "sca"
    SBOM = "sbom"
    DAST = "dast"


class Enforcement(StrEnum):
    """O que o nível faz com um gate: não roda, roda só para informar, ou bloqueia o merge."""

    OFF = "off"
    OBSERVE = "observe"
    WARN = "warn"
    BLOCK = "block"

    @property
    def severity(self) -> "Severity":
        """Peso do achado quando o gate falha: só informa, avisa no PR ou bloqueia o merge."""
        return {
            Enforcement.BLOCK: Severity.BLOCK,
            Enforcement.WARN: Severity.WARN,
        }.get(self, Severity.INFO)


_LEVEL_RANK: Mapping[SecurityLevel, int] = MappingProxyType(
    {level: rank for rank, level in enumerate(SecurityLevel)}
)
_MODE_RANK: Mapping[GateMode, int] = MappingProxyType(
    {mode: rank for rank, mode in enumerate(GateMode)}
)

_B, _O, _X = Enforcement.BLOCK, Enforcement.OBSERVE, Enforcement.OFF

# Colunas: wood, bronze, silver, gold.
_MATRIX: Mapping[Gate, tuple[Enforcement, Enforcement, Enforcement, Enforcement]] = (
    MappingProxyType(
        {
            Gate.COMPLIANCE: (_B, _B, _B, _B),
            Gate.SECRETS: (_B, _B, _B, _B),
            Gate.SAST: (_X, _B, _B, _B),
            Gate.TEST: (_X, _B, _B, _B),
            # Imagem quebrada não pode ser implantada: o build sem publicar bloqueia em todo nível.
            Gate.BUILD: (_B, _B, _B, _B),
            Gate.VULNERABILITY: (_X, _X, _B, _B),
            Gate.SIGNATURE: (_X, _X, _B, _B),
            Gate.SCA: (_X, _O, _B, _B),
            Gate.SBOM: (_X, _O, _O, _B),
            Gate.DAST: (_X, _X, _O, _B),
        }
    )
)

# Gates que nunca saem do modo bloqueante, nem durante a adoção.
_ALWAYS_BLOCK: frozenset[Gate] = frozenset({Gate.COMPLIANCE, Gate.SECRETS})


def gates_for(level: SecurityLevel) -> Mapping[Gate, Enforcement]:
    """Matriz do nível: o que cada gate faz. Todo gate aparece, inclusive os ``off``."""
    column = _LEVEL_RANK[level]
    return MappingProxyType({gate: row[column] for gate, row in _MATRIX.items()})


def check_name(gate: Gate) -> str:
    """Nome publicado do check do gate. É contrato: rulesets e portal dependem dele."""
    return f"Hermes CI / {gate.value}"


@dataclass(frozen=True)
class ResolvedSecurity:
    """Nível e modo efetivos depois de aplicar o piso da org, e o que foi recusado."""

    level: SecurityLevel
    mode: GateMode
    findings: tuple[Finding, ...]

    def effective_gates(self) -> Mapping[Gate, Enforcement]:
        """Matriz final. Em ``warn``, o que bloquearia vira aviso; em ``observe``, só informa.
        Gates sempre-bloqueantes (compliance, secrets) seguem bloqueando em qualquer modo."""
        matrix = gates_for(self.level)
        if self.mode is GateMode.BLOCK:
            return matrix
        softened = Enforcement.WARN if self.mode is GateMode.WARN else _O
        return MappingProxyType(
            {
                gate: (_B if gate in _ALWAYS_BLOCK else softened) if enf is _B else enf
                for gate, enf in matrix.items()
            }
        )


def _weakened(field: str, requested: str, floor: str) -> Finding:
    return Finding(
        rule_id="POL001",
        severity=Severity.BLOCK,
        finding_class=FindingClass.POLICY,
        message=(
            f"seguranca.{field}={str(requested)!r} é mais fraco que o mínimo da org "
            f"({str(floor)!r})."
        ),
        fix=f"Use seguranca.{field}: {floor} ou mais rígido; o mínimo vem do hermes-org.yml.",
        location="hermes.yml",
        waivable=False,
    )


def resolve_security(
    org_level: SecurityLevel,
    org_mode: GateMode,
    repo_level: SecurityLevel,
    repo_mode: GateMode,
) -> ResolvedSecurity:
    """Aplica o "só endurece": vale o mais rígido entre org e repo, e a tentativa de afrouxar
    gera um achado de política não dispensável."""
    findings: list[Finding] = []
    level = max(org_level, repo_level, key=_LEVEL_RANK.__getitem__)
    mode = max(org_mode, repo_mode, key=_MODE_RANK.__getitem__)
    if level is not repo_level:
        findings.append(_weakened("nivel", repo_level, org_level))
    if mode is not repo_mode:
        findings.append(_weakened("modo", repo_mode, org_mode))
    return ResolvedSecurity(level=level, mode=mode, findings=tuple(findings))
