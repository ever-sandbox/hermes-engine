"""Rollback por PR: devolve o overlay do ambiente ao digest anterior do seu histórico."""

from collections.abc import Sequence
from dataclasses import dataclass

from hermes.adapters.git import GitRepo
from hermes.adapters.github_prs import PullRequests
from hermes.adapters.yaml_loader import dump_yaml, load_yaml
from hermes.domain.branding import DEFAULT_BRAND, Brand
from hermes.domain.notifications import rollback_opened
from hermes.domain.promotion import (
    EnvSpec,
    origin_path,
    overlay_path,
    parse_overlay_path,
    with_image_digest,
)
from hermes.domain.reviewers import review_request
from hermes.domain.rollback import (
    ROLLBACK_PREFIX,
    is_rollback_digest,
    previous_digest,
    rollback_branch,
)
from hermes.services.outbox import Outbox
from hermes.services.overlays import try_auto_merge
from hermes.services.pr_branch import PrSpec, ensure_pr
from hermes.services.pr_texts import rollback_body

__all__ = [
    "RollbackRequest",
    "open_rollback",
    "rollback_files",
    "targets_in",
    "was_rolled_back",
]


@dataclass(frozen=True)
class RollbackRequest:
    """O que voltar: ambiente, targets (vazio = todos do ambiente), motivo e commit base."""

    env: EnvSpec
    targets: Sequence[str]
    reason: str
    head: str
    base_branch: str
    brand: Brand = DEFAULT_BRAND
    outbox: Outbox | None = None
    """Avisos desta execução (Teams, ADR 0024)."""
    notice_reason: str | None = None
    """Motivo no aviso, quando ``reason`` cita targets de outros canais (ADR 0025)."""


def _image_of(repo: GitRepo, rev: str, path: str) -> tuple[str, str] | None:
    doc = load_yaml(repo.read_file(rev, path) or "", path) or {}
    images = [i for i in doc.get("images", []) if i.get("digest")]
    return (str(images[0]["name"]), str(images[0]["digest"])) if images else None


Files = dict[str, str | None]
"""Caminho -> conteúdo; ``None`` remove o arquivo."""


def rollback_files(repo: GitRepo, head: str, env: str, targets: Sequence[str]) -> Files:
    """Overlays do ambiente com o digest anterior e a origem daquela época. Sem origem
    daquela época, a atual (que descreve o digest que sai) é removida.
    Target sem histórico anterior fica de fora."""
    files: Files = {}
    for target in targets:
        path = overlay_path(target, env)
        current = _image_of(repo, head, path)
        if current is None:
            continue
        shas = repo.file_history(head, path)
        images = [_image_of(repo, sha, path) or ("", "") for sha in shas]
        history = [digest for _, digest in images]
        previous = previous_digest(history, current[1])
        if not previous:
            continue
        name = next(n for n, d in images if d == previous)  # nome da imagem daquela época
        doc = load_yaml(repo.read_file(head, path) or "", path)
        files[path] = dump_yaml(with_image_digest(doc, name, previous, target))
        origin = origin_path(target, env)
        restored = _origin_at(repo, shas, history, previous, origin)
        files[origin] = restored
        if restored is None and repo.read_file(head, origin) is None:
            del files[origin]
    return files


def _origin_at(
    repo: GitRepo, shas: Sequence[str], history: Sequence[str], digest: str, path: str
) -> str | None:
    """Arquivo de origem do commit em que o overlay apontava para ``digest``."""
    for sha, seen in zip(shas, history, strict=True):
        text = repo.read_file(sha, path) if seen == digest else None
        doc = load_yaml(text or "", path) if text else None
        if doc and doc.get("digest") == digest:
            return text
    return None


def was_rolled_back(repo: GitRepo, head: str, env: str) -> bool:
    """Algum overlay do ambiente voltou para um digest que já tinha usado antes?"""
    for target in targets_in(repo, head, env):
        path = overlay_path(target, env)
        current = _image_of(repo, head, path)
        if current is None:
            continue
        older = [
            (_image_of(repo, sha, path) or ("", ""))[1] for sha in repo.file_history(head, path)[1:]
        ]
        if is_rollback_digest(current[1], older):
            return True
    return False


def targets_in(repo: GitRepo, head: str, env: str) -> list[str]:
    """Targets que têm overlay no ambiente."""
    found = {parse_overlay_path(p) for p in repo.list_files(head)}
    return sorted(t for t, e in (x for x in found if x) if e == env)


def _already_asked(prs: PullRequests, branch: str, env: str) -> Files:
    """Overlays do rollback já aberto neste commit: pedir outro target não desfaz o primeiro."""
    found = prs.pr_for_branch(branch)
    if found is None or found.state != "open":
        return {}
    files = prs.files_at(found.number, branch)
    return {p: c for p, c in files.items() if (o := parse_overlay_path(p)) and o[1] == env}


def open_rollback(prs: PullRequests, repo: GitRepo, req: RollbackRequest) -> list[str]:
    """Abre o PR de rollback. Ambiente automático ganha auto-merge; prod exige aprovação."""
    env, head = req.env, req.head
    files = rollback_files(repo, head, env.name, req.targets or targets_in(repo, head, env.name))
    if not files:
        return [f"rollback de {env.name}: nenhum digest anterior encontrado no histórico"]
    branch = rollback_branch(env.name, head)
    title = f"{ROLLBACK_PREFIX} {env.name} ({head[:7]})"
    files = {**_already_asked(prs, branch, env.name), **files}
    body = rollback_body(req.brand, env, req.reason, files)
    done = ensure_pr(prs, PrSpec(branch, head, req.base_branch, files, title, body, title))
    lines = [f"rollback: {done.line}"]
    if done.merged:
        return lines
    number, node_id, url = done.number, done.node_id, done.url
    if req.outbox is not None:
        targets = sorted(p[0] for p in map(parse_overlay_path, files) if p is not None)
        reason = req.notice_reason or req.reason
        req.outbox.add(rollback_opened(env.name, reason, targets).with_link("Abrir PR", url))
    if env.automatic:
        lines += try_auto_merge(prs, number, node_id)
    if env.production and env.approvers:
        request = review_request(env.approvers, prs.repo.split("/")[0])
        if request:
            lines.append(prs.request_reviews(number, request.users, request.teams))
    return lines
