"""Leitura e escrita de overlays de ambiente e abertura dos PRs do Hermes.

Compartilhado pela promoção, pela candidata e pelo rollback: todo efeito no ambiente é um PR
numa branch ``hermes/...`` com os arquivos gerados.
"""

from collections.abc import Mapping
from dataclasses import dataclass

from hermes.adapters.github_prs import PullRequests
from hermes.adapters.worktree import Worktree
from hermes.adapters.yaml_loader import dump_yaml, load_yaml
from hermes.domain.promotion import overlay_path, parse_overlay_path, with_image_digest

__all__ = ["HermesPr", "digests_in", "open_hermes_pr", "overlay_files"]


def digests_in(tree: Worktree, env: str) -> dict[str, tuple[str, str]]:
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


def overlay_files(
    tree: Worktree, env: str, digests: Mapping[str, tuple[str, str]]
) -> dict[str, str]:
    """Overlays do ambiente reescritos com os digests (demais campos preservados)."""
    files: dict[str, str] = {}
    for target, (image, digest) in sorted(digests.items()):
        path = overlay_path(target, env)
        current = load_yaml(tree.read(path) or "", path)
        files[path] = dump_yaml(with_image_digest(current, image, digest))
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


def open_hermes_pr(prs: PullRequests, pr: HermesPr) -> list[str]:
    """Cria branch e PR, fecha os substituídos e liga o auto-merge se pedido."""
    prs.open_branch_with_files(pr.branch, pr.from_sha, pr.files, pr.commit_message or pr.title)
    number, node_id, url = prs.create(pr.branch, pr.base, pr.title, pr.body)
    closed = prs.close_open_with_prefix(pr.supersede, number, f"Substituído por #{number}.")
    if pr.automatic:
        prs.enable_auto_merge(node_id)
    return [f"PR #{number} aberto: {url}", *(f"PR #{n} fechado (substituído)" for n in closed)]
