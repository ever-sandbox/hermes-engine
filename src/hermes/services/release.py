"""Liberação depois do merge em produção (ADR 0013).

Para cada alvo da candidata aceita que entrou em produção, com versão na origem do digest:
tag Git ``<alvo>/vX.Y.Z`` no commit do build, ``vX.Y.Z`` na imagem (mesmo digest) e um
GitHub Release com as notas (o CHANGELOG do alvo). Tag já existente em outro commit (imagem
reconstruída sem subir a versão) vira uma reconstrução: tag ``<alvo>/vX.Y.Z+build.<N>``,
etiqueta ``vX.Y.Z_build.<N>`` na imagem (OCI não aceita ``+``) e Release próprio. Falhas viram
linhas nas ações do relatório; produção já está no ar.

A reconstrução é antecipada na candidata e no PR de produção (``taken_versions``, REL003):
quem aceita e quem aprova fica sabendo antes do merge.
"""

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace

from hermes.adapters.git import GitRepo
from hermes.adapters.github import GitHubError
from hermes.adapters.github_releases import Releases
from hermes.adapters.worktree import FileTree
from hermes.adapters.yaml_loader import load_yaml
from hermes.domain.hotfix import HotfixRecord, record_path
from hermes.domain.maintenance import latest_in_series, parse_line, parse_version
from hermes.domain.release import (
    NEW_VERSION_HINT,
    Candidate,
    candidate_path,
    rebuild_slot,
    rebuild_tag,
    version_taken,
)
from hermes.domain.targets import Target, discover_targets
from hermes.domain.versioning import latest_stable, release_notes, release_tag, tag_prefix
from hermes.services.overlays import origins_in
from hermes.services.release_tags import ImageTag
from hermes.services.versioning import target_paths

__all__ = [
    "ReleaseItem",
    "TagLookup",
    "hotfix_release_items",
    "publish_release",
    "release_items",
    "tag_lookup",
    "taken_notice",
    "taken_versions",
]

Tagger = Callable[[Sequence[ImageTag]], list[str]]
Announce = Callable[[Sequence[tuple[str, str, str]]], None]
"""Recebe (target, nome, URL) de cada Release criado: o aviso ``release`` (ADR 0024)."""
TagLookup = Callable[[str], str | None]
"""Tag Git -> commit para onde ela aponta (``None`` = não existe ou não deu para ler)."""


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
    rebuild: int = 0
    """Número da reconstrução (``+build.<N>``); 0 = a liberação da versão."""

    @property
    def version_tag(self) -> str:
        """Tag Git da versão (``<alvo>/vX.Y.Z`` ou ``vX.Y.Z`` na raiz)."""
        return f"{tag_prefix(self.target.id, not self.target.path)}v{self.version}"

    @property
    def tag(self) -> str:
        """Tag Git desta liberação: a da versão ou a da reconstrução (``+build.<N>``)."""
        base = self.version_tag
        return rebuild_tag(base, self.rebuild) if self.rebuild else base

    @property
    def label_version(self) -> str:
        """Versão como aparece no Release (``X.Y.Z`` ou ``X.Y.Z+build.<N>``)."""
        return f"{self.version}+build.{self.rebuild}" if self.rebuild else self.version

    @property
    def image_tag(self) -> str:
        """Etiqueta da imagem (``vX.Y.Z`` ou ``vX.Y.Z_build.<N>``: OCI não aceita ``+``)."""
        return f"v{self.version}_build.{self.rebuild}" if self.rebuild else f"v{self.version}"

    @property
    def since_tag(self) -> str | None:
        """Ponto de partida das notas de uma reconstrução (a anterior); ``None`` = versão."""
        if not self.rebuild:
            return None
        return (
            rebuild_tag(self.version_tag, self.rebuild - 1)
            if self.rebuild > 2
            else self.version_tag
        )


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


def tag_lookup(releases: Releases) -> TagLookup:
    """Commit de cada tag pela API. Falha na leitura não impede a entrega: só não avisa."""

    def find(tag: str) -> str | None:
        try:
            return releases.tagged(tag)
        except GitHubError:
            return None

    return find


