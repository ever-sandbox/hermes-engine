"""Caminho até produção no PR de código (Fase C): um comentário que a entrega atualiza.

A cada execução da entrega, o Hermes olha os PRs de código mais recentes da branch padrão e
atualiza o comentário dos que mudaram de etapa neste push (ou do PR que acabou de entrar). Onde
cada mudança está sai só do git: um ambiente tem a mudança quando a origem da imagem de cada
target que ela tocou é o commit dela ou um mais novo. A exceção é a implantação que o CD não
confirmou nesta execução (DPL001, ADR 0031): o git já tem a mudança, mas o ambiente não, e o
comentário mostra o ambiente com ❌ (falhou) ou ⚠️ (sem confirmação) e o próximo passo bloqueado.
Nada aqui bloqueia a entrega.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime

from hermes.adapters.git import GitError, GitRepo, GitTree
from hermes.adapters.github import GitHubError
from hermes.adapters.github_prs import PullRequests
from hermes.adapters.yaml_loader import ContractError, load_yaml
from hermes.domain.branding import Brand, cell, document, table
from hermes.domain.deployments import NotDeployed
from hermes.domain.promotion import ORIGIN_FILE, EnvSpec, parse_overlay_path, promotion_branch
from hermes.domain.release import Candidate, candidate_branch, parse_candidate_path
from hermes.domain.trail import (
    Stage,
    StageKind,
    StageState,
    blocked_text,
    code_pr_number,
    path_line,
    stages,
    waiting_text,
)
from hermes.services.content import target_hashes
from hermes.services.env_matrix import OpenFamilies
from hermes.services.overlays import digests_in, origins_in
from hermes.services.snapshot import targets_at

__all__ = [
    "TRAIL_MARKER",
    "Trail",
    "TrailReader",
    "promoted_prs",
    "refresh_trails",
    "trail_comment",
]

TRAIL_MARKER = "<!-- hermes:caminho -->"
RECENT = 30
"""Commits da branch padrão olhados a cada entrega (os PRs mais antigos já chegaram)."""
PROMOTED_LIMIT = 50
"""Commits olhados entre a origem anterior e a nova de um target (a dica cita os PRs)."""
_UNDEPLOYED = (StageState.FAILED, StageState.UNCONFIRMED)


@dataclass(frozen=True)
class Trail:
    """Onde a mudança de um PR de código está."""

    number: int
    commit: str
    versions: Mapping[str, str | None]
    """Target com imagem que o PR mudou -> versão no ambiente mais adiantado (``None``: ainda
    em nenhum)."""
    states: tuple[StageState, ...]
    waiting: str = ""
    """O que a próxima etapa espera (vazio = chegou ao fim)."""


@dataclass
class TrailReader:
    """Leituras do git com cache: a mesma revisão é lida por vários PRs."""

    repo: GitRepo
    _touched: dict[str, frozenset[str]] = field(default_factory=dict)
    _origins: dict[tuple[str, str], Mapping[str, tuple[str, str | None]]] = field(
        default_factory=dict
    )
    _candidates: dict[str, list[Candidate]] = field(default_factory=dict)

    def touched(self, commit: str) -> frozenset[str]:
        """Targets com imagem cujo conteúdo o commit mudou."""
        if commit not in self._touched:
            self._touched[commit] = self._compute_touched(commit)
        return self._touched[commit]

    def _compute_touched(self, commit: str) -> frozenset[str]:
        targets, graph, files = targets_at(self.repo, commit)
        present = set(files)
        images = [t for t in targets if t.dockerfile in present]
        ids = frozenset(t.id for t in images)
        now = target_hashes(self.repo, commit, targets, graph, ids)
        parents = self.repo.parents(commit)
        if not parents:
            return frozenset(now)
        before_targets, before_graph, _ = targets_at(self.repo, parents[0])
        before = target_hashes(self.repo, parents[0], before_targets, before_graph, ids)
        return frozenset(t for t, h in now.items() if before.get(t) != h)

    def origins(self, rev: str, env: str) -> Mapping[str, tuple[str, str | None]]:
        """Target -> (commit da origem, versão) do que está em ``env`` na revisão."""
        key = (rev, env)
        if key not in self._origins:
            tree = GitTree(self.repo, rev)
            found = origins_in(tree, env, digests_in(tree, env))
            self._origins[key] = {t: (o.commit, o.version) for t, o in found.items()}
        return self._origins[key]

    def candidates(self, rev: str) -> list[Candidate]:
        """Candidatas aceitas (manifesto na branch padrão) na revisão."""
        if rev not in self._candidates:
            tree = GitTree(self.repo, rev)
            found: list[Candidate] = []
            for path in tree.list_files():
                if parse_candidate_path(path) is None:
                    continue
                try:
                    found.append(Candidate.from_doc(load_yaml(tree.read(path) or "", path) or {}))
                except (AttributeError, ContractError, KeyError, TypeError, ValueError):
                    continue
            self._candidates[rev] = found
        return self._candidates[rev]

    def has(self, rev: str, env: str, commit: str, targets: frozenset[str]) -> bool:
        """``env`` tem, na revisão, a mudança do ``commit`` em todos os ``targets``?"""
        found = self.origins(rev, env)
        return all(t in found and self._newer(commit, found[t][0]) for t in targets)

    def _newer(self, commit: str, origin: str) -> bool:
        try:
            return self.repo.is_ancestor(commit, origin)
        except GitError:
            return False


def _reached(
    reader: TrailReader, rev: str, stage: Stage, commit: str, targets: frozenset[str]
) -> bool:
    env = stage.env
    if env is None:
        return True
    if stage.kind is StageKind.ENV:
        return reader.has(rev, env.name, commit, targets)
    source = env.promotes_from or ""
    return any(
        targets <= set(c.digests)
        and reader._newer(commit, c.commit)
        and reader.has(c.commit, source, commit, targets)
        for c in reader.candidates(rev)
    )


def _states(
    reader: TrailReader,
    rev: str,
    path: Sequence[Stage],
    change: tuple[str, frozenset[str]],
    blocked: Sequence[NotDeployed] = (),
) -> tuple[StageState, ...]:
    commit, targets = change
    done = [_reached(reader, rev, s, commit, targets) for s in path]
    # Etapa adiante já tem a mudança: as anteriores também tiveram (o caminho é em ordem).
    last = max((i for i, d in enumerate(done) if d), default=0)
    states = [StageState.DONE if i <= last else StageState.TODO for i in range(len(path))]
    if last + 1 < len(path):
        states[last + 1] = StageState.WAITING
    return _undeployed(reader, path, states, change, blocked)


def _undeployed(
    reader: TrailReader,
    path: Sequence[Stage],
    states: list[StageState],
    change: tuple[str, frozenset[str]],
    blocked: Sequence[NotDeployed],
) -> tuple[StageState, ...]:
    """Ambiente que recebeu a mudança no git, mas cuja implantação o CD não confirmou (DPL001):
    ❌/⚠️ nele e nada adiante."""
    commit, targets = change
    for item in blocked:
        index = next(
            (
                i
                for i, s in enumerate(path)
                if s.kind is StageKind.ENV and s.env is not None and s.env.name == item.env
            ),
            None,
        )
        if (
            index is None
            or states[index] is not StageState.DONE
            or not (targets & set(item.targets))
            or not reader._newer(commit, item.commit)
        ):
            continue
        states[index] = StageState.FAILED if item.failed else StageState.UNCONFIRMED
        states[index + 1 :] = [StageState.TODO] * (len(path) - index - 1)
        break
    return tuple(states)


def _versions(
    reader: TrailReader,
    rev: str,
    path: Sequence[Stage],
    states: Sequence[StageState],
    targets: frozenset[str],
) -> dict[str, str | None]:
    found: dict[str, str | None] = dict.fromkeys(sorted(targets))
    for stage, state in zip(path, states, strict=True):
        if state is StageState.DONE and stage.kind is StageKind.ENV and stage.env is not None:
            origins = reader.origins(rev, stage.env.name)
            found |= {t: origins[t][1] for t in targets if t in origins and origins[t][1]}
    return found


def _family(stage: Stage) -> str:
    env = stage.env
    if env is None:
        return ""
    if stage.kind is StageKind.CANDIDATE:
        return candidate_branch(env.name, "")
    return promotion_branch(env.name, "")


def trail_comment(brand: Brand, path: Sequence[Stage], trail: Trail, updated: str = "") -> str:
    """Comentário do caminho no PR de código (``updated``: ``dd/mm HH:MM UTC``)."""
    rows = [[f"`{t}`", cell(v or "—")] for t, v in trail.versions.items()]
    sections = [
        f"**{path_line(path, trail.states)}**",
        table(["Target", "Versão"], rows),
        f"**Próximo passo:** {trail.waiting}." if trail.waiting else "**Chegou à produção.** ✅",
    ]
    return (
        TRAIL_MARKER
        + "\n"
        + document(
            brand,
            "Caminho até produção",
            sections,
            kicker=f"commit <code>{trail.commit[:7]}</code>"
            + (f" · atualizado em {updated}" if updated else ""),
            note="atualizado pelo Hermes a cada etapa da entrega",
        )
    )


def _open_families(prs: PullRequests) -> OpenFamilies:
    """Número do PR aberto de cada família de branch (uma leitura por família e execução)."""
    cache: dict[str, int | None] = {}

    def find(prefix: str) -> int | None:
        if prefix not in cache:
            found = prs.open_prs_with_prefix(prefix)
            cache[prefix] = max((n for n, _ in found), default=None)
        return cache[prefix]

    return find


@dataclass(frozen=True)
class _Change:
    """Um PR de código: número, commit do squash e os targets com imagem que ele mudou."""

    number: int
    commit: str
    targets: frozenset[str]


def _trail(
    reader: TrailReader,
    rev: str,
    path: Sequence[Stage],
    change: _Change,
    families: OpenFamilies,
    blocked: Sequence[NotDeployed] = (),
) -> Trail:
    states = _states(reader, rev, path, (change.commit, change.targets), blocked)
    waiting = ""
    stuck = next((i for i, s in enumerate(states) if s in _UNDEPLOYED), None)
    if stuck is not None:
        following = path[stuck + 1] if stuck + 1 < len(path) else None
        waiting = blocked_text(path[stuck], following, states[stuck] is StageState.FAILED)
    elif StageState.WAITING in states:
        stage = path[states.index(StageState.WAITING)]
        waiting = waiting_text(stage, families(_family(stage)))
    versions = _versions(reader, rev, path, states, change.targets)
    return Trail(change.number, change.commit, versions, states, waiting)


def refresh_trails(
    prs: PullRequests,
    repo: GitRepo,
    tip: str,
    envs: Sequence[EnvSpec],
    brand: Brand,
    blocked: Sequence[NotDeployed] = (),
) -> list[str]:
    """Atualiza o comentário dos PRs de código que mudaram de etapa com o push ``tip``
    (``blocked``: implantações que o CD não confirmou nesta execução, DPL001)."""
    path = stages(envs)
    if len(path) < 2:
        return []
    reader = TrailReader(repo)
    families = _open_families(prs)
    lines: list[str] = []
    try:
        parents = repo.parents(tip)
        recent = repo.recent(tip, RECENT)
    except GitError:
        return []
    for commit, subject in recent:
        number = code_pr_number(subject)
        if number is None:
            continue
        try:
            targets = reader.touched(commit)
            if not targets:
                continue
            now = _states(reader, tip, path, (commit, targets), blocked)
            if (
                commit != tip
                and parents
                and now == _states(reader, parents[0], path, (commit, targets))
            ):
                continue
            change = _Change(number, commit, targets)
            trail = _trail(reader, tip, path, change, families, blocked)
            stamp = datetime.now(UTC).strftime("%d/%m %H:%M UTC")
            prs.upsert_comment(number, TRAIL_MARKER, trail_comment(brand, path, trail, stamp))
        except (GitError, GitHubError) as exc:
            lines.append(f"⚠ caminho do PR #{number} não atualizado: {exc}")
            continue
        lines.append(f"caminho do PR #{number}: {path_line(path, trail.states)}")
    return lines


def promoted_prs(repo: GitRepo, commit: str) -> tuple[int, ...]:
    """PRs de código que a promoção ``commit`` levou ao ambiente: os commits entre a origem
    anterior e a nova de cada target cujo overlay ela mudou. Vazio se não deu para saber (ou se
    nada novo entrou, como num rollback)."""
    reader = TrailReader(repo)
    try:
        parents = repo.parents(commit)
        changed = repo.commit_files(commit)
    except GitError:
        return ()
    moved = {
        parsed
        for path in changed
        if not path.endswith("/" + ORIGIN_FILE) and (parsed := parse_overlay_path(path))
    }
    found: dict[int, None] = {}
    for target, env in sorted(moved):
        try:
            new = reader.origins(commit, env).get(target)
            old = reader.origins(parents[0], env).get(target) if parents else None
            if new is None:
                continue
            span = repo.commits(old[0], new[0]) if old else (new[0],)
            for sha in span[-PROMOTED_LIMIT:]:
                if (number := code_pr_number(repo.subject(sha))) is not None:
                    found[number] = None
        except (ContractError, GitError):
            continue
    return tuple(found)
