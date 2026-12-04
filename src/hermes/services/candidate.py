"""Candidata e aceite (UAT) na cadeia de promoção (ADR 0012).

1. Promoção para o ambiente anterior à produção entrou: abre o PR da candidata, que congela
   os digests que diferem dos de produção em ``infra/releases/candidata-<N>.yaml``.
2. Aceite: APPROVED no PR da candidata por quem pode aceitar (ACE001 no CI até lá).
3. Merge da candidata: abre o PR de produção com os digests do manifesto e o registro do
   aceite. A produção ainda exige a aprovação de produção (PRD001).
"""

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, replace

from hermes.adapters.github_prs import PullRequests
from hermes.adapters.worktree import Worktree
from hermes.adapters.yaml_loader import dump_yaml, load_yaml
from hermes.domain.branding import DEFAULT_BRAND, Brand
from hermes.domain.notifications import approval_pending
from hermes.domain.promotion import EnvSpec, promotion_branch
from hermes.domain.release import (
    Acceptance,
    Candidate,
    acceptance_path,
    candidate_branch,
    candidate_path,
    differing_digests,
    manifest_hash,
    next_candidate_number,
    parse_candidate_path,
)
from hermes.domain.reviewers import mentions
from hermes.services.approvals import approvers_of, dev_hint
from hermes.services.four_eyes import Eyes
from hermes.services.outbox import Outbox
from hermes.services.overlays import (
    HermesPr,
    digests_in,
    open_hermes_pr,
    origins_in,
    overlay_files,
)
from hermes.services.pr_texts import (
    ManualRequest,
    candidate_body,
    candidate_rows,
    production_body,
)

__all__ = ["ReleaseContext", "Tagger", "merged_candidate", "open_candidate", "promote_candidate"]

Tagger = Callable[[Candidate], list[str]]
"""Grava ``rc.<N>`` no registry (efeito com contêiner, injetado)."""

_HEADER = "# Candidata gerada pelo Hermes. Imutável depois do merge (REL001).\n"


@dataclass(frozen=True)
class ReleaseContext:
    """Commit avaliado, branch padrão e se o modo desenvolvimento vale para o aceite."""

    head_sha: str
    base_branch: str
    dev_mode: bool = False
    paused: tuple[str, ...] = ()
    """Ambientes congelados (``ciclo.entrega.pausar``)."""
    brand: Brand = DEFAULT_BRAND
    requested: ManualRequest | None = None
    """Promoção sob demanda: quem pediu e o motivo (``None`` na cadeia automática)."""
    targets: tuple[str, ...] = ()
    """Só estes targets (vazio = todos os que diferem)."""
    outbox: Outbox = field(default_factory=Outbox)
    """Avisos desta execução (Teams, ADR 0024)."""
    eyes: Eyes = field(default_factory=Eyes)
    """Quatro olhos do aceite (ADR 0030); o código entregue já foi conferido no CI (ACE001)."""

    def only_requested(self, digests: dict[str, tuple[str, str]]) -> dict[str, tuple[str, str]]:
        """Digests restritos aos targets pedidos (todos, se nenhum foi pedido)."""
        if not self.targets:
            return digests
        return {t: d for t, d in digests.items() if t in self.targets}


