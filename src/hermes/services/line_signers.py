"""Quais digests uma linha de manutenção construiu, pelos registros de hotfix (ADR 0026).

O registro só entra na base por um PR urgente que o HOT008 conferiu contra a linha; o do próprio
PR (``head``) só conta com as linhas ligadas, e o HOT008 o confere na mesma execução.
"""

from collections.abc import Mapping
from functools import partial

from hermes.adapters.git import GitRepo
from hermes.adapters.worktree import Worktree
from hermes.domain.maintenance import parse_line
from hermes.domain.overlay_images import released_digests
from hermes.services.hotfix_rules import records_in

__all__ = ["line_digests"]


def line_digests(repo: GitRepo, base: str | None, head: Worktree | None) -> Mapping[str, str]:
    """Digest -> branch da linha. Linha com nome fora do formato é ignorada."""
    records = []
    if head is not None:
        records += records_in(head.read, head.list_files())
    if base is not None:
        records += records_in(partial(repo.read_file, base), repo.list_files(base))
    return {
        digest: record.line
        for record in records
        if parse_line(record.line) is not None
        for ref in record.digests.values()
        for digest in released_digests(ref)
    }
