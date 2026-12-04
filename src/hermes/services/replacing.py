"""Abre um PR que substitui os anteriores do mesmo destino sem descartar targets (ADR 0028).

- O novo leva os targets dos PRs que substitui; o que não é mais válido sai com o motivo escrito
  no PR novo, no comentário do antigo e no log.
- PR de um commit mais novo nunca é fechado nem refeito por uma execução mais antiga.
- PR aberto que já faz a mesma mudança é mantido (não perde aprovação nem recomeça o CI).
"""

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace

from hermes.adapters.github_prs import PullRequests
from hermes.adapters.worktree import FileTree
from hermes.domain.branding import DEFAULT_BRAND, Brand
from hermes.domain.four_eyes import add_requesters
from hermes.services.main_state import MainState
from hermes.services.open_prs import OpenPr, equivalent, open_family
from hermes.services.overlays import SUPERSEDED_LABEL, HermesPr, ensure_hermes_pr, finish_pr
from hermes.services.pr_branch import EnsuredPr
from hermes.services.pr_texts import left_out_lines, superseded_comment, withdrawn_comment

__all__ = ["Plan", "Replacement", "open_replacing"]

_ROUNDS = 3


@dataclass(frozen=True)
class Plan:
    """O PR desejado, o que ele leva e o que fica de fora (target -> motivo)."""

    pr: HermesPr | None
    targets: frozenset[str] = frozenset()
    left_out: Mapping[str, str] = field(default_factory=dict)
    why_not: str = ""
    """Motivo de não abrir nada (``pr`` nulo)."""
    blocked: bool = False
    """Abrir descartaria um target sem motivo: nada é aberto nem fechado."""


@dataclass(frozen=True)
class Replacement:
    """Destino (família de branches) e como montar o PR."""

    family: str
    make: Callable[[str, frozenset[str]], Plan]
    """(commit que dá nome ao PR, targets dos PRs substituídos) -> plano."""
    tree: FileTree
    sha: str
    state: MainState | None = None
    from_source: bool = True
    """Os digests vêm da branch padrão (promoção, candidata): dá para completar o PR mais novo.
    Um build só tem os seus."""
    also: tuple[str, ...] = ()
    """Outras famílias cujos targets o PR passa a levar: quem as pediu também conta."""
    strict: bool = False
    """Entrega à produção: quem empurrou commit nos PRs substituídos continua sem poder aprovar."""
    note: str = "Substituído"
    """Início do comentário nos PRs fechados (completado com `` por #N.``)."""
    brand: Brand = DEFAULT_BRAND


def _split(prs: PullRequests, ask: Replacement, sha: str) -> tuple[list[OpenPr], list[OpenPr]]:
    """(PRs a substituir, PRs de commits mais novos)."""
    found = open_family(prs, ask.family)
    if ask.state is None:
        return found, []
    state = ask.state.at(sha)
    newer = [p for p in found if state.newer(p.commit)]
    return [p for p in found if p not in newer], newer


def _covered(plan: Plan, newer: list[OpenPr]) -> bool:
    return plan.targets <= frozenset(t for p in newer for t in p.targets)


def open_replacing(prs: PullRequests, ask: Replacement) -> tuple[int | None, list[str]]:
    """(número do PR desejado ou ``None``, linhas do log). No fim, apaga as branches da família
    que sobraram de PRs já fechados (o PR aberto, o desta execução inclusive, fica)."""
    number, lines = _replace(prs, ask)
    gone = prs.delete_closed_branches(ask.family)
    if gone:
        lines = [*lines, f"branches de PRs fechados apagadas: {', '.join(gone)}"]
    return number, lines


def _replace(prs: PullRequests, ask: Replacement) -> tuple[int | None, list[str]]:
    sha = ask.sha
    for _ in range(_ROUNDS):
        older, newer = _split(prs, ask, sha)
        plan = ask.make(sha, _targets(older))
        if newer and (_covered(plan, newer) or not ask.from_source):
            return None, _newer_lines(plan, newer)
        if newer and ask.state is not None:
            # O mais novo não leva tudo: completa-o, em vez de abrir um segundo PR.
            sha = ask.state.repo.resolve(newer[-1].commit)
            continue
        outcome = _round(prs, ask, sha, plan, older)
        if outcome is not None:
            return outcome
    return None, ["⚠ PRs do mesmo destino surgiram durante a execução: nenhum foi fechado"]


