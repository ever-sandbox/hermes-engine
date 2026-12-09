"""Leitura e escrita de overlays de ambiente e abertura dos PRs do Hermes.

Compartilhado pela promoção, pela candidata e pelo rollback: todo efeito no ambiente é um PR
numa branch ``hermes/...`` com os arquivos gerados.
"""

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass

from hermes.adapters.github import GitHubError
from hermes.adapters.github_prs import PullRequests
from hermes.adapters.worktree import FileTree
from hermes.adapters.yaml_loader import dump_yaml, load_yaml
from hermes.contracts.report import Artifact, ImageKind
from hermes.domain.branding import DEFAULT_BRAND, Brand
from hermes.domain.notifications import Notice
from hermes.domain.overlay_images import ImageRef, images_of
from hermes.domain.promotion import (
    ImageKeys,
    Origin,
    image_keys,
    origin_path,
    overlay_path,
    parse_overlay_path,
    with_images,
)
from hermes.domain.reviewers import review_request
from hermes.services.outbox import Outbox
from hermes.services.pr_branch import EnsuredPr, PrSpec, ensure_pr
from hermes.services.pr_texts import auto_merge_warning

__all__ = [
    "SUPERSEDED_LABEL",
    "HermesPr",
    "built_refs",
    "digests_in",
    "ensure_hermes_pr",
    "env_versions",
    "finish_pr",
    "open_hermes_pr_numbered",
    "origins_in",
    "overlay_files",
    "try_auto_merge",
]

Origins = Mapping[str, Origin]

SUPERSEDED_LABEL = "hermes:substituido"
"""Etiqueta dos PRs que o Hermes fechou por abrir um mais novo (fechado sem ela = reprovado)."""


def digests_in(tree: FileTree, env: str) -> dict[str, ImageRef]:
    """Alvo -> imagem da aplicação e, se houver, a de migração (ADR 0037) de cada overlay do
    ambiente. Overlay sem imagem da aplicação com digest fica de fora."""
    found: dict[str, ImageRef] = {}
    for path in tree.list_files():
        parsed = parse_overlay_path(path)
        if parsed is None or parsed[1] != env:
            continue
        ref = images_of(load_yaml(tree.read(path) or "", path), parsed[0])
        if ref is not None:
            found[parsed[0]] = ref
    return found


def built_refs(artifacts: Iterable[Artifact]) -> dict[str, ImageRef]:
    """Alvo -> imagens publicadas por um build: a da aplicação com a de migração do mesmo target
    (ADR 0037). Imagem de migração sem a da aplicação não é promovida sozinha."""
    found = list(artifacts)
    migrations = {a.target: (a.image, a.digest) for a in found if a.kind is ImageKind.MIGRATION}
    return {
        a.target: ImageRef(a.image, a.digest, migrations.get(a.target))
        for a in found
        if a.kind is ImageKind.APP
    }


def origins_in(tree: FileTree, env: str, digests: Mapping[str, ImageRef]) -> dict[str, Origin]:
    """Origens gravadas no ambiente que ainda batem com os digests (as demais ficam de fora)."""
    found: dict[str, Origin] = {}
    for target, ref in digests.items():
        path = origin_path(target, env)
        doc = load_yaml(tree.read(path) or "", path)
        if doc and doc.get("digest") == ref.digest:
            found[target] = Origin.from_doc(doc)
    return found


def env_versions(tree: FileTree, env: str) -> dict[str, str]:
    """Target -> versão que ``env`` tem hoje (só os com origem confiável e versão)."""
    found = origins_in(tree, env, digests_in(tree, env))
    return {t: o.version for t, o in found.items() if o.version}


def overlay_files(
    tree: FileTree,
    env: str,
    digests: Mapping[str, ImageRef],
    origins: Origins | None = None,
) -> dict[str, str]:
    """Overlays do ambiente com os digests (aplicação e migração; demais campos preservados) e o
    arquivo de origem."""
    files: dict[str, str] = {}
    for target, ref in sorted(digests.items()):
        path = overlay_path(target, env)
        current = load_yaml(tree.read(path) or "", path)
        files[path] = dump_yaml(with_images(current, ref, target, _base_names(tree, target)))
        origin = (origins or {}).get(target)
        if origin is not None and origin.digest == ref.digest:
            files[origin_path(target, env)] = dump_yaml(origin.to_doc())
    return files


