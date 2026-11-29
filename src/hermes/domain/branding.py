"""Identidade visual do Hermes nos PRs e comentários (Markdown do GitHub).

Todo texto que o Hermes publica no GitHub sai com o mesmo cabeçalho (ícone, "Hermes", título e
a organização), alertas no padrão do GitHub (``> [!NOTE]``) e o mesmo rodapé (versão do engine,
execução e documentação). A org e o ícone vêm do ``hermes-org.yml`` (bloco ``identidade``).
"""

from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum

__all__ = [
    "BODY_LIMIT",
    "DEFAULT_BRAND",
    "Alert",
    "Brand",
    "alert",
    "cell",
    "details",
    "document",
    "footer",
    "header",
    "table",
]

BODY_LIMIT = 65_000
"""O GitHub recusa corpo de PR/comentário acima de 65.536 caracteres."""


class Alert(StrEnum):
    """Tipos de alerta do GitHub (cor e ícone próprios)."""

    NOTE = "NOTE"
    TIP = "TIP"
    IMPORTANT = "IMPORTANT"
    WARNING = "WARNING"
    CAUTION = "CAUTION"


@dataclass(frozen=True)
class Brand:
    """Quem fala (Hermes, versão) e para quem (organização), com links úteis."""

    org: str = ""
    icon: str | None = None
    docs: str | None = None
    version: str = ""
    run_url: str | None = None


DEFAULT_BRAND = Brand()


def cell(text: str) -> str:
    """Texto seguro dentro de uma célula de tabela Markdown."""
    return " ".join(text.replace("|", "\\|").split())


def table(headers: Sequence[str], rows: Sequence[Sequence[str]]) -> str:
    """Tabela Markdown; as células já devem vir escapadas (ver ``cell``)."""
    lines = [
        "| " + " | ".join(headers) + " |",
        "|" + "|".join("---" for _ in headers) + "|",
        *("| " + " | ".join(row) + " |" for row in rows),
    ]
    return "\n".join(lines)


def alert(kind: Alert, text: str) -> str:
    """Bloco de alerta do GitHub (``> [!NOTE]``)."""
    body = "\n".join(f"> {line}" if line else ">" for line in text.strip().splitlines())
    return f"> [!{kind}]\n{body}"


def details(summary: str, body: str, *, open_: bool = False) -> str:
    """Seção recolhível."""
    flag = " open" if open_ else ""
    return f"<details{flag}>\n<summary>{summary}</summary>\n\n{body.strip()}\n\n</details>"


def _icon(brand: Brand, size: int) -> str:
    if not brand.icon:
        return ""
    return f'<img src="{brand.icon}" width="{size}" height="{size}" align="top" alt="Hermes"> '


def header(brand: Brand, title: str, kicker: str | None = None) -> str:
    """Cabeçalho: ícone, "Hermes · <título>" e, abaixo, a organização e o contexto."""
    sub = " · ".join(p for p in (f"<b>{brand.org}</b>" if brand.org else "", kicker or "") if p)
    lines = [f"<h3>{_icon(brand, 26)}Hermes · {title}</h3>"]
    if sub:
        lines.append(f"<sub>{sub}</sub>")
    return "\n".join(lines)


def footer(brand: Brand, note: str | None = None) -> str:
    """Rodapé: versão do engine, organização, execução e documentação."""
    parts = [f"Hermes {brand.version}".strip()]
    if brand.org:
        parts.append(brand.org)
    if brand.run_url:
        parts.append(f'<a href="{brand.run_url}">execução</a>')
    if brand.docs:
        parts.append(f'<a href="{brand.docs}">documentação</a>')
    if note:
        parts.append(note)
    return f"---\n<sub>{_icon(brand, 14)}{' · '.join(parts)}</sub>"


def document(
    brand: Brand,
    title: str,
    sections: Sequence[str],
    *,
    kicker: str | None = None,
    note: str | None = None,
) -> str:
    """Cabeçalho + seções + rodapé, dentro do limite de tamanho do GitHub."""
    parts = [header(brand, title, kicker), *(s.strip() for s in sections if s.strip())]
    text = "\n\n".join([*parts, footer(brand, note)]) + "\n"
    if len(text) <= BODY_LIMIT:
        return text
    cut = "\n\n_(conteúdo truncado: veja o relatório completo na execução)_\n\n"
    tail = footer(brand, note) + "\n"
    return text[: BODY_LIMIT - len(cut) - len(tail)] + cut + tail
