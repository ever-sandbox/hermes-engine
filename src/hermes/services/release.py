"""Liberação depois do merge em produção (ADR 0013).

Para cada alvo da candidata aceita que entrou em produção, com versão na origem do digest:
tag Git ``<alvo>/vX.Y.Z`` no commit do build, ``vX.Y.Z`` na imagem (mesmo digest) e um
GitHub Release com as notas (o CHANGELOG do alvo). Tag já existente em outro commit pula o
alvo sem gravar nada, com um aviso explicando como gerar uma versão nova. Falhas viram
linhas nas ações do relatório; produção já está no ar.
"""

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace

from hermes.adapters.git import GitRepo
from hermes.adapters.github_releases import Releases
from hermes.adapters.worktree import FileTree
from hermes.adapters.yaml_loader import load_yaml
from hermes.domain.hotfix import HotfixRecord, record_path
from hermes.domain.maintenance import latest_in_series, parse_line, parse_version
from hermes.domain.release import Candidate, candidate_path
from hermes.domain.targets import Target, discover_targets
from hermes.domain.versioning import latest_stable, release_notes, release_tag, tag_prefix
from hermes.services.overlays import origins_in
from hermes.services.release_tags import ImageTag
from hermes.services.versioning import target_paths

__all__ = ["ReleaseItem", "hotfix_release_items", "publish_release", "release_items"]

Tagger = Callable[[Sequence[ImageTag]], list[str]]
Announce = Callable[[Sequence[tuple[str, str, str]]], None]
"""Recebe (target, nome, URL) de cada Release criado: o aviso ``release`` (ADR 0024)."""


@dataclass(frozen=True)
class ReleaseItem:
    """Um alvo a liberar."""

    target: Target
    image: str
    digest: str
    version: str
    commit: str
    candidate: int
    label: str = ""
    """De onde veio a liberação, no rodapé das notas (vazio = ``Candidata <N>``)."""
    line: str = ""
    """Linha de manutenção: as notas partem da versão anterior da mesma série (ADR 0026)."""

    @property
    def tag(self) -> str:
        """Tag Git da versão (``<alvo>/vX.Y.Z`` ou ``vX.Y.Z`` na raiz)."""
        return f"{tag_prefix(self.target.id, not self.target.path)}v{self.version}"


def release_items(tree: FileTree, env: str, number: int) -> tuple[list[ReleaseItem], list[str]]:
    """Alvos da candidata ``number`` em ``env`` com versão e commit na origem; e avisos."""
    path = candidate_path(number)
    candidate = Candidate.from_doc(load_yaml(tree.read(path) or "", path) or {})
    return _items(tree, env, candidate.digests, number, "")


def hotfix_release_items(
    tree: FileTree, env: str, number: int
) -> tuple[list[ReleaseItem], list[str]]:
    """Alvos do hotfix ``number`` em ``env``, como numa candidata (ADR 0020)."""
    path = record_path(number)
    record = HotfixRecord.from_doc(load_yaml(tree.read(path) or "", path) or {})
    items, notes = _items(tree, env, record.digests, number, f"Hotfix {number}")
    if record.line:
        label = f"Hotfix {number} (linha {record.line})"
        items = [replace(i, line=record.line, label=label) for i in items]
    return items, notes


def _items(
    tree: FileTree, env: str, digests: Mapping[str, tuple[str, str]], number: int, label: str
) -> tuple[list[ReleaseItem], list[str]]:
    origins = origins_in(tree, env, digests)
    by_id = {t.id: t for t in discover_targets(tree.list_files())}
    items: list[ReleaseItem] = []
    notes: list[str] = []
    for target_id, (image, digest) in sorted(digests.items()):
        origin = origins.get(target_id)
        target = by_id.get(target_id)
        if origin is None or not origin.version or target is None:
            notes.append(f"{target_id}: sem versão na origem do digest; liberado sem tag")
            continue
        items.append(
            ReleaseItem(target, image, digest, origin.version, origin.commit, number, label)
        )
    return items, notes


def _notes(repo: GitRepo, item: ReleaseItem, units: Sequence[str]) -> str:
    prefix = tag_prefix(item.target.id, not item.target.path)
    others = [t for t in repo.tags() if t != item.tag]
    line = parse_line(item.line)
    below = parse_version(item.version)
    last = latest_in_series(others, line, below) if line else latest_stable(others, prefix)
    since = release_tag(prefix, last) if last else None
    messages = repo.messages(since, item.commit, target_paths(item.target))
    previous = f"desde `{since}`" if since else "primeira versão"
    source = item.label or f"Candidata {item.candidate}"
    footer = (
        f"\n\n---\n{source} · imagem `{item.image}@{item.digest}` · "
        f"commit `{item.commit[:7]}` · {previous}\n\n_Liberado pelo Hermes._"
    )
    return release_notes(item.target.id, units, messages) + footer


def _version_taken(item: ReleaseItem) -> str:
    """Aviso: a versão já existe (outro commit, outro digest); esta entrega fica sem release."""
    return (
        f"⚠ {item.target.id}: a versão {item.version} já existe (tag {item.tag} em outro "
        f"commit, com outro digest). Esta entrega ({item.digest[:19]}…, commit "
        f"{item.commit[:7]}) está em produção, mas sem tag nem release. Para gerar uma versão "
        "nova, use no próximo PR um título fix: (patch) ou feat: (minor); chore:, docs: e "
        "ci: não sobem a versão."
    )


def publish_release(
    releases: Releases,
    repo: GitRepo,
    tagger: Tagger,
    items: Sequence[ReleaseItem],
    units: Sequence[str],
    announce: Announce | None = None,
) -> list[str]:
    """Tag Git, etiqueta da imagem e Release de cada alvo (``units``: todos os targets)."""
    lines: list[str] = []
    ready: list[ReleaseItem] = []
    for item in items:
        outcome = releases.tag_commit(item.tag, item.commit)
        if outcome == "conflict":
            lines.append(_version_taken(item))
            continue
        ready.append(item)
        lines.append(f"tag {item.tag} {'criada' if outcome == 'created' else 'já existia'}")
    lines += tagger([ImageTag(i.target.id, i.image, i.digest, f"v{i.version}") for i in ready])
    created: list[tuple[str, str, str]] = []
    for item in ready:
        name = f"{item.target.id} v{item.version}"
        url = releases.create_release(item.tag, name, _notes(repo, item, units))
        lines.append(f"release {name}: {url}")
        created.append((item.target.id, name, url))
    if created and announce is not None:
        announce(created)
    return lines