def _base_names(tree: FileTree, target: str) -> ImageKeys:
    """Nome que a base do target usa, pelos outros overlays dele (ADR 0039): o primeiro overlay
    de um ambiente num repositório de antes da v0.44 aponta para o nome antigo, com ``newName``."""
    docs = []
    for path in tree.list_files():
        parsed = parse_overlay_path(path)
        if parsed is not None and parsed[0] == target and path.endswith("kustomization.yaml"):
            docs.append(load_yaml(tree.read(path) or "", path))
    return image_keys(docs, target)


@dataclass(frozen=True)
class HermesPr:
    """Um PR aberto pelo Hermes."""

    branch: str
    from_sha: str
    base: str
    files: Mapping[str, str]
    title: str
    body: str
    automatic: bool = False
    commit_message: str = ""
    """Vazio usa o título (squash de PR com um commit usa a mensagem do commit)."""
    brand: Brand = DEFAULT_BRAND
    approvers: tuple[str, ...] = ()
    """Quem aprova este PR: recebe o pedido de revisão do GitHub (pessoas e times da org)."""
    not_approvers: tuple[str, ...] = ()
    """Quem não pode aprovar (ex.: quem declarou o hotfix): não recebe o pedido."""
    notice: Notice | None = None
    """Aviso (Teams) registrado com o link do PR depois de aberto (ADR 0024)."""
    outbox: Outbox | None = None


def ensure_hermes_pr(prs: PullRequests, pr: HermesPr) -> EnsuredPr:
    """Cria ou completa a branch e o PR; ver ``services/pr_branch``."""
    message = pr.commit_message or pr.title
    return ensure_pr(
        prs, PrSpec(pr.branch, pr.from_sha, pr.base, pr.files, pr.title, pr.body, message)
    )


def finish_pr(
    prs: PullRequests, pr: HermesPr, done: EnsuredPr, closed: Sequence[str] = ()
) -> list[str]:
    """Auto-merge, aviso e pedido de revisão do PR aberto (``closed`` entra entre eles no log)."""
    warning = try_auto_merge(prs, done.number, done.node_id) if pr.automatic else []
    if pr.notice is not None and pr.outbox is not None:
        touched = [p[0] for p in map(parse_overlay_path, pr.files) if p is not None]
        pr.outbox.add(pr.notice.with_targets(touched).with_link("Abrir PR", done.url))
    return [*warning, *closed, *_ask_reviews(prs, done.number, pr)]


def open_hermes_pr_numbered(prs: PullRequests, pr: HermesPr) -> tuple[int | None, list[str]]:
    """Cria branch e PR e liga o que foi pedido; devolve o número (``None``: já mergeado).

    Repetir o pedido (reexecução) completa o que faltou. Não fecha outros PRs: quem substitui usa
    ``services/replacing``.
    """
    done = ensure_hermes_pr(prs, pr)
    if done.merged:
        return None, [done.line]
    return done.number, [done.line, *finish_pr(prs, pr, done)]


def try_auto_merge(prs: PullRequests, number: int, node_id: str) -> list[str]:
    """Liga o auto-merge; se o GitHub recusar, devolve o aviso em vez de quebrar a entrega."""
    try:
        prs.enable_auto_merge(node_id)
    except GitHubError as error:
        return [auto_merge_warning(number, str(error))]
    return []


def _ask_reviews(prs: PullRequests, number: int, pr: HermesPr) -> list[str]:
    """Pede revisão aos aprovadores: é assim que eles ficam sabendo do PR (e-mail/GitHub)."""
    if not pr.approvers:
        return []
    request = review_request(pr.approvers, prs.repo.split("/")[0], pr.not_approvers)
    return [prs.request_reviews(number, request.users, request.teams)] if request else []
