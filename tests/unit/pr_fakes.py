"""Partes comuns dos dublês de ``PullRequests``: branch nova, sem PR anterior."""

from collections.abc import Mapping

from hermes.adapters.github_prs import BranchPr


class BranchFakes:
    """Estado das branches: por padrão nenhuma existe."""

    open: list[tuple[int, str]]
    known: Mapping[str, BranchPr] = {}

    def pr_for_branch(self, branch: str) -> BranchPr | None:
        return self.known.get(branch)

    def branch_exists(self, branch: str) -> bool:
        return branch in self.known

    def branches_with_prefix(self, prefix: str) -> set[str]:
        return {b for b in self.known if b.startswith(prefix)}
