"""Rollback por PR: devolve o overlay do ambiente ao digest anterior do seu histórico."""

import re
from collections.abc import Sequence
from dataclasses import dataclass

from hermes.adapters.git import GitRepo
from hermes.adapters.github_prs import PullRequests
from hermes.adapters.yaml_loader import dump_yaml, load_yaml
from hermes.domain.branding import DEFAULT_BRAND, Brand
from hermes.domain.notifications import rollback_opened
from hermes.domain.overlay_images import ImageRef, images_of
from hermes.domain.promotion import (
    OVERLAY_ROOT,
    EnvSpec,
    origin_path,
    overlay_path,
    parse_overlay_path,
    with_images,
)
from hermes.domain.quarantine import NO_QUARANTINE, Quarantine
from hermes.domain.reviewers import review_request
from hermes.domain.rollback import (
    ROLLBACK_PREFIX,
    is_rollback_commit,
    is_rollback_digest,
    previous_digest,
    rollback_branch,
)
from hermes.services.outbox import Outbox
from hermes.services.overlays import try_auto_merge
from hermes.services.pr_branch import PrSpec, ensure_pr
from hermes.services.pr_texts import rollback_body

__all__ = [
    "ALL_TARGETS",
    "RollbackRequest",
    "last_promoted",
    "open_rollback",
    "requested_rollback",
    "rollback_files",
    "rollback_problem",
    "targets_in",
    "was_rolled_back",
]


ALL_TARGETS = "*"
"""``--target '*'``: todos os targets do ambiente."""
_DIGEST = re.compile(r"^sha256:[0-9a-f]{64}$")


@dataclass(frozen=True)
class RollbackRequest:
    """O que voltar: ambiente, targets (vazio = os da última promoção ainda em vigor; ``*`` =
    todos do ambiente), motivo e commit base."""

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
    quarantine: Quarantine = NO_QUARANTINE
    digest: str | None = None
    """Digest pedido (um target só), já usado no ambiente; vazio = o último não rejeitado."""


def _image_of(repo: GitRepo, rev: str, path: str) -> ImageRef | None:
    """Imagens do overlay na revisão: a da aplicação e, se houver, a de migração (ADR 0037)."""
    parsed = parse_overlay_path(path)
    doc = load_yaml(repo.read_file(rev, path) or "", path) or {}
    return images_of(doc, parsed[0]) if parsed is not None else None


_HISTORY = 200
_NONE = ImageRef("", "")
Files = dict[str, str | None]
"""Caminho -> conteúdo; ``None`` remove o arquivo."""


def rollback_files(
    repo: GitRepo,
    head: str,
    env: str,
    targets: Sequence[str],
    quarantine: Quarantine = NO_QUARANTINE,
    digest: str | None = None,
) -> Files:
    """Overlays do ambiente com o último digest não rejeitado (ou ``digest``) e a origem daquela
    época. Sem origem daquela época, a atual (que descreve o digest que sai) é removida.
    Target sem digest para onde voltar fica de fora."""
    files: Files = {}
    for target in targets:
        path = overlay_path(target, env)
        current = _image_of(repo, head, path)
        if current is None:
            continue
        shas = repo.file_history(head, path, _HISTORY)
        images = [_image_of(repo, sha, path) or _NONE for sha in shas]
        history = [ref.digest for ref in images]
        rejected = quarantine.digests(env, target)
        wanted = [d for d in history if digest in (None, d)]
        previous = previous_digest(wanted, current.digest, rejected)
        if not previous:
            continue
        # Nome e imagem de migração daquela época. O banco não volta: a migração antiga roda
        # ``update`` num banco que já tem os changeSets dela, e o Liquibase não faz nada. Desfazer
        # o banco é um rollback-to-tag explícito, num PR de hotfix (ADR 0037, item 4).
        then = next(ref for ref in images if ref.digest == previous)
        doc = load_yaml(repo.read_file(head, path) or "", path)
        files[path] = dump_yaml(with_images(doc, then, target))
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
            (_image_of(repo, sha, path) or _NONE).digest
            for sha in repo.file_history(head, path)[1:]
        ]
        if is_rollback_digest(current.digest, older):
            return True
    return False


