"""PR urgente do hotfix, aberto no push da ``main`` que veio de um PR ``hotfix/`` (ADR 0020).

O PR leva para o primeiro ambiente de produção os digests **deste build**, só dos targets que o
plano selecionou (o que o hotfix mudou e quem depende disso) e que diferem da produção. Junto,
grava o registro ``.hermes/hotfix/<N>.yml`` e fecha a candidata e a promoção de produção
abertas: a cadeia normal recomeça no próximo merge, já com a correção.
"""

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from hermes.adapters.github_prs import PrSummary, PullRequests
from hermes.adapters.worktree import FileTree
from hermes.adapters.yaml_loader import dump_yaml
from hermes.contracts.repo_config import Channel, HermesRepoConfig, HotfixPolicy
from hermes.contracts.report import HermesReport, ImageKind
from hermes.domain.hotfix import (
    HOTFIX_PR_BRANCH_PREFIX,
    HotfixRecord,
    HotfixTarget,
    hotfix_branch,
    incident_key,
    is_hotfix_branch,
    next_hotfix_number,
    parse_time,
    record_path,
)
from hermes.domain.notifications import hotfix_opened
from hermes.domain.promotion import promotion_branch
from hermes.domain.release import candidate_branch, differing_digests
from hermes.services.candidate import ReleaseContext
from hermes.services.hotfix_texts import hotfix_body, hotfix_superseded_comment
from hermes.services.overlays import (
    SUPERSEDED_LABEL,
    HermesPr,
    built_refs,
    digests_in,
    open_hermes_pr_numbered,
    overlay_files,
)
from hermes.services.promotion_pr import report_origins

__all__ = ["HotfixInput", "build_record", "hotfix_target", "open_hotfix", "open_urgent"]

_HEADER = "# Registro de hotfix gerado pelo Hermes. Só posmortem_url pode ser preenchido.\n"


@dataclass(frozen=True)
class HotfixInput:
    """O build do push, a configuração do repositório e o contexto da entrega."""

    config: HermesRepoConfig
    report: HermesReport
    ctx: ReleaseContext
    from_sha: str = ""
    """Commit da main de onde nasce a branch do PR (linha de manutenção; vazio = o do build)."""


def hotfix_target(config: HermesRepoConfig) -> tuple[HotfixPolicy, str] | None:
    """Política e ambiente de produção, se o hotfix está ligado."""
    cycle = config.ciclo
    prod = next((e.nome for e in cycle.ambientes if e.producao), None)
    if cycle.hotfix is None or Channel.HOTFIX_PR not in cycle.canais or prod is None:
        return None
    return cycle.hotfix, prod


def _origin_pr(prs: PullRequests, sha: str) -> PrSummary | None:
    """PR mergeado que gerou o commit, se ele veio de uma branch ``hotfix/``."""
    number = prs.pr_for_commit(sha)
    found = prs.summary(number) if number is not None else None
    return found if found is not None and is_hotfix_branch(found.head_ref) else None


def _targets(report: HermesReport, tree: FileTree, env: str) -> dict[str, HotfixTarget]:
    # Target retomado de outro push não é deste hotfix: não pega carona para a produção.
    selected = {t.id for t in report.plan.targets if t.selected and not t.resumed}
    built = {t: r for t, r in built_refs(report.artifacts).items() if t in selected}
    changes = differing_digests(built, digests_in(tree, env))
    versions = {a.target: a.version for a in report.artifacts if a.kind is ImageKind.APP}
    return {
        t: HotfixTarget(r.image, r.digest, versions.get(t), r.migration) for t, r in changes.items()
    }


def _number(prs: PullRequests, tree: FileTree, sha: str) -> int:
    """Número do hotfix deste commit: o que ele já tem (reexecução) ou o próximo livre.

    Contam como usados os números de PRs urgentes abertos (dois hotfixes ao mesmo tempo).
    """
    mine = [
        n
        for b in prs.branches_with_prefix(HOTFIX_PR_BRANCH_PREFIX)
        if (n := _branch_number(b)) is not None and b == hotfix_branch(n, sha)
    ]
    if mine:
        return min(mine)
    heads = (_branch_number(b) for _, b in prs.open_prs_with_prefix(HOTFIX_PR_BRANCH_PREFIX))
    return next_hotfix_number(tree.list_files(), [n for n in heads if n is not None])


