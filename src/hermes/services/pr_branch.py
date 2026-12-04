"""Branch e PR do Hermes, recuperáveis por reexecução.

Um job que morre no meio pode deixar a branch criada e vazia, parcial ou completa, com ou sem
PR. Repetir o mesmo pedido termina o que faltou, sem duplicar nada:

- PR da branch já mergeado: nada a fazer;
- branch existente: completada (ou refeita, se tiver arquivo a mais) e reaproveitada;
- branch ou PR criados por outra execução no meio desta: reaproveitados;
- PR aberto: atualizado no lugar. O que já está certo não ganha commit novo, para não derrubar
  aprovações.
"""

from collections.abc import Mapping
from dataclasses import dataclass, replace

from hermes.adapters.github import GitHubError
from hermes.adapters.github_prs import BranchPr, PullRequests
from hermes.domain.four_eyes import add_requesters, requesters_in

__all__ = ["EnsuredPr", "PrSpec", "ensure_pr"]

_CONFLICT = 422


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
    if found is not None and found.state == "open":
        # Quem pediu antes continua contando, e quem pede agora passa a contar (ADR 0030).
        before = prs.requesters(found.number)
        asked = requesters_in(spec.message) | set(prs.requested_by)
        spec = replace(spec, message=add_requesters(spec.message, before | asked))
        if asked - before:
            prs.rewrite_branch(spec.branch, spec.from_sha, spec.files, spec.message)
        else:
            _ensure_branch(prs, spec)
    else:
        _ensure_leftover_branch(prs, spec, found)
    if found is None or found.state != "open":
        try:
            number, node_id, url = prs.create(spec.branch, spec.base, spec.title, spec.body)
        except GitHubError as error:
            found = prs.pr_for_branch(spec.branch) if error.status == _CONFLICT else None
            if found is None or found.state != "open":
                raise
        else:
            return EnsuredPr(number, node_id, url, f"PR #{number} aberto: {url}")
    url = prs.update(found.number, spec.title, spec.body)
    line = f"PR #{found.number} já estava aberto: atualizado ({url})"
    return EnsuredPr(found.number, found.node_id, url, line)


def _ensure_leftover_branch(prs: PullRequests, spec: PrSpec, found: BranchPr | None) -> None:
    """Sem PR aberto, a branch pode ter sobrado (PR fechado, execução morta) já com os arquivos.
    Quem pede à mão agora precisa ficar num commit dela: sem aprovação a perder, ela é refeita,
    com quem pediu antes também (ADR 0030)."""
    before = prs.requesters(found.number) if found is not None else frozenset()
    if set(prs.requested_by) <= before or not prs.branch_exists(spec.branch):
        _ensure_branch(prs, spec)
        return
    message = add_requesters(spec.message, before | set(prs.requested_by))
    prs.rewrite_branch(spec.branch, spec.from_sha, spec.files, message)


def _ensure_branch(prs: PullRequests, spec: PrSpec) -> None:
    """Branch com os arquivos. Outra execução pode criá-la entre a consulta e a criação (422)."""
    if not prs.branch_exists(spec.branch):
        try:
            prs.open_branch_with_files(spec.branch, spec.from_sha, spec.files, spec.message)
        except GitHubError as error:
            if error.status != _CONFLICT or not prs.branch_exists(spec.branch):
                raise
        else:
            return
    prs.complete_branch(spec.branch, spec.from_sha, spec.files, spec.message)
