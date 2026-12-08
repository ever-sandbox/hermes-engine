"""Textos do ``hermes bump``: título e corpo dos PRs (pt-BR) e as linhas do plano."""

import re
from collections.abc import Sequence
from dataclasses import dataclass

from hermes.domain.rings import HOLD_LABEL, BumpStatus, RepoBump

__all__ = [
    "BumpLinks",
    "bump_body",
    "bump_title",
    "parse_marker",
    "plan_line",
    "revert_body",
    "revert_title",
]

_MARKER = "<!-- hermes-bump de={old} para={new} -->"
_MARKER_PATTERN = re.compile(r"<!-- hermes-bump de=(?P<old>\S+) para=(?P<new>\S+) -->")


@dataclass(frozen=True)
class BumpLinks:
    """Onde ler o que mudou no engine."""

    engine: str
    release: str | None
    """URL da Release da versão nova, se houver."""

    def compare(self, old: str, new: str) -> str:
        """Diferenças entre as duas tags no GitHub."""
        return f"https://github.com/{self.engine}/compare/{old}...{new}"


def _day(row: RepoBump) -> str:
    return row.opens.strftime("%d/%m/%Y")


def plan_line(row: RepoBump) -> str:
    """Uma linha do plano: repositório, anel, de -> para e a situação."""
    when = {
        BumpStatus.DUE: f"devido desde {_day(row)}",
        BumpStatus.WAITING: f"aguardando: o anel {row.ring} recebe em {_day(row)}",
    }.get(row.status, str(row.status))
    moves = row.status in (BumpStatus.DUE, BumpStatus.WAITING)
    versions = f"{row.current} → {row.target}" if moves else (row.current or "?")
    return f"  {row.repo:<28} anel {row.ring}  {versions}  {when}"


def bump_title(old: str, new: str) -> str:
    """Título (vira a mensagem do squash): ``chore`` não muda a versão do repositório."""
    return f"chore(hermes): engine {old} → {new}"


def _files(paths: Sequence[str]) -> str:
    return "\n".join(f"- `{p}`" for p in paths)


def _changes(links: BumpLinks, old: str, new: str) -> str:
    release = f"[notas da versão {new}]({links.release}) · " if links.release else ""
    return f"{release}[o que mudou de {old} para {new}]({links.compare(old, new)})"


def bump_body(row: RepoBump, paths: Sequence[str], links: BumpLinks, automerge: bool) -> str:
    """Corpo do PR de bump."""
    old = row.current or "?"
    merge = (
        "A org ligou o auto-merge: este PR entra sozinho quando o `Hermes CI` passar."
        if automerge
        else "Com o `Hermes CI` verde, faça o merge. Vermelho: não faça o merge e avise o time "
        "do Hermes."
    )
    return f"""## Hermes {old} → {row.target}

Chegou a vez do **anel {row.ring}** deste repositório na saída em anéis do Hermes (ADR 0036).
Este PR só troca a versão do engine; nada do seu código muda.

**O que mudou no Hermes:** {_changes(links, old, row.target)}

**Arquivos:**
{_files(paths)}

**Como validar:** o `Hermes CI` deste PR já roda com a versão nova. {merge}
Algo quebrou? Abra uma issue com a etiqueta `{HOLD_LABEL}` no engine: a saída para nos
próximos anéis até a correção.

**Como voltar atrás:** reverta este PR (botão *Revert* do GitHub). Em vários repositórios de uma
vez: `hermes bump --reverter {row.target}`.

{_MARKER.format(old=old, new=row.target)}
"""


def revert_title(bad: str, back: str) -> str:
    """Título do PR que volta atrás (``revert`` passa mesmo com a main vermelha, TBD003)."""
    return f"revert(hermes): engine {bad} → {back}"


def revert_body(bad: str, back: str, paths: Sequence[str], links: BumpLinks) -> str:
    """Corpo do PR que volta atrás de um bump."""
    return f"""## Hermes de volta para {back}

A versão **{bad}** do Hermes foi retirada (`hermes bump --reverter {bad}`). Este PR devolve o
repositório para a versão anterior, a mesma de antes do PR de bump.

**O que é desfeito:** {_changes(links, back, bad)}

**Arquivos:**
{_files(paths)}

Faça o merge com o `Hermes CI` verde. A correção sai numa versão nova, que recomeça do anel 0.

{_MARKER.format(old=bad, new=back)}
"""


def parse_marker(body: str) -> tuple[str, str] | None:
    """(de, para) gravados no corpo do PR de bump."""
    found = _MARKER_PATTERN.search(body)
    return (found["old"], found["new"]) if found else None