def last_promoted(repo: GitRepo, head: str, env: str, quarantine: Quarantine) -> list[str]:
    """Targets que a promoção mais recente ainda em vigor pôs no ambiente.

    Voltar só eles deixa o ambiente como estava antes dela; os demais não mudam nem vão para a
    quarentena. Overlay devolvido por um rollback não conta como promoção."""
    back = {r.rollback for r in quarantine.active}
    entered: dict[str, list[str]] = {}
    for target in targets_in(repo, head, env):
        commit = _entered(repo, head, overlay_path(target, env))
        if commit and commit not in back and not is_rollback_commit(repo.subject(commit)):
            entered.setdefault(commit, []).append(target)
    order = repo.changes(head, f":(glob){OVERLAY_ROOT}/*/overlays/{env}/**")
    return next((entered[c] for c in order if c in entered), [])


def _entered(repo: GitRepo, head: str, path: str) -> str | None:
    """Commit que pôs no overlay o digest de agora."""
    current = _image_of(repo, head, path)
    found: str | None = None
    for sha in repo.changes(head, path) if current is not None else ():
        if _image_of(repo, sha, path) != current:
            break
        found = sha
    return found


def requested_rollback(repo: GitRepo, head: str, req: RollbackRequest) -> list[str]:
    """Targets do pedido: os nomeados, todos (``*``) ou, sem nenhum, os da última promoção."""
    if ALL_TARGETS in req.targets:
        return targets_in(repo, head, req.env.name)
    found = list(req.targets) or last_promoted(repo, head, req.env.name, req.quarantine)
    return found or targets_in(repo, head, req.env.name)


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


def _without_previous(files: Files, targets: Sequence[str]) -> list[str]:
    moved = {p[0] for p in map(parse_overlay_path, files) if p is not None}
    stuck = [t for t in targets if t not in moved]
    return [f"⚠ {t}: sem digest anterior não rejeitado para voltar" for t in stuck]


def rollback_problem(repo: GitRepo, head: str, req: RollbackRequest) -> str | None:
    """Por que o pedido não pode ser atendido (target ou digest inválido), ou ``None``."""
    unknown = sorted(set(req.targets) - {ALL_TARGETS} - set(targets_in(repo, head, req.env.name)))
    if unknown:
        return f"target(s) sem overlay em {req.env.name}: {', '.join(unknown)}"
    if req.digest is None:
        return None
    if not _DIGEST.match(req.digest):
        return "digest inválido: use o valor completo (sha256: e 64 dígitos hexadecimais)"
    if len(req.targets) != 1 or ALL_TARGETS in req.targets:
        return "o digest é de um target: informe exatamente um em target"
    return _digest_problem(repo, head, req, req.targets[0])


def _digest_problem(repo: GitRepo, head: str, req: RollbackRequest, target: str) -> str | None:
    env, digest = req.env.name, req.digest or ""
    rejected = req.quarantine.find(env, target, digest)
    if rejected is not None:
        return f"{target}: {rejected.describe()}; libere por PR (hermes quarentena) ou use outro"
    path = overlay_path(target, env)
    current = _image_of(repo, head, path)
    if current is not None and current.digest == digest:
        return f"{target} já está neste digest em {env}"
    used = (_image_of(repo, sha, path) for sha in repo.file_history(head, path, _HISTORY))
    if digest not in {i.digest for i in used if i is not None}:
        return f"{target} nunca usou este digest em {env}: rollback só volta a digest já usado"
    return None


def open_rollback(prs: PullRequests, repo: GitRepo, req: RollbackRequest) -> list[str]:
    """Abre o PR de rollback. Ambiente automático ganha auto-merge; prod exige aprovação."""
    env, head = req.env, req.head
    targets = requested_rollback(repo, head, req)
    files = rollback_files(repo, head, env.name, targets, req.quarantine, req.digest)
    if not files:
        return [f"rollback de {env.name}: nenhum digest anterior não rejeitado no histórico"]
    stuck = _without_previous(files, targets)
    branch = rollback_branch(env.name, head)
    title = f"{ROLLBACK_PREFIX} {env.name} ({head[:7]})"
    files = {**_already_asked(prs, branch, env.name), **files}
    body = rollback_body(req.brand, env, req.reason, files)
    done = ensure_pr(prs, PrSpec(branch, head, req.base_branch, files, title, body, title))
    lines = [f"rollback: {done.line}", *stuck]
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
