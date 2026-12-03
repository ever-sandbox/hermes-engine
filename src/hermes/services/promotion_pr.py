"""PR de promoção comum (ambiente não produtivo): ``hermes: promover <env> (<sha7>)``.

Usado pela cadeia automática (``services/promote``) e pela promoção sob demanda
(``services/on_demand``), para que as duas abram exatamente o mesmo PR.
"""

from collections.abc import Mapping
from dataclasses import dataclass, field

from hermes.adapters.github_prs import PullRequests
from hermes.adapters.worktree import Worktree
from hermes.contracts.report import HermesReport
from hermes.domain.notifications import Notice, approval_pending
from hermes.domain.promotion import EnvSpec, Origin, promotion_branch
from hermes.domain.release import differing_digests
from hermes.services.candidate import ReleaseContext
from hermes.services.overlays import HermesPr, digests_in, open_hermes_pr, overlay_files
from hermes.services.pr_texts import ImageRow, promotion_body

__all__ = ["Move", "open_promotion", "report_origins"]


@dataclass(frozen=True)
class Move:
    """O que levar para ``env``: digests, de onde vieram e a origem de cada um."""

    env: EnvSpec
    digests: dict[str, tuple[str, str]]  # alvo -> (imagem, digest)
    origin: str
    origins: dict[str, Origin] = field(default_factory=dict)


def report_origins(report: HermesReport, digests: Mapping[str, object]) -> dict[str, Origin]:
    """Origem de cada imagem construída neste build (só dos targets em ``digests``)."""
    return {
        a.target: Origin(
            a.target,
            a.image,
            a.digest,
            report.run.sha,
            report.run.url,
            a.signed,
            version=a.version,
        )
        for a in report.artifacts
        if a.target in digests
    }


def _body(move: Move, ctx: ReleaseContext) -> str:
    rows = [
        ImageRow(t, image, digest, o.version if (o := move.origins.get(t)) else None)
        for t, (image, digest) in move.digests.items()
    ]
    return promotion_body(ctx.brand, move.env, move.origin, ctx.head_sha, rows, ctx.requested)


def open_promotion(prs: PullRequests, tree: Worktree, ctx: ReleaseContext, move: Move) -> list[str]:
    """Abre o PR (auto-merge se o ambiente é automático); ambiente congelado é pulado."""
    sha = ctx.head_sha
    if move.env.name in ctx.paused:
        return [f"ambiente {move.env.name} congelado (entrega.pausar): promoção não aberta"]
    pr = HermesPr(
        branch=promotion_branch(move.env.name, sha),
        from_sha=sha,
        base=ctx.base_branch,
        files=overlay_files(tree, move.env.name, move.digests, move.origins),
        title=f"hermes: promover {move.env.name} ({sha[:7]})",
        body=_body(move, ctx),
        supersede=f"hermes/promover-{move.env.name}-",
        automatic=move.env.automatic,
        approvers=move.env.approvers if move.env.production else (),
        commit_message=f"chore(hermes): promover {move.env.name}",
        brand=ctx.brand,
        reuse_branch=ctx.requested is not None,
        notice=None if move.env.automatic else _pending(tree, move),
        outbox=ctx.outbox,
    )
    return open_hermes_pr(prs, pr)


def _pending(tree: Worktree, move: Move) -> Notice:
    """Promoção que espera alguém: aprovação de produção ou o merge manual do ambiente."""
    approvers = move.env.approvers if move.env.production else ()
    kind = "Promoção para produção" if move.env.production else "Promoção manual"
    # O PR regrava todos os overlays; avisa só quem muda de digest.
    moved = tuple(differing_digests(move.digests, digests_in(tree, move.env.name)))
    return approval_pending(move.env.name, f"promover {move.env.name}", approvers, kind, moved)
