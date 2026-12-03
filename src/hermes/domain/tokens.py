"""Qual token a entrega usa e qual recusa (ADR 0027).

O tipo vem do próprio token (prefixo do GitHub), nunca de uma variável que o caller controla.
Só o prefixo conta: o tamanho e o formato do resto já mudaram e podem mudar de novo.
"""

from enum import StrEnum

__all__ = ["PAT_SECRET", "TokenKind", "fallback_warning", "refusal", "token_kind"]

PAT_SECRET = "HERMES_PAT"  # noqa: S105 - nome do secret, não o valor
_INSTALLATION = "ghs_"
_PERSONAL = ("ghp_", "github_pat_", "gho_", "ghu_")


class TokenKind(StrEnum):
    """Tipo real do token."""

    INSTALLATION = "instalação de App"
    PERSONAL = "pessoal (PAT ou OAuth)"
    UNKNOWN = "desconhecido"


def token_kind(token: str) -> TokenKind:
    """Tipo do token pelo prefixo."""
    if token.startswith(_INSTALLATION) and len(token) > len(_INSTALLATION):
        return TokenKind.INSTALLATION
    if token.startswith(_PERSONAL):
        return TokenKind.PERSONAL
    return TokenKind.UNKNOWN


def refusal(token: str, actions_token: str | None, allow_pat: bool) -> str | None:
    """Motivo de recusar o token de automação, ou ``None``.

    O ``GITHUB_TOKEN`` do Actions também é ``ghs_``, mas PR aberto com ele não dispara o CI:
    é recusado sempre."""
    if actions_token and token == actions_token:
        return "o token é o GITHUB_TOKEN do Actions: PR aberto com ele não dispara o CI"
    kind = token_kind(token)
    if not allow_pat and kind is not TokenKind.INSTALLATION:
        return (
            f"token {kind}: a org só aceita token de instalação de App "
            "(governanca.permitir_pat: false)"
        )
    return None


def fallback_warning(token: str, app_outcome: str) -> str | None:
    """Aviso quando vale o PAT; ``app_outcome`` (resultado do passo da App) só muda o texto."""
    if token_kind(token) is TokenKind.INSTALLATION:
        return None
    why = (
        "a emissão do token da App falhou (veja o passo da App no log)"
        if app_outcome == "failure"
        else "a App não está configurada neste repositório"
    )
    return f"⚠ usando o PAT de reserva: {why}"
