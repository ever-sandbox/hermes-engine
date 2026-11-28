"""Modo desenvolvimento: ativo só até a data de expiração e nunca por mais de 90 dias."""

from datetime import date

from hermes.domain.findings import Finding, FindingClass, Severity

__all__ = ["MAX_DAYS", "dev_mode_status"]

MAX_DAYS = 90


def dev_mode_status(expires: date | None, today: date) -> tuple[bool, tuple[Finding, ...]]:
    """(ativo?, avisos). Expirado ou longo demais é ignorado, com aviso explicando."""
    if expires is None:
        return False, ()
    fix = "Desligue governanca.modo_dev no hermes-org.yml antes de ir para produção real."
    if expires < today:
        msg = f"modo desenvolvimento expirou em {expires}; ignorado (aprovação normal vale)."
        return False, (Finding("DEV002", Severity.WARN, FindingClass.POLICY, msg, fix),)
    if (expires - today).days > MAX_DAYS:
        msg = f"modo desenvolvimento com validade acima de {MAX_DAYS} dias; ignorado."
        fix = f"Use governanca.modo_dev.expira até {MAX_DAYS} dias a partir de hoje."
        return False, (Finding("DEV003", Severity.WARN, FindingClass.POLICY, msg, fix),)
    msg = f"MODO DESENVOLVIMENTO ATIVO até {expires}: o autor pode aprovar a própria promoção."
    return True, (Finding("DEV001", Severity.WARN, FindingClass.POLICY, msg, fix),)