def open_candidate(
    prs: PullRequests,
    tree: Worktree,
    ctx: ReleaseContext,
    source: EnvSpec,
    target: EnvSpec,
    tagger: Tagger | None = None,
) -> list[str]:
    """PR da candidata com os digests de ``source`` que ainda não estão em ``target``.

    Com ``tagger``, grava ``rc.<N>`` nas imagens depois de abrir o PR.
    """
    changes = ctx.only_requested(
        differing_digests(digests_in(tree, source.name), digests_in(tree, target.name))
    )
    if not changes:
        return [f"{source.name} e {target.name} já têm os mesmos digests: nada a liberar"]
    sha, number = ctx.head_sha, next_candidate_number(tree.list_files())
    versions = {
        t: o.version for t, o in origins_in(tree, source.name, changes).items() if o.version
    }
    candidate = Candidate(number, source.name, target.name, sha, changes, versions)
    who = mentions(target.acceptance_approvers)
    acceptance = f"{who}; o autor não conta{dev_hint(ctx.dev_mode)}"
    body = candidate_body(ctx.brand, candidate, acceptance, ctx.requested)
    pr = HermesPr(
        branch=candidate_branch(target.name, sha),
        from_sha=sha,
        base=ctx.base_branch,
        files={candidate_path(number): _HEADER + dump_yaml(candidate.to_doc())},
        title=f"hermes: candidata {number} para {target.name} ({sha[:7]})",
        body=body,
        supersede=f"hermes/candidata-{target.name}-",
        superseded_note=f"Candidata substituída pela candidata {number}",
        approvers=target.acceptance_approvers,
        brand=ctx.brand,
        notice=approval_pending(
            target.name,
            f"candidata {number}",
            target.acceptance_approvers,
            "Aceite (UAT) da candidata",
            tuple(candidate.digests),
        ),
        outbox=ctx.outbox,
    )
    lines = open_hermes_pr(prs, pr)
    return lines + (tagger(candidate) if tagger is not None else [])


def merged_candidate(changed: Sequence[str]) -> int | None:
    """Número da candidata, se o commit só adicionou um manifesto (merge do PR da candidata)."""
    numbers = [parse_candidate_path(p) for p in changed]
    return numbers[0] if len(numbers) == 1 and numbers[0] is not None else None


def promote_candidate(
    prs: PullRequests,
    tree: Worktree,
    ctx: ReleaseContext,
    envs: Sequence[EnvSpec],
    number: int,
) -> list[str]:
    """PR de produção a partir da candidata aceita (overlays + registro do aceite)."""
    path = candidate_path(number)
    text = tree.read(path) or ""
    candidate = Candidate.from_doc(load_yaml(text, path) or {})
    target = next((e for e in envs if e.name == candidate.target), None)
    pr_number = prs.pr_for_commit(ctx.head_sha)
    if target is None or pr_number is None:
        return [f"candidata {number}: ambiente ou PR não encontrado; nada promovido"]
    if target.name in ctx.paused:
        frozen = f"{target.name} congelado (entrega.pausar)"
        return [f"candidata {number}: {frozen}; produção não aberta"]
    accepted = approvers_of(prs, pr_number, target.acceptance_approvers, ctx.dev_mode, ctx.eyes)
    if not accepted:
        return [f"candidata {number} entrou sem aceite válido: produção não aberta (ACE001)"]
    acceptance = Acceptance(number, manifest_hash(text), pr_number, tuple(accepted))
    found = origins_in(tree, candidate.source, candidate.digests)
    origins = {t: replace(o, candidate=number) for t, o in found.items()}
    files = overlay_files(tree, target.name, candidate.digests, origins)
    files[acceptance_path(number)] = dump_yaml(acceptance.to_doc())
    sha = ctx.head_sha
    rows = candidate_rows(candidate)
    body = production_body(ctx.brand, number, target, accepted, pr_number, rows)
    pr = HermesPr(
        branch=promotion_branch(target.name, sha),
        from_sha=sha,
        base=ctx.base_branch,
        files=files,
        title=f"hermes: promover {target.name} com a candidata {number} ({sha[:7]})",
        body=body,
        supersede=f"hermes/promover-{target.name}-",
        commit_message=f"chore(hermes): promover {target.name} com a candidata {number}",
        approvers=target.approvers,
        brand=ctx.brand,
        notice=approval_pending(
            target.name,
            f"produção com a candidata {number}",
            target.approvers,
            f"Promoção para produção (aceite por {', '.join(accepted)})",
        ),
        outbox=ctx.outbox,
    )
    return open_hermes_pr(prs, pr)
