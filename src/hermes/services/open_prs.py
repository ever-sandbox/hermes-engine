"""Os PRs do Hermes já abertos para um destino: que targets levam e de que commit são."""

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from functools import cached_property, partial
from typing import Any

from hermes.adapters.github_prs import PullRequests
from hermes.adapters.worktree import FileTree
from hermes.adapters.yaml_loader import ContractError, load_yaml
from hermes.domain.promotion import origin_path, overlay_path, parse_overlay_path
from hermes.domain.release import Candidate, parse_acceptance_path, parse_candidate_path

__all__ = ["OpenPr", "candidate_in", "equivalent", "open_family"]

Files = Mapping[str, str | None]


def _doc(text: str | None, path: str) -> dict[str, Any]:
    try:
        doc = load_yaml(text or "", path)
    except ContractError:
        return {}
    return doc if isinstance(doc, dict) else {}


def _candidate(text: str | None, path: str) -> Candidate | None:
    try:
        return Candidate.from_doc(_doc(text, path))
    except (AttributeError, KeyError, TypeError, ValueError):
        return None


def candidate_in(files: Files) -> Candidate | None:
    """Candidata que o PR adiciona, se legível."""
    found = (_candidate(t, p) for p, t in files.items() if parse_candidate_path(p) is not None)
    return next((c for c in found if c is not None), None)


@dataclass(frozen=True)
class OpenPr:
    """PR aberto da família. O conteúdo da branch é editável: daqui saem só **nomes** de targets
    e comparações; os digests de um PR novo vêm sempre da branch padrão ou do build."""

    number: int
    branch: str
    paths: tuple[str, ...]
    read: Callable[[], Files]
    """Lê o conteúdo (uma chamada por arquivo): só quando os caminhos não bastam."""

    @cached_property
    def files(self) -> Files:
        """Arquivos do PR com o conteúdo na branch."""
        return self.read()

    @property
    def commit(self) -> str:
        """SHA curto de onde o PR nasceu."""
        return self.branch[-7:]

    @property
    def acceptance_prs(self) -> frozenset[int]:
        """PRs das candidatas cujo aceite este PR registra."""
        paths = [p for p in self.paths if parse_acceptance_path(p) is not None]
        found = (_doc(self.files.get(p), p).get("pr") for p in paths)
        return frozenset(n for n in found if isinstance(n, int))

    @property
    def targets(self) -> frozenset[str]:
        """Targets que o PR leva."""
        overlays = (parse_overlay_path(p) for p in self.paths if p.endswith("kustomization.yaml"))
        has_candidate = any(parse_candidate_path(p) is not None for p in self.paths)
        candidate = candidate_in(self.files) if has_candidate else None
        return frozenset(p[0] for p in overlays if p) | frozenset(
            candidate.digests if candidate else ()
        )


def open_family(prs: PullRequests, family: str) -> list[OpenPr]:
    """PRs abertos da família, do mais antigo para o mais novo."""
    found = sorted(prs.open_prs_with_prefix(family))
    return [
        OpenPr(n, branch, prs.changed_paths(n), partial(prs.files_at, n, branch))
        for n, branch in found
    ]


def equivalent(found: OpenPr, wanted: Files, tree: FileTree) -> bool:
    """O PR aberto já faz exatamente a mudança desejada? A origem só precisa descrever o mesmo
    digest e a candidata, o mesmo conjunto: o commit e a execução do build não mudam a entrega."""
    changed = {p: t for p, t in wanted.items() if tree.read(p) != t}
    if set(found.paths) != set(changed):
        return False
    return all(_same(p, found.files.get(p), changed[p]) for p in changed)


def _same(path: str, left: str | None, right: str | None) -> bool:
    parsed = parse_overlay_path(path)
    if parsed is not None and path == origin_path(*parsed):
        return _doc(left, path).get("digest") == _doc(right, path).get("digest")
    if parsed is not None and path == overlay_path(*parsed):
        return _doc(left, path) == _doc(right, path)
    if parse_candidate_path(path) is not None:
        one, other = _candidate(left, path), _candidate(right, path)
        return one is not None and other is not None and _frozen(one) == _frozen(other)
    return left == right


def _frozen(found: Candidate) -> tuple[object, ...]:
    return found.number, found.source, found.target, dict(found.digests), dict(found.versions)
