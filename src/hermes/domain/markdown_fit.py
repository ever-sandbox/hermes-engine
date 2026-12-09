"""Encaixa um corpo Markdown no limite do GitHub sem quebrar a formatação.

Cortar no caractere 65.000 deixa um ``<details>`` ou um bloco de código abertos e o resto do
comentário vira lixo. Aqui o corte é por bloco: o texto é dividido em blocos inteiros (um
``<details>`` com tudo o que tem dentro, um bloco de código, uma tabela, um parágrafo) e
sai primeiro o que está recolhido, do fim para o começo; depois, se ainda não couber, os
últimos blocos. Nada é cortado no meio.
"""

import re
from collections.abc import Sequence

__all__ = ["fit_blocks", "split_blocks"]

_SEP = "\n\n"
_FENCE = re.compile(r"^\s*(`{3,}|~{3,})")


def _fence_change(line: str, fence: str | None) -> str | None:
    """Novo estado do bloco de código depois de ``line`` (``None`` = fora de bloco)."""
    match = _FENCE.match(line)
    if not match:
        return fence
    mark = match.group(1)
    if fence is None:
        return mark
    closes = mark[0] == fence[0] and len(mark) >= len(fence) and not line.strip()[len(mark) :]
    return None if closes else fence


def split_blocks(text: str) -> list[str]:
    """Blocos separados por linha em branco, sem separar o que está dentro de um
    ``<details>`` ou de um bloco de código."""
    blocks: list[str] = []
    current: list[str] = []
    depth = 0
    fence: str | None = None
    for chunk in text.strip().split(_SEP):
        current.append(chunk)
        for line in chunk.splitlines():
            fence = _fence_change(line, fence)
            if fence is None and not _FENCE.match(line):
                depth += line.count("<details") - line.count("</details>")
        if fence is None and depth <= 0:
            blocks.append(_SEP.join(current))
            current, depth = [], 0
    if current:
        blocks.append(_SEP.join(current))
    return blocks


def _size(blocks: Sequence[str]) -> int:
    return sum(len(b) for b in blocks) + len(_SEP) * max(len(blocks) - 1, 0)


def _cut_lines(block: str, budget: int) -> str:
    """Último recurso (um bloco sozinho maior que o limite): corta em fim de linha e fecha o
    bloco de código que ficou aberto."""
    kept: list[str] = []
    fence: str | None = None
    used = 0
    for line in block.splitlines():
        if used + len(line) + 1 > budget - 8:
            break
        kept.append(line)
        used += len(line) + 1
        fence = _fence_change(line, fence)
    if fence is not None:
        kept.append(fence)
    return "\n".join(kept)


def fit_blocks(blocks: Sequence[str], budget: int) -> tuple[list[str], int]:
    """Os blocos que cabem em ``budget`` caracteres e quantos saíram.

    Ordem de descarte: os ``<details>`` (recolhidos: plano, versões, trechos de log), do
    último para o primeiro; depois os blocos do fim. O primeiro bloco nunca sai inteiro: se
    só ele já passa do limite, é cortado em fim de linha.
    """
    kept = [b for b in blocks if b.strip()]
    dropped = 0
    while _size(kept) > budget:
        folded = [i for i, b in enumerate(kept) if b.lstrip().startswith("<details")]
        if folded:
            del kept[folded[-1]]
        elif len(kept) > 1:
            kept.pop()
        else:
            kept = [_cut_lines(kept[0], budget)]
            return kept, dropped + 1
        dropped += 1
    return kept, dropped
