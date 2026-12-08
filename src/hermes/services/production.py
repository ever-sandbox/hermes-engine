"""PR de produção a partir da candidata aceita (ADR 0012).

Leva só digests de candidatas aceitas. Se substitui um PR de produção ainda aberto, leva também os
targets dele, pela candidata aceita de cada um (ADR 0028). Target cuja versão já foi liberada em
outro commit ganha uma linha no PR (REL003, ADR 0033): mesmo conteúdo vai sem tag nova; conteúdo
novo recebe a próxima versão livre.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace

from hermes.adapters.github_prs import PullRequests
from hermes.adapters.worktree import FileTree
from hermes.adapters.yaml_loader import ContractError, dump_yaml, load_yaml
from hermes.domain.notifications import approval_pending
from hermes.domain.promotion import EnvSpec, Origin, promotion_branch
from hermes.domain.release import (
    Acceptance,
    Candidate,
    acceptance_path,
    candidate_path,
    manifest_hash,
    parse_acceptance_path,
    parse_candidate_path,
)
from hermes.domain.trail import StageKind
from hermes.services.approvals import approvers_of
from hermes.services.candidate import ReleaseContext
from hermes.services.open_prs import open_family
from hermes.services.overlays import HermesPr, digests_in, env_versions, origins_in, overlay_files
from hermes.services.pr_texts import (
    Extras,
    candidate_rows,
    left_out_rows,
    production_body,
    title_suffix,
    with_before,
)
from hermes.services.release import taken_notice
from hermes.services.replacing import Plan, Replacement, open_replacing

__all__ = ["promote_candidate"]


def promote_candidate(
    prs: PullRequests,
    tree: FileTree,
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
    newer = _newer_targets(tree, target.name, number)
    own = Accepted(candidate, Acceptance(number, manifest_hash(text), pr_number, tuple(accepted)))

    def make(sha: str, extra: frozenset[str]) -> Plan:
        chosen = {t: own for t in candidate.digests if t not in newer}
        carried = _carried(prs, tree, ctx, target, extra - set(chosen))
        carried = {t: a for t, a in carried.items() if a.candidate.number >= newer.get(t, 0)}
        chosen |= carried
        digests = {t: a.candidate.digests[t] for t, a in chosen.items()}
        origins = origins_in(tree, candidate.source, digests)
        rejected = ctx.rejected(target, digests, origins)
        here = digests_in(tree, target.name)
        changes = {t: d for t, d in digests.items() if t not in rejected and here.get(t) != d}
        left = {t: f"não está em candidata aceita para {target.name}" for t in extra}
        mine = newer.keys() & candidate.digests.keys()
        left |= {t: "há uma candidata mais nova com ele" for t in mine}
        left |= {t: f"{target.name} já tem este digest" for t in digests if t not in changes}
        left = {t: why for t, why in (left | rejected).items() if t not in changes}
        if not changes:
            why = f"candidata {number}: nada a levar para {target.name}"
            return Plan(None, left_out=left, why_not=why)
        content = (own, {t: chosen[t] for t in changes}, left)
        pr = _production_pr(ctx, tree, target, sha, content)
        return Plan(pr, frozenset(changes), left)

    ask = Replacement(
        family=promotion_branch(target.name, ""),
        make=make,
        tree=tree,
        sha=ctx.head_sha,
        state=ctx.state,
        strict=True,
        brand=ctx.brand,
    )
    return open_replacing(prs, ask)[1]


@dataclass(frozen=True)
class Accepted:
    """Candidata na branch padrão com o aceite conferido."""

    candidate: Candidate
    acceptance: Acceptance


def _unique(chosen: Mapping[str, Accepted]) -> list[Accepted]:
    found = {a.acceptance.number: a for a in chosen.values()}
    return [found[n] for n in sorted(found)]


def _newer_targets(tree: FileTree, env: str, number: int) -> dict[str, int]:
    """Target -> candidata mais nova (já na branch padrão) que o leva para o ambiente."""
    found: dict[str, int] = {}
    for path in tree.list_files():
        other = parse_candidate_path(path)
        if other is None or other <= number:
            continue
        manifest = Candidate.from_doc(load_yaml(tree.read(path) or "", path) or {})
        if manifest.target == env:
            found |= {t: max(other, found.get(t, 0)) for t in manifest.digests}
    return found


def _carried(
    prs: PullRequests, tree: FileTree, ctx: ReleaseContext, env: EnvSpec, missing: frozenset[str]
) -> dict[str, Accepted]:
    """Targets da produção aberta que esta candidata não tem, pela candidata aceita deles.

    Do PR aberto saem só o número da candidata e o do PR do aceite: os digests vêm do manifesto na
    branch padrão, e o aceite é reconferido na API (mergeado, com o manifesto e aprovação válida).
    """
    found: dict[str, Accepted] = {}
    if not missing:
        return found
    for pr in reversed(open_family(prs, promotion_branch(env.name, ""))):
        if not pr.targets & missing:
            continue
        for path, text in pr.files.items():
            number = parse_acceptance_path(path)
            accepted = _verified(prs, tree, ctx, env, number, text) if number else None
            if accepted is None:
                continue
            for target in (pr.targets & missing & set(accepted.candidate.digests)) - set(found):
                found[target] = accepted
    return found


def _verified(
    prs: PullRequests,
    tree: FileTree,
    ctx: ReleaseContext,
    env: EnvSpec,
    number: int,
    record: str | None,
) -> Accepted | None:
    path = candidate_path(number)
    manifest = tree.read(path)
    try:
        doc = load_yaml(record or "", acceptance_path(number))
        pr = Acceptance.from_doc(doc or {}).pr
        candidate = Candidate.from_doc(load_yaml(manifest or "", path) or {})
    except (AttributeError, ContractError, KeyError, TypeError, ValueError):
        return None
    if manifest is None or candidate.target != env.name or path not in (prs.merged_files(pr) or ()):
        return None
    who = approvers_of(prs, pr, env.acceptance_approvers, ctx.dev_mode, ctx.eyes)
    if not who:
        return None
    return Accepted(candidate, Acceptance(number, manifest_hash(manifest), pr, tuple(who)))


def _production_pr(
    ctx: ReleaseContext,
    tree: FileTree,
    target: EnvSpec,
    sha: str,
    content: tuple[Accepted, Mapping[str, Accepted], Mapping[str, str]],
) -> HermesPr:
    own, chosen, left_out = content
    number, accepted = own.acceptance.number, own.acceptance.accepted_by
    changes = {t: a.candidate.digests[t] for t, a in chosen.items()}
    origins: dict[str, Origin] = {}
    taken: list[str] = []
    for target_id, item in sorted(chosen.items()):
        one = {target_id: changes[target_id]}
        found = origins_in(tree, item.candidate.source, one)
        origins |= {t: replace(o, candidate=item.acceptance.number) for t, o in found.items()}
        taken += map(taken_notice, ctx.taken(tree, item.candidate.source, one))
    rows = [
        r for a in _unique(chosen) for r in candidate_rows(a.candidate) if chosen.get(r.target) is a
    ]
    files = overlay_files(tree, target.name, changes, origins)
    for item in _unique(chosen):
        files[acceptance_path(item.acceptance.number)] = dump_yaml(item.acceptance.to_doc())
    rows = with_before(rows, env_versions(tree, target.name)) + left_out_rows(left_out)
    extras = Extras(taken=taken, path=ctx.path)
    body = production_body(ctx.brand, target, own.acceptance, rows, extras)
    return HermesPr(
        branch=promotion_branch(target.name, sha),
        from_sha=ctx.from_sha,
        base=ctx.base_branch,
        files=files,
        title=f"hermes: promover {target.name} com a candidata {number} ({sha[:7]})"
        + title_suffix(ctx.path, StageKind.ENV, target.name, rows),
        body=body,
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
