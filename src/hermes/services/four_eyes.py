"""Quem escreveu o código que uma entrega leva à produção (ADR 0030).

O intervalo é, por target, do commit do digest que está na produção (``hermes-origem.yaml`` da
base) ao commit do digest novo. O commit novo vem da origem que a **base** registra para o digest
em qualquer ambiente e também da que o PR traz: mentir numa não esconde a outra. Sem origem, conta
tudo até a ponta da base; sem produção anterior, conta todo o histórico do target.
"""

import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from functools import cached_property, partial

from hermes.adapters.git import GitError, GitRepo, GitTree
from hermes.adapters.github_prs import PullRequests
from hermes.adapters.worktree import FileTree
from hermes.adapters.yaml_loader import ContractError, load_yaml
from hermes.domain.content_hash import (
    closure,
    in_root_target,
    in_target_content,
    is_shared_input,
    outside_targets,
)
from hermes.domain.four_eyes import EyesMode
from hermes.domain.promotion import ORIGIN_FILE, Origin, origin_path, parse_overlay_path
from hermes.domain.release import Candidate
from hermes.services.overlays import digests_in
from hermes.services.snapshot import take_snapshot

__all__ = ["CodeHistory", "Delivered", "Eyes", "delivered_digests"]

_SHA = re.compile(r"^[0-9a-f]{40}$")
Code = Mapping[str, frozenset[str]]


def _no_code() -> Code:
    return {}


@dataclass(frozen=True)
class Eyes:
    """Regra da org e o que este PR entrega (o código só é consultado se houver aprovação)."""

    mode: EyesMode = EyesMode.ESTRITO
    code: Callable[[], Code] = _no_code
    requesters: Callable[[], frozenset[str]] = frozenset
    """Quem pediu a promoção num PR anterior (a candidata que este PR leva à produção)."""


@dataclass(frozen=True)
class Delivered:
    """Digest que o PR põe num ambiente."""

    target: str
    env: str
    digest: str


def delivered_digests(
    base: FileTree, head: FileTree, changed: Iterable[str], envs: Iterable[str]
) -> list[Delivered]:
    """Digests novos dos overlays alterados nos ambientes."""
    wanted = set(envs)
    touched = {p for p in map(parse_overlay_path, changed) if p and p[1] in wanted}
    found: list[Delivered] = []
    for env in sorted({e for _, e in touched}):
        before, after = _digests(base, env), _digests(head, env)
        found += [
            Delivered(t, env, after[t])
            for t, e in sorted(touched)
            if e == env and t in after and after[t] != before.get(t)
        ]
    return found


def _digests(tree: FileTree, env: str) -> dict[str, str]:
    return {t: digest for t, (_, digest) in digests_in(tree, env).items()}


def _origin(tree: FileTree, path: str) -> Origin | None:
    try:
        doc = load_yaml(tree.read(path) or "", path)
        return Origin.from_doc(doc) if isinstance(doc, dict) else None
    except (ContractError, KeyError, TypeError, ValueError):
        return None


@dataclass(frozen=True)
class CodeHistory:
    """Histórico do código entregue, lido da base (com a origem que o PR traz)."""

    repo: GitRepo
    base: str
    head: FileTree
    mode: EyesMode = EyesMode.ESTRITO
    _people: dict[str, frozenset[str]] = field(default_factory=dict, compare=False)

    def eyes(
        self,
        prs: PullRequests,
        items: Sequence[Delivered],
        requesters: Callable[[], frozenset[str]] = frozenset,
    ) -> Eyes:
        """Regra para aprovar a entrega destes digests."""
        return Eyes(self.mode, partial(self.code, prs, tuple(items)), requesters)

    def candidate_eyes(self, prs: PullRequests, candidate: Candidate) -> Eyes:
        """Regra para aceitar uma candidata."""
        env = candidate.target
        items = [Delivered(t, env, digest) for t, (_, digest) in candidate.digests.items()]
        return self.eyes(prs, items)

    def code(self, prs: PullRequests, items: Sequence[Delivered]) -> Code:
        """Commit entregue -> quem o escreveu."""
        shas = sorted({sha for item in items for sha in self._commits(item)})
        missing = [s for s in shas if s not in self._people]
        if missing:
            self._people.update(prs.commit_people(missing))
        return {s: self._people[s] for s in shas}

    @cached_property
    def _tree(self) -> GitTree:
        return GitTree(self.repo, self.base)

    @cached_property
    def _known(self) -> dict[str, list[Origin]]:
        """Digest -> origens que a base registra (qualquer target e ambiente)."""
        known: dict[str, list[Origin]] = {}
        for path in self._tree.list_files():
            if path.endswith("/" + ORIGIN_FILE) and parse_overlay_path(path):
                origin = _origin(self._tree, path)
                if origin is not None:
                    known.setdefault(origin.digest, []).append(origin)
        return known

    def _commits(self, item: Delivered) -> set[str]:
        origins = list(self._known.get(item.digest, ()))
        proposed = _origin(self.head, origin_path(item.target, item.env))
        if proposed is not None and proposed.digest == item.digest:
            origins.append(proposed)
        targets = {o.target for o in origins} or {item.target}
        ends = {end for o in origins if (end := self._resolve(o.commit))} or {self.base}
        found: set[str] = set()
        for target in targets:
            current = _origin(self._tree, origin_path(target, item.env))
            start = self._resolve(current.commit) if current else None
            for end in ends:
                found |= self._touching(target, start, end)
        return found

    def _resolve(self, commit: str) -> str | None:
        if not _SHA.match(commit):  # o arquivo pode ter vindo do PR
            return None
        try:
            return self.repo.resolve(commit)
        except GitError:
            return None

    def _touching(self, target: str, start: str | None, end: str) -> set[str]:
        matches = self._matcher(target)
        log = self.repo.changed_by_commit(start, end)
        return {sha for sha, files in log.items() if any(map(matches, files))}

    def _matcher(self, target_id: str) -> Callable[[str], bool]:
        """Arquivo que entra na imagem do target (o mesmo alcance do hash de conteúdo)."""
        snapshot = take_snapshot(self.repo, self.base)
        by_id = {t.id: t for t in snapshot.targets}
        target = by_id.get(target_id)
        if target is None or not target.path:
            return in_root_target
        owners = frozenset(i for i in closure(target_id, snapshot.graph) if i in by_id)
        roots = tuple(by_id[i].path for i in owners)
        inside = tuple(r + "/" for r in roots)

        def matches(path: str) -> bool:
            if path.startswith(inside):
                return in_target_content(path, roots)
            return outside_targets(path, snapshot.targets) and is_shared_input(
                path, owners, snapshot.targets
            )

        return matches
