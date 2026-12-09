"""Liberação depois do merge em produção (ADR 0013 e 0033).

Para cada alvo da candidata aceita que entrou em produção, com versão na origem do digest:
tag Git ``<alvo>/vX.Y.Z`` no commit do build, ``vX.Y.Z`` na imagem (mesmo digest) e um
GitHub Release com as notas (o CHANGELOG do alvo). Falhas viram linhas nas ações do relatório;
produção já está no ar.

Versão é conteúdo, imagem é digest (ADR 0033). Se a tag da versão já é de outro commit, o
Hermes compara o conteúdo do target nos dois commits:

- **mesmo conteúdo** (imagem reconstruída): nada de tag, etiqueta nem Release novos. A versão
  continua a mesma; o digest novo fica registrado na origem do ambiente;
- **conteúdo diferente**: a liberação recebe a próxima versão livre (pelo menos PATCH acima da
  maior liberada), com tag, etiqueta e Release próprios;
- **sem como comparar**: vai sem tag nem Release, com aviso.

Antes disso, a **mesma imagem da última liberação** (ADR 0033): se o digest é o do Release da maior
versão já liberada do target (um revert que volta ao conteúdo anterior e reaproveita a imagem do
cache, por exemplo), não há tag, etiqueta nem Release novos, como na reconstrução.

A candidata e o PR de produção antecipam o mesmo resultado (``taken_versions``, REL003).
"""

from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from functools import partial

from hermes.adapters.git import GitError, GitRepo
from hermes.adapters.github import GitHubError
from hermes.adapters.github_releases import Releases
from hermes.adapters.worktree import FileTree
from hermes.adapters.yaml_loader import load_yaml
from hermes.domain.hotfix import HotfixRecord, record_path
from hermes.domain.maintenance import latest_in_series, parse_line, parse_version
from hermes.domain.overlay_images import ImageRef
from hermes.domain.release import (
    NEW_VERSION_HINT,
    Candidate,
    candidate_path,
    version_taken,
)
from hermes.domain.targets import Target, discover_targets
from hermes.domain.versioning import (
    Version,
    commit_level,
    content_level,
    latest_stable,
    release_notes,
    release_tag,
    tag_prefix,
)
from hermes.services.main_state import content_hashes
from hermes.services.overlays import origins_in
from hermes.services.release_tags import ImageTag
from hermes.services.versioning import target_messages

__all__ = [
    "ReleaseItem",
    "TagLookup",
    "Tags",
    "hotfix_release_items",
    "publish_release",
    "release_items",
    "same_release",
    "tag_lookup",
    "taken_notice",
    "taken_versions",
]

Tagger = Callable[[Sequence[ImageTag]], list[str]]
Announce = Callable[[Sequence[tuple[str, str, str]]], None]
"""Recebe (target, nome, URL) de cada Release criado: o aviso ``release`` (ADR 0024)."""
TagLookup = Callable[[str], str | None]
"""Tag Git -> commit para onde ela aponta (``None`` = não existe ou não deu para ler)."""
ContentLookup = Callable[[str, str], str | None]
"""(commit, target) -> hash do conteúdo do target nele (``None`` = não deu para calcular)."""
DigestLookup = Callable[[str], str | None]
"""Tag de versão -> digest da imagem do Release dela (``None`` = não deu para saber)."""

NEXT_FREE_LIMIT = 50
"""Versões tentadas acima da maior liberada antes de desistir (nunca acontece na prática)."""


def _unknown(_commit: str, _target: str) -> str | None:
    return None


def _no_digest(_tag: str) -> str | None:
    return None


def _no_tags() -> tuple[str, ...]:
    return ()


@dataclass(frozen=True)
class Tags:
    """Onde está cada tag de versão (API) e o conteúdo de cada commit (git do checkout)."""

    tagged: TagLookup
    content: ContentLookup = _unknown
    released_digest: DigestLookup = _no_digest
    listed: Callable[[], Sequence[str]] = _no_tags
    """Tags de versão do repositório (para achar a última liberação de cada target)."""

    def __call__(self, tag: str) -> str | None:
        return self.tagged(tag)

    def same_content(self, target: str, left: str, right: str) -> bool | None:
        """O target tem o mesmo conteúdo nos dois commits? ``None`` = não deu para comparar."""
        a, b = self.content(left, target), self.content(right, target)
        return None if a is None or b is None else a == b

    def same_release(self, item: "ReleaseItem") -> str:
        """Tag da última liberação do target se a imagem é a mesma (ADR 0033); vazio se não é."""
        return same_release(self.listed(), self.released_digest, item)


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
    taken_by: str = ""
    """Commit que já tem a tag desta versão (vazio = a versão está livre)."""
    same_content: bool | None = None
    """Com ``taken_by``: o conteúdo é o mesmo (reconstrução)? ``None`` = não deu para comparar."""
    replaced: str = ""
    """Versão da origem trocada pela próxima livre na liberação (vazio = a da origem)."""
    same_as: str = ""
    """Tag da última liberação com o mesmo digest (ADR 0033): sem tag nem Release novos."""

    @property
    def tag(self) -> str:
        """Tag Git da versão (``<alvo>/vX.Y.Z`` ou ``vX.Y.Z`` na raiz)."""
        return f"{tag_prefix(self.target.id, not self.target.path)}v{self.version}"

    @property
    def image_tag(self) -> str:
        """Etiqueta da imagem: ``vX.Y.Z``."""
        return f"v{self.version}"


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
    tree: FileTree, env: str, digests: Mapping[str, ImageRef], number: int, label: str
) -> tuple[list[ReleaseItem], list[str]]:
    origins = origins_in(tree, env, digests)
    by_id = {t.id: t for t in discover_targets(tree.list_files())}
    items: list[ReleaseItem] = []
    notes: list[str] = []
    for target_id, (image, digest, _) in sorted(digests.items()):
        origin = origins.get(target_id)
        target = by_id.get(target_id)
        if origin is None or not origin.version or target is None:
            notes.append(f"{target_id}: sem versão na origem do digest; liberado sem tag")
            continue
        items.append(
            ReleaseItem(target, image, digest, origin.version, origin.commit, number, label)
        )
    return items, notes


