"""Branch e PR do Hermes, recuperáveis por reexecução.

Um job que morre no meio pode deixar a branch criada e vazia, parcial ou completa, com ou sem
PR. Repetir o mesmo pedido termina o que faltou, sem duplicar nada:

- PR da branch já mergeado: nada a fazer;
- branch existente: completada (ou refeita, se tiver arquivo a mais) e reaproveitada;
- PR aberto: atualizado no lugar. O que já está certo não ganha commit novo, para não derrubar
  aprovações.
"""

from collections.abc import Mapping
from dataclasses import dataclass

from hermes.adapters.github_prs import PullRequests

__all__ = ["EnsuredPr", "PrSpec", "ensure_pr"]


@dataclass(frozen=True)
class PrSpec:
    """O PR desejado: branch, commit de origem, arquivos e textos."""

    branch: str
    from_sha: str
    base: str
    files: Mapping[str, str | None]
    title: str
    body: str
    message: str
    """Mensagem do commit."""


@dataclass(frozen=True)
class EnsuredPr:
    """O PR que existe agora e o que foi feito (``line``)."""

    number: int
    node_id: str
    url: str
    line: str
    merged: bool = False
    """Já tinha entrado: ninguém deve mexer em mais nada por este pedido."""


def ensure_pr(prs: PullRequests, spec: PrSpec) -> EnsuredPr:
    """Cria, completa ou reaproveita a branch e o PR."""
    found = prs.pr_for_branch(spec.branch)
    if found is not None and found.state == "merged":
        line = f"PR #{found.number} já foi mergeado ({found.url}): nada a fazer"
        return EnsuredPr(found.number, found.node_id, found.url, line, merged=True)
    if prs.branch_exists(spec.branch):
        prs.complete_branch(spec.branch, spec.from_sha, spec.files, spec.message)
    else:
        prs.open_branch_with_files(spec.branch, spec.from_sha, spec.files, spec.message)
    if found is not None and found.state == "open":
        url = prs.update(found.number, spec.title, spec.body)
        line = f"PR #{found.number} já estava aberto: atualizado ({url})"
        return EnsuredPr(found.number, found.node_id, url, line)
    number, node_id, url = prs.create(spec.branch, spec.base, spec.title, spec.body)
    return EnsuredPr(number, node_id, url, f"PR #{number} aberto: {url}")
