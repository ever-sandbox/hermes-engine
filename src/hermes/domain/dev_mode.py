"""Modo desenvolvimento: ativo só até a data de expiração e nunca por mais de 90 dias.

Ligado na org (``governanca.modo_dev``) ou no repo (``modo_dev`` no hermes.yml, ADR 0022). O
do repo só vale se a org permitir (``governanca.modo_dev_no_repo``) e até um total acumulado de
dias (``governanca.modo_dev_total_dias``), que renovar não reinicia (ADR 0030).
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, timedelta

from hermes.domain.findings import Finding, FindingClass, Severity

__all__ = [
    "MAX_DAYS",
    "TOTAL_DAYS",
    "DevDeclaration",
    "DevModeSources",
    "dev_mode_status",
    "effective_dev_mode",
    "ruleset_approvals",
    "used_days",
]

MAX_DAYS = 90
TOTAL_DAYS = 180
"""Total acumulado padrão do modo dev de um repositório."""

_ORG_FIX = "Desligue governanca.modo_dev no hermes-org.yml antes de ir para produção real."
_REPO_FIX = "Para sair do modo, apague o bloco modo_dev do hermes.yml num PR."


def dev_mode_status(
    expires: date | None, today: date, *, repo: bool = False
) -> tuple[bool, tuple[Finding, ...]]:
    """(ativo?, avisos). Expirado ou longo demais é ignorado, com aviso explicando."""
    if expires is None:
        return False, ()
    where = "modo_dev no hermes.yml" if repo else "governanca.modo_dev no hermes-org.yml"
    scope = "deste repositório " if repo else ""
    fix = _REPO_FIX if repo else _ORG_FIX
    if expires < today:
        msg = f"modo desenvolvimento {scope}expirou em {expires}; ignorado (aprovação normal vale)."
        return False, (Finding("DEV002", Severity.WARN, FindingClass.POLICY, msg, fix),)
    if (expires - today).days > MAX_DAYS:
        msg = f"modo desenvolvimento {scope}com validade acima de {MAX_DAYS} dias; ignorado."
        fix = f"Use {where}.expira até {MAX_DAYS} dias a partir de hoje."
        return False, (Finding("DEV003", Severity.WARN, FindingClass.POLICY, msg, fix),)
    msg = (
        f"MODO DESENVOLVIMENTO {scope.upper()}ATIVO até {expires}: o autor pode aprovar a "
        "própria promoção."
    )
    return True, (Finding("DEV001", Severity.WARN, FindingClass.POLICY, msg, fix),)


@dataclass(frozen=True)
class DevDeclaration:
    """Uma versão do ``hermes.yml`` na branch padrão: desde quando e até quando vai o modo dev."""

    since: date
    until: date | None


def used_days(history: Sequence[DevDeclaration], today: date) -> int:
    """Dias em que o modo dev do repositório valeu até hoje, da versão mais antiga à mais nova.

    O dia conta inteiro, mesmo ligado e desligado nele: alternar o bloco não economiza dias."""
    days: set[int] = set()
    for index, found in enumerate(history):
        if found.until is None:
            continue
        start = max(found.since, found.until - timedelta(days=MAX_DAYS))
        following = history[index + 1].since if index + 1 < len(history) else today
        end = min(following, found.until, today)
        days |= set(range(start.toordinal(), end.toordinal() + 1))
    return len(days)


@dataclass(frozen=True)
class DevModeSources:
    """Expirações declaradas (``None`` = não declarado) e se a org deixa o repo ligar o seu."""

    org: date | None = None
    repo: date | None = None
    repo_allowed: bool = False
    repo_used: int = 0
    """Dias já usados pelo repo (``used_days``)."""
    repo_limit: int = TOTAL_DAYS


def effective_dev_mode(src: DevModeSources, today: date) -> tuple[bool, tuple[Finding, ...]]:
    """O da org vale primeiro; senão, o do repo, se a org permitir (DEV004 quando não)."""
    active, findings = dev_mode_status(src.org, today)
    if active or src.repo is None:
        return active, findings
    if not src.repo_allowed:
        msg = "modo_dev do hermes.yml ignorado: a org não permite modo desenvolvimento por repo."
        fix = "Peça à plataforma governanca.modo_dev_no_repo: true, ou apague o bloco modo_dev."
        return False, (*findings, Finding("DEV004", Severity.WARN, FindingClass.POLICY, msg, fix))
    repo_active, repo_findings = dev_mode_status(src.repo, today, repo=True)
    if repo_active and src.repo_used > src.repo_limit:
        return False, (*findings, _exhausted(src))
    return repo_active, (*findings, *repo_findings)


def _exhausted(src: DevModeSources) -> Finding:
    msg = (
        f"modo desenvolvimento deste repositório já usou {src.repo_used} dias (limite acumulado: "
        f"{src.repo_limit}); ignorado. Renovar não reinicia a conta."
    )
    fix = (
        "Apague o bloco modo_dev. Só a org estende (governanca.modo_dev_total_dias ou o "
        "modo_dev dela)."
    )
    return Finding("DEV005", Severity.WARN, FindingClass.POLICY, msg, fix)


def ruleset_approvals(
    org_minimum: int, repo_until: date | None, allowed: bool, today: date, exhausted: bool = False
) -> tuple[int, date | None]:
    """Aprovações exigidas pelo ruleset do GitHub no repo (e até quando vale o modo).

    Em modo desenvolvimento do repo (permitido e válido), 0: o GitHub não deixa o autor
    aprovar o próprio PR, então só a etiqueta do Hermes não bastaria. Fora dele (ou com o total
    acumulado esgotado), o da org.
    """
    if allowed and not exhausted and dev_mode_status(repo_until, today, repo=True)[0]:
        return 0, repo_until
    return org_minimum, None
