"""Partes comuns dos dublês de ``PullRequests``: branch nova, sem PR anterior."""

from collections.abc import Mapping, Sequence

from hermes.adapters.github_prs import BranchPr
from hermes.domain.four_eyes import PrPeople


class PeopleFakes:
    """Quem participou: por padrão, ninguém além do autor do PR."""

    people = PrPeople()
    authors: Mapping[str, frozenset[str]] = {}

    def participants(self, number: int) -> PrPeople:
        return self.people

    def commit_people(self, shas: Sequence[str]) -> dict[str, frozenset[str]]:
        return {s: self.authors.get(s, frozenset()) for s in shas}


class BranchFakes(PeopleFakes):
    """Estado das branches: por padrão nenhuma existe."""

    open: list[tuple[int, str]]
    known: Mapping[str, BranchPr] = {}

    def pr_for_branch(self, branch: str) -> BranchPr | None:
        return self.known.get(branch)

    def branch_exists(self, branch: str) -> bool:
        return branch in self.known

    def branches_with_prefix(self, prefix: str) -> set[str]:
        return {b for b in self.known if b.startswith(prefix)}