def _round(
    prs: PullRequests, ask: Replacement, sha: str, plan: Plan, older: list[OpenPr]
) -> tuple[int | None, list[str]] | None:
    """Uma tentativa. ``None``: surgiu um PR com outros targets; refazer o plano com eles."""
    lines = left_out_lines(plan.left_out)
    if plan.blocked:
        return None, [f"⚠ {plan.why_not}", *lines]
    if plan.pr is None:
        return None, [plan.why_not, *lines, *_close(prs, ask, older, plan, None)]
    done = _ensure(prs, ask, plan.pr, older)
    if done.merged:
        return None, [done.line]
    later, newer = _split(prs, ask, sha)
    later = [p for p in later if p.number != done.number]
    if not _targets(later) <= plan.targets | set(plan.left_out):
        return None
    lines = [done.line, *lines]
    closed = _close(prs, ask, later, plan, done.number)
    newer = [p for p in _split(prs, ask, sha)[1] if p.number != done.number]
    if newer and _covered(plan, newer):
        # Uma execução mais nova abriu o PR dela no meio desta: este sai.
        note = withdrawn_comment(ask.brand, newer[-1].number)
        prs.close_open_with_prefix(plan.pr.branch, newer[-1].number, note, SUPERSEDED_LABEL)
        gone = f"PR #{done.number} retirado: o #{newer[-1].number} é de um commit mais novo"
        return None, [*lines, *closed, gone]
    return done.number, [*lines, *finish_pr(prs, plan.pr, done, closed)]


def _targets(found: list[OpenPr]) -> frozenset[str]:
    return frozenset(t for p in found for t in p.targets)


def _asked(prs: PullRequests, ask: Replacement, older: list[OpenPr]) -> frozenset[str]:
    """Quem pediu o que o PR passa a levar (ADR 0030): os pedidos de todos os PRs substituídos, e
    os das candidatas que eles levavam."""
    found: set[str] = set()
    others = [p for family in ask.also for p in open_family(prs, family)]
    for pr in [*older, *others]:
        found |= prs.requesters(pr.number)
        if ask.strict:
            author = prs.author_and_reviews(pr.number)[0].casefold()
            pushers = prs.participants(pr.number).pushers
            found |= {p for p in pushers if p.casefold() != author}
        for number in pr.acceptance_prs:
            found |= prs.requesters(number)
    return frozenset(found)


def _ensure(prs: PullRequests, ask: Replacement, pr: HermesPr, older: list[OpenPr]) -> EnsuredPr:
    asked = _asked(prs, ask, older)
    pr = replace(pr, commit_message=add_requesters(pr.commit_message or pr.title, asked))
    asked |= set(prs.requested_by)
    for found in reversed(older):
        if found.branch == pr.branch or not equivalent(found, pr.files, ask.tree):
            continue
        if not asked <= prs.requesters(found.number):
            continue  # manter esconderia quem pediu de quem confere a aprovação
        known = prs.pr_for_branch(found.branch)
        if known is not None and known.state == "open":
            line = f"PR #{found.number} já está aberto com a mesma mudança: mantido ({known.url})"
            return EnsuredPr(found.number, known.node_id, known.url, line)
    return ensure_hermes_pr(prs, pr)


def _close(
    prs: PullRequests, ask: Replacement, older: list[OpenPr], plan: Plan, number: int | None
) -> list[str]:
    """Fecha os PRs substituídos, dizendo em cada um o que não seguiu e por quê."""
    lines: list[str] = []
    for found in older:
        if number is None and not (found.targets and found.targets <= set(plan.left_out)):
            continue
        gone = {t: why for t, why in plan.left_out.items() if t in found.targets}
        note = f"{ask.note} por #{number}." if number else f"Fechado: {plan.why_not}."
        text = superseded_comment(ask.brand, note, gone)
        for closed in prs.close_open_with_prefix(found.branch, number or 0, text, SUPERSEDED_LABEL):
            lines.append(f"PR #{closed} fechado (substituído)")
    return lines


def _newer_lines(plan: Plan, newer: list[OpenPr]) -> list[str]:
    lines = [f"PR #{newer[-1].number}, de um commit mais novo, já está aberto: nada substituído"]
    missing = sorted(plan.targets - frozenset(t for p in newer for t in p.targets))
    if missing:
        lines.append(f"{', '.join(missing)}: entra pela execução mais nova (ou pela seguinte)")
    return lines
