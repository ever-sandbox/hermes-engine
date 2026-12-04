"""Partes comuns dos dublês de ``PullRequests``: branch nova, sem PR anterior."""

from collections.abc import Mapping, Sequence

from hermes.adapters.github_prs import BranchPr
from hermes.domain.four_eyes import PrPeople
from hermes.domain.hermes_branches import in_family


class PeopleFakes:
    """Quem participou: por padrão, ninguém além do autor do PR."""

    people = PrPeople()
    authors: Mapping[str, frozenset[str]] = {}

    requested_by: tuple[str, ...] = ()

    def requesters(self, number: int) -> frozenset[str]:
        return self.people.requesters

    def participants(self, number: int) -> PrPeople:
        return self.people

    def commit_people(self, shas: Sequence[str]) -> dict[str, frozenset[str]]:
        return {s: self.authors.get(s, frozenset()) for s in shas}


class BranchFakes(PeopleFakes):
    """Estado das branches: por padrão nenhuma existe."""

    open: Sequence[tuple[int, str]] = ()
    files_of: Mapping[int, Mapping[str, str | None]] = {}
    known: Mapping[str, BranchPr] = {}

    def pr_for_branch(self, branch: str) -> BranchPr | None:
        return self.known.get(branch)

    def branch_exists(self, branch: str) -> bool:
        return branch in self.known

    def open_prs_with_prefix(self, prefix: str) -> list[tuple[int, str]]:
        return [(n, b) for n, b in self.open if in_family(b, prefix)]

    def files_at(self, number: int, branch: str) -> dict[str, str | None]:
        return dict(self.files_of.get(number, {}))

    def changed_paths(self, number: int) -> tuple[str, ...]:
        return tuple(self.files_at(number, ""))

    def branches_with_prefix(self, prefix: str) -> set[str]:
        return {b for b in self.known if b.startswith(prefix)}
