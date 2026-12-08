"""``hermes bump``: abre o PR de bump do engine em cada repositório cujo anel chegou (ADR 0036).

O PR (``hermes/bump-X.Y.Z``) troca ``engine.ref`` no ``hermes.yml`` e o ``@hermes/vX.Y.Z`` dos
callers. Repetir é seguro: o PR aberto é atualizado, o mergeado fica, e o PR fechado sem merge
(o time recusou) não é reaberto. Um PR de bump de outra versão ainda aberto é fechado: o novo o
substitui.
"""

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date

from hermes.adapters.github import GitHubClient, GitHubError
from hermes.adapters.github_engine_users import (
    branch_sha,
    close_superseded,
    engine_tags,
    hold_issues,
    release_url,
    tag_day,
)
from hermes.adapters.github_prs import PullRequests
from hermes.adapters.yaml_loader import ContractError
from hermes.contracts.org_config import HermesOrgConfig
from hermes.domain.findings import ExitCode
from hermes.domain.rings import (
    HOLD_LABEL,
    BumpStatus,
    RepoBump,
    bump_branch,
    decide,
    is_stable,
    latest_stable,
    revert_branch,
)
from hermes.services.bump_texts import BumpLinks, bump_body, bump_title, plan_line
from hermes.services.engine_users import EngineUser, engine_users, pinned_files
from hermes.services.pr_branch import PrSpec, ensure_pr

__all__ = ["BumpReport", "BumpRequest", "PrsFor", "run_bump", "target_version"]

PrsFor = Callable[[str], PullRequests]
_PRECEDENCE = (
    ExitCode.PASS,
    ExitCode.CHECK_FAILED,
    ExitCode.BLOCKED_BY_POLICY,
    ExitCode.CONFIG_ERROR,
    ExitCode.INFRASTRUCTURE_ERROR,
)


@dataclass(frozen=True)
class BumpRequest:
    """O que o comando pediu."""

    org: str
    config: HermesOrgConfig
    today: date
    version: str | None = None
    dry_run: bool = False


@dataclass
class BumpReport:
    """Linhas para o dev e o código de saída."""

    lines: list[str] = field(default_factory=list)
    code: ExitCode = ExitCode.PASS

    def fail(self, line: str, code: ExitCode) -> None:
        """Registra a falha; vale a precedência 4 > 2 > 3 > 1."""
        self.lines.append(line)
        self.code = max(self.code, code, key=_PRECEDENCE.index)


@dataclass(frozen=True)
class _Release:
    target: str
    day: date
    links: BumpLinks


def target_version(gh: GitHubClient, engine: str, asked: str | None) -> str:
    """Versão pedida, ou a maior estável do engine. Versão rc nunca sai em anéis."""
    target = asked or latest_stable(engine_tags(gh, engine))
    if target is None:
        msg = f"nenhuma tag estável hermes/vX.Y.Z em {engine}; informe --versao"
        raise ValueError(msg)
    if not is_stable(target):
        msg = f"{target}: a saída em anéis só leva versão estável (hermes/vX.Y.Z)"
        raise ValueError(msg)
    return target


def _release(gh: GitHubClient, engine: str, asked: str | None) -> _Release:
    target = target_version(gh, engine, asked)
    day = tag_day(gh, engine, target)
    if day is None:
        msg = f"a tag {target} não existe em {engine}"
        raise ValueError(msg)
    return _Release(target, day, BumpLinks(engine, release_url(gh, engine, target)))


def _holds(gh: GitHubClient, request: BumpRequest) -> list[str]:
    """Por que a saída está segura (vazio = não está)."""
    reasons = ["hermes.segurar: true no hermes-org.yml"] if request.config.hermes.segurar else []
    slugs = [f"{request.org}/.github", request.config.engine.repo]
    reasons += [f"issue aberta com {HOLD_LABEL}: {url}" for url in hold_issues(gh, slugs)]
    return reasons


def run_bump(gh: GitHubClient, request: BumpRequest, prs_for: PrsFor) -> BumpReport:
    """Mostra o plano e, sem ``dry_run`` nem trava, abre os PRs dos anéis que chegaram."""
    engine = request.config.engine.repo
    release = _release(gh, engine, request.version)
    users = engine_users(gh, request.org, engine)
    schedule = request.config.hermes.schedule()
    when = (schedule, release.day, request.today)
    rows = [decide(u.repo.name, u.current(engine), release.target, when) for u in users]
    report = BumpReport([f"Hermes {release.target} (tag de {release.day:%d/%m/%Y}):"])
    report.lines += [plan_line(r) for r in rows] or ["  nenhum repositório usa o Hermes"]
    holds = _holds(gh, request)
    if holds:
        report.lines += ["⏸ saída segura, nenhum PR aberto:", *(f"  - {h}" for h in holds)]
        return report
    if request.dry_run:
        report.lines.append("dry-run: nenhum PR aberto")
        return report
    for user, row in zip(users, rows, strict=True):
        if row.status is BumpStatus.DUE:
            _deliver(gh, (user, row), (release, request.config.hermes.automerge), prs_for, report)
    return report


def _deliver(
    gh: GitHubClient,
    pair: tuple[EngineUser, RepoBump],
    context: tuple[_Release, bool],
    prs_for: PrsFor,
    report: BumpReport,
) -> None:
    """Abre o PR de um repositório; uma falha vira linha e código de saída, sem parar os outros."""
    user = pair[0]
    try:
        report.lines.append(f"{user.repo.slug}: {_open(gh, pair, context, prs_for)}")
    except GitHubError as exc:
        report.fail(f"✗ {user.repo.slug}: {exc}", ExitCode.INFRASTRUCTURE_ERROR)
    except ContractError as exc:
        report.fail(f"✗ {exc}", ExitCode.CONFIG_ERROR)


def _skip_reason(prs: PullRequests, target: str) -> str | None:
    back = prs.pr_for_branch(revert_branch(target))
    if back is not None and back.state != "closed":
        return f"{target} foi revertido aqui (PR #{back.number}); não reabro o bump"
    found = prs.pr_for_branch(bump_branch(target))
    if found is not None and found.state == "closed":
        return f"PR #{found.number} fechado sem merge: o time recusou; reabra à mão se quiser"
    return None


def _open(
    gh: GitHubClient,
    pair: tuple[EngineUser, RepoBump],
    context: tuple[_Release, bool],
    prs_for: PrsFor,
) -> str:
    (user, row), (release, automerge) = pair, context
    slug, base = user.repo.slug, user.repo.default_branch
    prs = prs_for(slug)
    skip = _skip_reason(prs, row.target)
    if skip:
        return skip
    files = pinned_files(user, release.links.engine, row.target)
    title = bump_title(row.current or "?", row.target)
    body = bump_body(row, sorted(files), release.links, automerge)
    spec = PrSpec(
        bump_branch(row.target), branch_sha(gh, slug, base), base, files, title, body, title
    )
    ensured = ensure_pr(prs, spec)
    lines = [ensured.line]
    note = f"Substituído pelo bump para {row.target}: {ensured.url}"
    lines += [f"PR #{n} fechado" for n in close_superseded(gh, slug, spec.branch, note)]
    if automerge and not ensured.merged:
        lines.append(_auto_merge(prs, ensured.node_id))
    return "; ".join(lines)


def _auto_merge(prs: PullRequests, node_id: str) -> str:
    try:
        prs.enable_auto_merge(node_id)
    except GitHubError as exc:
        return f"⚠ auto-merge não ligado ({exc}); faça o merge com o CI verde"
    return "auto-merge ligado"