def same_release(tags: Iterable[str], digest_of: DigestLookup, item: ReleaseItem) -> str:
    """Tag da maior versão já liberada do target (fora a do próprio item) se o Release dela tem
    o mesmo digest do item. Vazio: imagem nova, ou não deu para saber."""
    prefix = tag_prefix(item.target.id, not item.target.path)
    last = latest_stable([t for t in tags if t != item.tag], prefix)
    if last is None:
        return ""
    tag = release_tag(prefix, last)
    return tag if digest_of(tag) == item.digest else ""


def _unchanged(item: ReleaseItem) -> str:
    return (
        f"{item.target.id}: mesma imagem da {item.same_as} ({item.digest[:19]}…): sem tag nem "
        f"Release novos; a versão {item.version} não é criada"
    )


def tag_lookup(releases: Releases, repo: GitRepo | None = None) -> Tags:
    """Commit de cada tag pela API e, com ``repo``, o conteúdo de cada commit. Falha na leitura
    não impede a entrega: só não avisa (ou avisa sem comparar o conteúdo)."""

    def find(tag: str) -> str | None:
        try:
            return releases.tagged(tag)
        except GitHubError:
            return None

    def digest(tag: str) -> str | None:
        try:
            return releases.released_digest(tag)
        except GitHubError:
            return None

    if repo is None:
        return Tags(find, released_digest=digest)

    def content(commit: str, target: str) -> str | None:
        return content_hashes(repo, commit, frozenset({target})).get(target)

    def listed() -> tuple[str, ...]:
        try:
            return repo.tags()
        except GitError:
            return ()

    return Tags(find, content, digest, listed)


def taken_versions(
    lookup: Tags, tree: FileTree, env: str, digests: Mapping[str, ImageRef]
) -> list[ReleaseItem]:
    """Alvos cuja versão já foi liberada em outro commit (REL003), com o resultado da
    comparação de conteúdo que a liberação depois de produção vai repetir; e os que levam a
    mesma imagem da última liberação (ADR 0033, ``same_as``)."""
    items, _ = _items(tree, env, digests, 0, "")
    found: list[ReleaseItem] = []
    for item in items:
        last = lookup.same_release(item) if isinstance(lookup, Tags) else ""
        if last:
            found.append(replace(item, same_as=last))
            continue
        holder = lookup(item.tag)
        if not version_taken(holder, item.commit) or holder is None:
            continue
        same = (
            lookup.same_content(item.target.id, holder, item.commit)
            if isinstance(lookup, Tags)
            else None
        )
        found.append(replace(item, taken_by=holder, same_content=same))
    return found


def taken_notice(item: ReleaseItem) -> str:
    """Aviso antes do merge: o que a liberação vai fazer com a versão já liberada."""
    if item.same_as:
        return (
            f"{item.target.id} vai para produção com a mesma imagem da {item.same_as}: sem tag "
            f"nem Release novos (a versão {item.version} não é criada)."
        )
    where = (
        f"a tag {item.tag} já é do commit {item.taken_by[:7]}; esta imagem é do {item.commit[:7]}"
    )
    if item.same_content:
        return (
            f"{item.target.id} vai para produção como imagem reconstruída da versão "
            f"{item.version}, com o mesmo conteúdo ({where}): sem tag nem Release novos."
        )
    if item.same_content is False:
        return (
            f"{item.target.id} leva conteúdo novo com a versão {item.version}, que já foi "
            f"liberada ({where}): na liberação ele recebe a próxima versão livre."
        )
    return (
        f"{item.target.id}: a versão {item.version} já foi liberada ({where}). Na liberação o "
        "Hermes compara o conteúdo: igual, vai sem tag nova; diferente, recebe a próxima "
        "versão livre."
    )