def taken_versions(
    lookup: TagLookup, tree: FileTree, env: str, digests: Mapping[str, tuple[str, str]]
) -> list[ReleaseItem]:
    """Alvos cuja versão já foi liberada em outro commit (REL003), com o número da
    reconstrução que a liberação depois de produção vai gravar (a mesma regra de
    ``publish_release``; 0 = passou do limite, vai sem tag nem Release)."""
    items, _ = _items(tree, env, digests, 0, "")
    return [
        replace(i, rebuild=rebuild_slot(i.tag, i.commit, lookup) or 0)
        for i in items
        if version_taken(lookup(i.tag), i.commit)
    ]


def taken_notice(item: ReleaseItem) -> str:
    """Aviso antes do merge: a versão já foi liberada; a entrega vira reconstrução."""
    taken = (
        f"a versão {item.version} já foi liberada com outro conteúdo (tag {item.version_tag} "
        f"em outro commit; esta imagem é do commit {item.commit[:7]})"
    )
    if not item.rebuild:
        return (
            f"{item.target.id} vai para produção sem tag nem Release: {taken}. Para gerar "
            f"versão nova, {NEW_VERSION_HINT}."
        )
    return (
        f"{item.target.id} vai para produção como reconstrução {item.label_version} (tag "
        f"{item.tag} e Release próprio): {taken}. Para gerar versão nova, {NEW_VERSION_HINT}."
    )


def _notes(repo: GitRepo, item: ReleaseItem, units: Sequence[str]) -> str:
    prefix = tag_prefix(item.target.id, not item.target.path)
    others = [t for t in repo.tags() if t != item.tag]
    line = parse_line(item.line)
    below = parse_version(item.version)
    last = latest_in_series(others, line, below) if line else latest_stable(others, prefix)
    known = item.since_tag if item.since_tag in others else None  # o clone pode não ter a tag
    since = known or (release_tag(prefix, last) if last else None)
    messages = repo.messages(since, item.commit, target_paths(item.target))
    previous = f"desde `{since}`" if since else "primeira versão"
    source = item.label or f"Candidata {item.candidate}"
    footer = (
        f"\n\n---\n{source} · imagem `{item.image}@{item.digest}` · "
        f"commit `{item.commit[:7]}` · {previous}\n\n_Liberado pelo Hermes._"
    )
    return release_notes(item.target.id, units, messages) + footer


def _version_taken(item: ReleaseItem) -> str:
    """Aviso: a versão já existe e não há reconstrução livre; esta entrega fica sem release."""
    return (
        f"⚠ {item.target.id}: a versão {item.version} já existe (tag {item.version_tag} em outro "
        f"commit, com outro digest). Esta entrega ({item.digest[:19]}…, commit "
        f"{item.commit[:7]}) está em produção, mas sem tag nem release. Para gerar uma versão "
        f"nova, {NEW_VERSION_HINT}."
    )


def _claim(releases: Releases, item: ReleaseItem) -> tuple[ReleaseItem, str]:
    """Tag da versão; se já é de outro commit, a da reconstrução livre (``conflict`` = nenhuma)."""
    outcome = releases.tag_commit(item.tag, item.commit)
    if outcome != "conflict":
        return item, outcome
    number = rebuild_slot(item.tag, item.commit, releases.tagged)
    if number is None:
        return item, "conflict"
    rebuilt = replace(item, rebuild=number)
    return rebuilt, releases.tag_commit(rebuilt.tag, rebuilt.commit)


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
    for original in items:
        item, outcome = _claim(releases, original)
        if outcome == "conflict":
            lines.append(_version_taken(original))
            continue
        ready.append(item)
        rebuilt = f" (reconstrução de {item.version_tag})" if item.rebuild else ""
        lines.append(
            f"tag {item.tag} {'criada' if outcome == 'created' else 'já existia'}{rebuilt}"
        )
    lines += tagger([ImageTag(i.target.id, i.image, i.digest, i.image_tag) for i in ready])
    created: list[tuple[str, str, str]] = []
    for item in ready:
        name = f"{item.target.id} v{item.label_version}"
        url = releases.create_release(item.tag, name, _notes(repo, item, units))
        lines.append(f"release {name}: {url}")
        created.append((item.target.id, name, url))
    if created and announce is not None:
        announce(created)
    return lines
