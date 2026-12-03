"""Governança: waivers válidos e comparação base vs. head de um PR.

Em PRs vale sempre a configuração da base (ADR 0003). O head só é comparado contra ela para
detectar tentativas de afrouxar o gate dentro do próprio PR.
"""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date

from hermes.domain.findings import Finding, FindingClass, Severity
from hermes.domain.levels import GateMode, SecurityLevel

__all__ = ["SecuritySetting", "WaiverEntry", "compare_head", "evaluate_waivers"]

WAIVERS_FILE = ".hermes/waivers.yml"
_LEVELS = list(SecurityLevel)
_MODES = list(GateMode)


@dataclass(frozen=True)
class WaiverEntry:
    """Waiver já validado pelo contrato, na forma que o domínio usa."""

    rule: str
    target: str | None
    owner: str
    created: date
    expires: date


@dataclass(frozen=True)
class SecuritySetting:
    """Nível e modo declarados num ``hermes.yml``."""

    level: SecurityLevel
    mode: GateMode


def _policy(rule_id: str, message: str, fix: str, severity: Severity = Severity.BLOCK) -> Finding:
    return Finding(
        rule_id, severity, FindingClass.POLICY, message, fix, location=WAIVERS_FILE, waivable=False
    )


def _check_waiver(
    waiver: WaiverEntry, today: date, max_days: int, never: frozenset[str]
) -> Finding | None:
    where = f"{waiver.rule}@{waiver.target or 'repo'}"
    if waiver.rule in never:
        fix = "Remova o waiver e corrija o achado."
        return _policy("WAI003", f"{where}: '{waiver.rule}' nunca pode ser dispensado.", fix)
    if waiver.created > today:
        fix = "Use em 'criado' a data de hoje (UTC) ou anterior: waiver não vale adiantado."
        return _policy("WAI004", f"{where}: 'criado' no futuro ({waiver.created}).", fix)
    # 'criado' não passa de hoje: o limite vale, portanto, também a partir de hoje.
    if (waiver.expires - waiver.created).days > max_days:
        fix = f"Reduza a validade para no máximo {max_days} dias (hermes-org.yml)."
        return _policy("WAI002", f"{where}: validade acima do máximo da org.", fix)
    if waiver.expires < today:
        fix = "Corrija o achado ou renove o waiver em um PR próprio."
        return _policy(
            "WAI001", f"{where}: waiver expirou em {waiver.expires}.", fix, Severity.WARN
        )
    return None


def evaluate_waivers(
    waivers: Iterable[WaiverEntry], today: date, max_days: int, never: Sequence[str]
) -> tuple[tuple[WaiverEntry, ...], tuple[Finding, ...]]:
    """Separa waivers ativos dos inválidos; os inválidos viram achados de política."""
    active: list[WaiverEntry] = []
    findings: list[Finding] = []
    for waiver in waivers:
        problem = _check_waiver(waiver, today, max_days, frozenset(never))
        if problem is None:
            active.append(waiver)
        else:
            findings.append(problem)
    return tuple(active), tuple(findings)


def compare_head(
    base: SecuritySetting,
    head: SecuritySetting,
    base_waivers: Iterable[WaiverEntry],
    head_waivers: Iterable[WaiverEntry],
    changed: Iterable[str],
) -> tuple[Finding, ...]:
    """Achados quando o PR tenta afrouxar a segurança ou se dar um waiver junto com o código."""
    findings: list[Finding] = []
    weaker = _LEVELS.index(head.level) < _LEVELS.index(base.level) or _MODES.index(
        head.mode
    ) < _MODES.index(base.mode)
    if weaker:
        findings.append(
            Finding(
                "GOV009",
                Severity.BLOCK,
                FindingClass.POLICY,
                "o PR afrouxa 'seguranca' no hermes.yml; vale a configuração da base.",
                "Afrouxar segurança exige aprovação da plataforma num PR separado.",
                location="hermes.yml",
                waivable=False,
            )
        )
    added = set(head_waivers) - set(base_waivers)
    others = [p for p in changed if p != WAIVERS_FILE]
    if added and others:
        msg = f"o PR adiciona {len(added)} waiver(s) junto com outras mudanças."
        findings.append(_policy("GOV008", msg, "Abra um PR só com o waivers.yml, antes do código."))
    return tuple(findings)
