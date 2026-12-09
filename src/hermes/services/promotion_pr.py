"""PR de promoção comum (ambiente não produtivo): ``hermes: promover <env> (<sha7>)``, seguido
da etapa e das versões (`` · etapa 2/5 · loja-api 1.3.2 → 1.4.0``).

Usado pela cadeia automática (``services/promote``) e pela promoção sob demanda
(``services/on_demand``), para que as duas abram exatamente o mesmo PR.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field

from hermes.adapters.github_prs import PullRequests
from hermes.adapters.worktree import FileTree
from hermes.contracts.report import HermesReport, ImageKind
from hermes.domain.notifications import Notice, approval_pending, merge_pending
from hermes.domain.overlay_images import ImageRef
from hermes.domain.promotion import EnvSpec, Origin, promotion_branch
from hermes.domain.release import differing_digests
from hermes.domain.trail import StageKind
from hermes.services.candidate import ReleaseContext, no_longer_valid
from hermes.services.overlays import HermesPr, built_refs, digests_in, env_versions, overlay_files
from hermes.services.pr_texts import (
    Extras,
    ImageRow,
    left_out_rows,
    promotion_body,
    title_suffix,
    with_before,
)
from hermes.services.replacing import Plan, Replacement, open_replacing

__all__ = ["Move", "open_promotion", "report_origins"]


@dataclass(frozen=True)
class Move:
    """O que levar para ``env``: digests, de onde vieram e a origem de cada um."""

    env: EnvSpec
    digests: Mapping[str, ImageRef]  # alvo -> imagem da aplicação (e a de migração)
    origin: str
    origins: Mapping[str, Origin] = field(default_factory=dict)
    source: str = ""
    """Ambiente de onde vêm os digests (vazio = build: só os targets construídos agora)."""
    dropped: Mapping[str, str] = field(default_factory=dict)
    """Targets deste build que não vão, com o motivo."""
    pending: frozenset[str] = frozenset()
    """Build: targets que ainda não chegaram ao ambiente. Nenhum pode sumir sem motivo."""


def report_origins(report: HermesReport, digests: Mapping[str, object]) -> dict[str, Origin]:
    """Origem de cada imagem construída neste build (só dos targets em ``digests``), com a
    imagem de migração do mesmo build (ADR 0037)."""
    migrations = {
        t: ref.migration for t, ref in built_refs(report.artifacts).items() if ref.migration
    }
    return {
        a.target: Origin(
            a.target,
            a.image,
            a.digest,
            report.run.sha,
            report.run.url,
            a.signed,
            version=a.version,
            content_hash=a.content_hash,
            migration=migrations.get(a.target),
        )
        for a in report.artifacts
        if a.target in digests and a.kind is ImageKind.APP
    }


def open_promotion(prs: PullRequests, tree: FileTree, ctx: ReleaseContext, move: Move) -> list[str]:
    """Abre o PR (auto-merge se o ambiente é automático); ambiente congelado é pulado."""
    if move.env.name in ctx.paused:
        return [f"ambiente {move.env.name} congelado (entrega.pausar): promoção não aberta"]
    ask = Replacement(
        family=promotion_branch(move.env.name, ""),
        make=lambda sha, extra: _plan(tree, ctx, move, sha, extra),
        tree=tree,
        sha=ctx.head_sha,
        state=ctx.state,
        from_source=bool(move.source),
        strict=move.env.production,
        brand=ctx.brand,
    )
    return open_replacing(prs, ask)[1]


def _plan(tree: FileTree, ctx: ReleaseContext, move: Move, sha: str, extra: frozenset[str]) -> Plan:
    env = move.env
    changes = differing_digests(ctx.wanted(move.digests, extra), digests_in(tree, env.name))
    rejected = ctx.rejected(env, changes, move.origins, source=bool(move.source))
    changes = {t: d for t, d in changes.items() if t not in rejected}
    missing = extra - set(changes)
    valid = (
        no_longer_valid(missing, tree, move.source, env.name)
        if move.source
        else _out_of_build(missing, move)
    )
    left = {**valid, **move.dropped, **rejected}
    lost = sorted(missing - set(left))
    if lost:
        why = f"{env.name}: este build não trouxe {', '.join(lost)}, que o PR aberto leva"
        return Plan(None, left_out=left, why_not=f"{why}; nada substituído", blocked=True)
    if not changes:
        why = f"nada a promover: {env.name} já tem os mesmos digests"
        if not move.source:
            why = f"imagens iguais às de {env.name} (cache de conteúdo): nada a promover"
        if rejected:
            why = f"nada a promover em {env.name}: o que difere está em quarentena ou em rollback"
        return Plan(None, left_out=left, why_not=why)
    rows = _rows(move, changes, left, env_versions(tree, env.name))
    pr = HermesPr(
        branch=promotion_branch(env.name, sha),
        from_sha=ctx.from_sha,
        base=ctx.base_branch,
        files=overlay_files(tree, env.name, changes, move.origins),
        title=f"hermes: promover {env.name} ({sha[:7]})"
        + title_suffix(ctx.path, StageKind.ENV, env.name, rows),
        body=_body(move, ctx, rows, sha),
        automatic=env.automatic,
        approvers=env.approvers if env.production else (),
        commit_message=f"chore(hermes): promover {env.name}",
        brand=ctx.brand,
        notice=None if env.automatic else _pending(move, changes),
        outbox=ctx.outbox,
    )
    return Plan(pr, frozenset(changes), left)


def _out_of_build(missing: frozenset[str], move: Move) -> dict[str, str]:
    """Targets do PR substituído que o build não leva porque não precisam mais ir."""
    done = f"a main já tem em {move.env.name} o mesmo conteúdo, ou o target não existe mais"
    return {t: done for t in missing - move.pending}


def _rows(
    move: Move,
    changes: Mapping[str, ImageRef],
    left_out: Mapping[str, str],
    before: Mapping[str, str],
) -> list[ImageRow]:
    rows = [
        ImageRow(t, ref.image, ref.digest, o.version if (o := move.origins.get(t)) else None)
        for t, ref in changes.items()
    ]
    return with_before(rows, before) + left_out_rows(left_out)


def _body(move: Move, ctx: ReleaseContext, rows: Sequence[ImageRow], sha: str) -> str:
    extras = Extras(requested=ctx.requested, path=ctx.path)
    return promotion_body(ctx.brand, move.env, move.origin, sha, rows, extras)


def _pending(move: Move, changes: Mapping[str, ImageRef]) -> Notice:
    """Promoção que espera alguém: aprovação de produção ou o merge manual do ambiente."""
    title = f"promover {move.env.name}"
    if not move.env.production:
        return merge_pending(move.env.name, title, tuple(changes))
    kind = "Promoção para produção"
    return approval_pending(move.env.name, title, move.env.approvers, kind, tuple(changes))