def _notes(repo: GitRepo, item: ReleaseItem, units: Sequence[str]) -> str:
    prefix = tag_prefix(item.target.id, not item.target.path)
    others = [t for t in repo.tags() if t != item.tag]
    line = parse_line(item.line)
    below = parse_version(item.version)
    last = latest_in_series(others, line, below) if line else latest_stable(others, prefix)
    since = release_tag(prefix, last) if last else None
    messages = target_messages(repo, since, item.commit, item.target)
    previous = f"desde `{since}`" if since else "primeira versão"
    if item.replaced:
        previous += f"; a {item.replaced} já era de outro conteúdo"
    source = item.label or f"Candidata {item.candidate}"
    footer = (
        f"\n\n---\n{source} · imagem `{item.image}@{item.digest}` · "
        f"commit `{item.commit[:7]}` · {previous}\n\n_Liberado pelo Hermes._"
    )
    return release_notes(item.target.id, units, messages) + footer


def _version_taken(item: ReleaseItem) -> str:
    """Aviso: a versão já existe e não deu para decidir; esta entrega fica sem release."""
    return (
        f"⚠ {item.target.id}: a versão {item.version} já existe (tag {item.tag} em outro "
        f"commit) e não deu para comparar o conteúdo. Esta entrega ({item.digest[:19]}…, commit "
        f"{item.commit[:7]}) está em produção, mas sem tag nem release. Para gerar uma versão "
        f"nova, {NEW_VERSION_HINT}."
    )


def _rebuilt(item: ReleaseItem) -> str:
    return (
        f"{item.target.id}: imagem reconstruída da versão {item.version} (mesmo conteúdo do "
        f"commit {item.taken_by[:7]}): sem tag nem Release novos; produção usa o digest "
        f"{item.digest[:19]}…"
    )


def _next_free(
    releases: Releases, repo: GitRepo, item: ReleaseItem, units: Sequence[str]
) -> ReleaseItem | None:
    """Próxima versão livre para um conteúdo novo: o nível dos commits desde a maior versão
    liberada, nunca menos que PATCH (ADR 0033)."""
    prefix = tag_prefix(item.target.id, not item.target.path)
    try:
        # O clone pode não ter as tags criadas pela API nesta execução: a base vem da API.
        last = latest_stable({*repo.tags(), item.tag}, prefix) or Version(0, 0, 0)
        since = releases.tagged(release_tag(prefix, last))
        messages = target_messages(repo, since, item.commit, item.target)
    except GitError:
        return None
    level = content_level([*(commit_level(m, item.target.id, units) for m in messages), "patch"])
    version = last.bump(level)
    for _ in range(NEXT_FREE_LIMIT):
        found = replace(item, version=str(version), replaced=item.version)
        if not version_taken(releases.tagged(found.tag), item.commit):
            return found
        version = version.bump("patch")
    return None


def _claim(
    releases: Releases, repo: GitRepo, item: ReleaseItem, units: Sequence[str]
) -> tuple[ReleaseItem, str]:
    """Tag da versão. Já de outro commit: reconstrução (mesmo conteúdo, ``rebuilt``), a
    próxima versão livre (conteúdo novo) ou ``conflict`` (sem como comparar)."""
    outcome = releases.tag_commit(item.tag, item.commit)
    if outcome != "conflict":
        return item, outcome
    holder = releases.tagged(item.tag)
    same = _same(repo, item, holder)
    if same:
        return replace(item, taken_by=holder or "", same_content=True), "rebuilt"
    found = _next_free(releases, repo, item, units) if same is False else None
    if found is None:
        return item, "conflict"
    return found, releases.tag_commit(found.tag, found.commit)


def _same(repo: GitRepo, item: ReleaseItem, holder: str | None) -> bool | None:
    if holder is None:
        return None
    only = frozenset({item.target.id})
    a = content_hashes(repo, holder, only).get(item.target.id)
    b = content_hashes(repo, item.commit, only).get(item.target.id)
    return None if a is None or b is None else a == b


def _digest(releases: Releases, tag: str) -> str | None:
    try:
        return releases.released_digest(tag)
    except GitHubError:
        return None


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
    try:
        tags: Sequence[str] = repo.tags()
    except GitError:
        tags = ()
    for original in items:
        same = same_release(tags, partial(_digest, releases), original)
        if same:
            lines.append(_unchanged(replace(original, same_as=same)))
            continue
        item, outcome = _claim(releases, repo, original, units)
        if outcome == "conflict":
            lines.append(_version_taken(original))
            continue
        if outcome == "rebuilt":
            lines.append(_rebuilt(item))
            continue
        ready.append(item)
        moved = f" (a {item.replaced} já era de outro conteúdo)" if item.replaced else ""
        lines.append(f"tag {item.tag} {'criada' if outcome == 'created' else 'já existia'}{moved}")
    lines += tagger([ImageTag(i.target.id, i.image, i.digest, i.image_tag) for i in ready])
    created: list[tuple[str, str, str]] = []
    for item in ready:
        name = f"{item.target.id} v{item.version}"
        url = releases.create_release(item.tag, name, _notes(repo, item, units))
        lines.append(f"release {name}: {url}")
        created.append((item.target.id, name, url))
    if created and announce is not None:
        announce(created)
    return lines
