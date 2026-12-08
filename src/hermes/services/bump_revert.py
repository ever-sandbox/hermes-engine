"""``hermes bump --reverter hermes/vX.Y.Z``: volta, em lote, os repositórios que receberam a
versão pelo bump (ADR 0036: "voltar atrás é reverter o PR de bump").

Só entra quem mergeou o PR ``hermes/bump-X.Y.Z`` e ainda está nessa versão. A versão anterior
vem do próprio PR de bump (marcador no corpo). Não respeita anéis nem trava: voltar atrás é
urgente. O PR (``hermes/reverter-bump-X.Y.Z``) troca as mesmas linhas de volta; depois dele o
bump não reabre esta versão no repositório.
"""

from hermes.adapters.github import GitHubClient, GitHubError
from hermes.adapters.github_engine_users import branch_sha, pr_body, release_url
from hermes.adapters.yaml_loader import ContractError
from hermes.domain.findings import ExitCode
from hermes.domain.rings import bump_branch, revert_branch, version_key
from hermes.services.bump import BumpReport, BumpRequest, PrsFor, target_version
from hermes.services.bump_texts import BumpLinks, parse_marker, revert_body, revert_title
from hermes.services.engine_users import EngineUser, engine_users, pinned_files
from hermes.services.pr_branch import PrSpec, ensure_pr

__all__ = ["run_revert"]


def run_revert(gh: GitHubClient, request: BumpRequest, prs_for: PrsFor) -> BumpReport:
    """Abre (ou mostra, com ``dry_run``) os PRs que voltam da versão pedida."""
    engine = request.config.engine.repo
    bad = target_version(gh, engine, request.version)
    links = BumpLinks(engine, release_url(gh, engine, bad))
    report = BumpReport([f"Voltando atrás de {bad}:"])
    for user in engine_users(gh, request.org, engine):
        try:
            line = _revert(gh, user, (bad, links, request.dry_run), prs_for)
        except GitHubError as exc:
            report.fail(f"✗ {user.repo.slug}: {exc}", ExitCode.INFRASTRUCTURE_ERROR)
        except ContractError as exc:
            report.fail(f"✗ {exc}", ExitCode.CONFIG_ERROR)
        else:
            if line:
                report.lines.append(f"  {user.repo.name}: {line}")
    if len(report.lines) == 1:
        report.lines.append("  nenhum repositório mergeou esse bump")
    if request.dry_run:
        report.lines.append("dry-run: nenhum PR aberto")
    return report


def _revert(
    gh: GitHubClient, user: EngineUser, context: tuple[str, BumpLinks, bool], prs_for: PrsFor
) -> str | None:
    """Linha do repositório; ``None`` se ele não recebeu o bump."""
    bad, links, dry_run = context
    prs = prs_for(user.repo.slug)
    bumped = prs.pr_for_branch(bump_branch(bad))
    if bumped is None or bumped.state != "merged":
        return None
    marker = parse_marker(pr_body(gh, user.repo.slug, bumped.number))
    if marker is None or marker[1] != bad or version_key(marker[0]) is None:
        return f"PR #{bumped.number} sem a versão anterior no corpo; reverta-o à mão"
    back, current = marker[0], user.current(links.engine)
    if current != bad:
        return f"já está em {current}, não em {bad}: nada a voltar"
    files = pinned_files(user, links.engine, back)
    if dry_run:
        return f"{bad} → {back} ({', '.join(sorted(files))})"
    base = user.repo.default_branch
    title = revert_title(bad, back)
    body = revert_body(bad, back, sorted(files), links)
    sha = branch_sha(gh, user.repo.slug, base)
    spec = PrSpec(revert_branch(bad), sha, base, files, title, body, title)
    return ensure_pr(prs, spec).line
