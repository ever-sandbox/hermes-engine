"""Leitura e escrita de overlays de ambiente e abertura dos PRs do Hermes.

Compartilhado pela promoção, pela candidata e pelo rollback: todo efeito no ambiente é um PR
numa branch ``hermes/...`` com os arquivos gerados.
"""

from collections.abc import Mapping
from dataclasses import dataclass

from hermes.adapters.github import GitHubError
from hermes.adapters.github_prs import PullRequests
from hermes.adapters.worktree import FileTree
from hermes.adapters.yaml_loader import dump_yaml, load_yaml
from hermes.domain.branding import DEFAULT_BRAND, Brand
from hermes.domain.notifications import Notice
from hermes.domain.promotion import (
    Origin,
    origin_path,
    overlay_path,
    parse_overlay_path,
    promotion_branch,
    with_image_digest,
)
from hermes.domain.reviewers import review_request
from hermes.services.outbox import Outbox
from hermes.services.pr_branch import PrSpec, ensure_pr
from hermes.services.pr_texts import auto_merge_warning, superseded_comment

__all__ = [
    "SUPERSEDED_LABEL",
    "HermesPr",
    "digests_in",
    "open_hermes_pr",
    "open_hermes_pr_numbered",
    "origins_in",
    "overlay_files",
    "refresh_promotions",
    "try_auto_merge",
]

Origins = Mapping[str, Origin]

SUPERSEDED_LABEL = "hermes:substituido"
"""Etiqueta dos PRs que o Hermes fechou por abrir um mais novo (fechado sem ela = reprovado)."""


def digests_in(tree: FileTree, env: str) -> dict[str, tuple[str, str]]:
    """Alvo -> (imagem, digest) de cada overlay do ambiente."""
    found: dict[str, tuple[str, str]] = {}
    for path in tree.list_files():
        parsed = parse_overlay_path(path)
        if parsed is None or parsed[1] != env:
            continue
        doc = load_yaml(tree.read(path) or "", path) or {}
        for image in doc.get("images", []):
            if image.get("digest"):
                found[parsed[0]] = (str(image["name"]), str(image["digest"]))
    return found


def origins_in(
    tree: FileTree, env: str, digests: Mapping[str, tuple[str, str]]
) -> dict[str, Origin]:
    """Origens gravadas no ambiente que ainda batem com os digests (as demais ficam de fora)."""
    found: dict[str, Origin] = {}
    for target, (_, digest) in digests.items():
        path = origin_path(target, env)
        doc = load_yaml(tree.read(path) or "", path)
        if doc and doc.get("digest") == digest:
            found[target] = Origin.from_doc(doc)
    return found


def overlay_files(
    tree: FileTree,
    env: str,
    digests: Mapping[str, tuple[str, str]],
    origins: Origins | None = None,
) -> dict[str, str]:
    """Overlays do ambiente com os digests (demais campos preservados) e o arquivo de origem."""
    files: dict[str, str] = {}
    for target, (image, digest) in sorted(digests.items()):
        path = overlay_path(target, env)
        current = load_yaml(tree.read(path) or "", path)
        files[path] = dump_yaml(with_image_digest(current, image, digest, target))
        origin = (origins or {}).get(target)
        if origin is not None and origin.digest == digest:
            files[origin_path(target, env)] = dump_yaml(origin.to_doc())
    return files


@dataclass(frozen=True)
class HermesPr:
    """Um PR aberto pelo Hermes. ``supersede`` é o prefixo de branch dos PRs que ele substitui."""

    branch: str
    from_sha: str
    base: str
    files: Mapping[str, str]
    title: str
    body: str
    supersede: str
    automatic: bool = False
    commit_message: str = ""
    """Vazio usa o título (squash de PR com um commit usa a mensagem do commit)."""
    superseded_note: str = "Substituído"
    """Início do comentário nos PRs fechados por este (completado com `` por #N.``)."""
    brand: Brand = DEFAULT_BRAND
    approvers: tuple[str, ...] = ()
    """Quem aprova este PR: recebe o pedido de revisão do GitHub (pessoas e times da org)."""
    not_approvers: tuple[str, ...] = ()
    """Quem não pode aprovar (ex.: quem declarou o hotfix): não recebe o pedido."""
    notice: Notice | None = None
    """Aviso (Teams) registrado com o link do PR depois de aberto (ADR 0024)."""
    outbox: Outbox | None = None


def open_hermes_pr(prs: PullRequests, pr: HermesPr) -> list[str]:
    """Cria branch e PR, fecha os substituídos e liga o auto-merge se pedido.

    Repetir o pedido (reexecução) completa o que faltou; ver ``services/pr_branch``.
    """
    return open_hermes_pr_numbered(prs, pr)[1]


def open_hermes_pr_numbered(prs: PullRequests, pr: HermesPr) -> tuple[int | None, list[str]]:
    """Como ``open_hermes_pr``, devolvendo também o número do PR (``None``: já mergeado)."""
    message = pr.commit_message or pr.title
    spec = PrSpec(pr.branch, pr.from_sha, pr.base, pr.files, pr.title, pr.body, message)
    done = ensure_pr(prs, spec)
    if done.merged:
        return None, [done.line]
    number = done.number
    note = superseded_comment(pr.brand, f"{pr.superseded_note} por #{number}.")
    closed = prs.close_open_with_prefix(pr.supersede, number, note, SUPERSEDED_LABEL)
    warning = try_auto_merge(prs, number, done.node_id) if pr.automatic else []
    lines = [done.line, *warning, *(f"PR #{n} fechado (substituído)" for n in closed)]
    if pr.notice is not None and pr.outbox is not None:
        touched = [p[0] for p in map(parse_overlay_path, pr.files) if p is not None]
        pr.outbox.add(pr.notice.with_targets(touched).with_link("Abrir PR", done.url))
    return number, lines + _ask_reviews(prs, number, pr)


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


def refresh_promotions(prs: PullRequests, env: str, base_sha: str) -> list[str]:
    """PRs de promoção abertos para ``env`` refeitos sobre ``base_sha`` com o mesmo conteúdo.

    Depois de um rollback no ambiente, a promoção aberta (de um build mais novo) mexe nos mesmos
    overlays e fica em conflito; o GitHub não roda CI em PR com conflito e ninguém o reabriria.
    """
    lines: list[str] = []
    for number, branch in prs.open_prs_with_prefix(promotion_branch(env, "")):
        files = prs.files_at(number, branch)
        message = f"chore(hermes): promover {env} (refeito sobre o rollback)"
        prs.rebase_branch_with_files(branch, base_sha, files, message)
        lines.append(f"PR #{number} refeito sobre a main depois do rollback de {env}")
    return lines