def _branch_number(branch: str) -> int | None:
    head = branch.removeprefix(HOTFIX_PR_BRANCH_PREFIX).split("-", 1)[0]
    return int(head) if head.isdigit() else None


def build_record(
    prs: PullRequests,
    tree: FileTree,
    data: HotfixInput,
    origin: PrSummary,
    env: str,
    **extra: Any,
) -> HotfixRecord:
    """Registro do hotfix com os digests deste build que diferem da produção em ``tree``."""
    policy = data.config.ciclo.hotfix
    hours = policy.posmortem_horas if policy is not None else 48
    merged = parse_time(origin.merged_at) if origin.merged_at else datetime.now(UTC)
    return HotfixRecord.create(
        _number(prs, tree, data.ctx.head_sha),
        merged,
        hours,
        incident=incident_key(origin.title) or "sem-incidente",
        declarant=origin.author,
        pr=origin.number,
        reason=origin.title,
        environment=env,
        commit=data.ctx.head_sha,
        targets=_targets(data.report, tree, env),
        **extra,
    )


def _close_chain(prs: PullRequests, data: HotfixInput, record: HotfixRecord, pr: int) -> list[str]:
    """Fecha candidata e promoção de produção abertas, explicando o motivo."""
    env = record.environment
    note = hotfix_superseded_comment(data.ctx.brand, record.number, pr)
    closed: list[int] = []
    for prefix in (candidate_branch(env, ""), promotion_branch(env, "")):
        closed += prs.close_open_with_prefix(prefix, pr, note, SUPERSEDED_LABEL)
    return [f"PR #{n} fechado (substituído pelo hotfix {record.number})" for n in closed]


def open_urgent(
    prs: PullRequests, tree: FileTree, data: HotfixInput, record: HotfixRecord
) -> tuple[int | None, list[str]]:
    """Abre o PR urgente e fecha a candidata e a promoção de produção abertas."""
    ctx, env = data.ctx, record.environment
    policy = data.config.ciclo.hotfix
    approvers = policy.aprovadores if policy is not None else ()
    files = overlay_files(tree, env, record.digests, report_origins(data.report, record.digests))
    files[record_path(record.number)] = _HEADER + dump_yaml(record.to_doc())
    branch = hotfix_branch(record.number, ctx.head_sha)
    pr = HermesPr(
        branch=branch,
        from_sha=data.from_sha or ctx.head_sha,
        base=ctx.base_branch,
        files=files,
        title=f"hermes: hotfix {record.number} para {env} ({ctx.head_sha[:7]})",
        body=hotfix_body(ctx.brand, record, approvers, env in ctx.paused),
        commit_message=f"chore(hermes): hotfix {record.number} para {env}",
        approvers=tuple(approvers),
        not_approvers=(record.declarant,),
        brand=ctx.brand,
        notice=hotfix_opened(record.number, env, record.incident, record.declarant, approvers),
        outbox=ctx.outbox,
    )
    number, lines = open_hermes_pr_numbered(prs, pr)
    if number is None:
        return None, lines
    return number, lines + _close_chain(prs, data, record, number)


def open_hotfix(prs: PullRequests, tree: FileTree, data: HotfixInput) -> list[str]:
    """Abre o PR urgente se o commit veio de um PR ``hotfix/`` mergeado (senão, nada)."""
    found = hotfix_target(data.config)
    if found is None or not data.report.artifacts:
        return []
    origin = _origin_pr(prs, data.ctx.head_sha)
    if origin is None:
        return []
    record = build_record(prs, tree, data, origin, found[1])
    if not record.targets:
        return [f"hotfix do PR #{origin.number}: imagens iguais às de {found[1]}; nada a levar"]
    intro = f"hotfix {record.number} (PR #{origin.number}, {record.incident})"
    return [intro, *open_urgent(prs, tree, data, record)[1]]
