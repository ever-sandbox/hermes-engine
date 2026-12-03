"""Comandos de entrega: ``hermes promote`` e ``hermes rollback``.

O ``promote`` sem ``--ambiente`` roda depois do ``hermes ci`` no mesmo job e grava no
``hermes-report.json`` o smoke e as ações tomadas, para o portal mostrar o que aconteceu naquele
commit. Com ``--ambiente``, é a promoção sob demanda (workflow ``hermes-promover``).
"""

import argparse
import os
import sys
from functools import partial
from pathlib import Path
from typing import Any

from hermes.adapters.git import GitRepo
from hermes.adapters.github import GitHubClient
from hermes.adapters.github_prs import PullRequests
from hermes.adapters.github_releases import Releases
from hermes.adapters.worktree import Worktree, write_output
from hermes.contracts.repo_config import HermesRepoConfig
from hermes.contracts.report import HermesReport, SmokeEntry
from hermes.domain.branding import Brand
from hermes.domain.findings import ExitCode
from hermes.domain.notifications import released
from hermes.domain.targets import discover_targets
from hermes.entrypoints.event_context import (
    brand,
    changed_files,
    dev_mode,
    event_facts,
    org_text,
    repo_config,
)
from hermes.entrypoints.maintenance_context import LineEvent, line_event
from hermes.entrypoints.notify_commands import flush, outbox_for
from hermes.services.candidate import ReleaseContext, Tagger
from hermes.services.hotfix_pr import HotfixInput
from hermes.services.maintenance_delivery import open_line_hotfix
from hermes.services.on_demand import promote_on_demand, requested_targets
from hermes.services.outbox import Outbox
from hermes.services.pr_texts import ManualRequest
from hermes.services.promote import (
    PromoteHooks,
    PromoteInput,
    SmokeUnavailableError,
    env_specs,
    promote,
)
from hermes.services.release import (
    Announce,
    ReleaseItem,
    hotfix_release_items,
    publish_release,
    release_items,
)
from hermes.services.release_tags import tag_candidate, tag_images
from hermes.services.rollback import RollbackRequest, open_rollback, was_rolled_back
from hermes.services.smoke import SmokeResult, run_smoke

__all__ = ["register"]


def _automation(args: argparse.Namespace) -> tuple[PullRequests, HermesRepoConfig, str] | None:
    token = os.environ.get("HERMES_TOKEN")
    if not token:
        sys.stderr.write("✗ HERMES_TOKEN ausente: PR aberto com GITHUB_TOKEN não dispara o CI.\n")
        return None
    slug = os.environ["GITHUB_REPOSITORY"]
    config = repo_config(args, *org_text(args, slug))
    prs = PullRequests(GitHubClient(token), slug)
    return prs, config, os.environ.get("GITHUB_REF_NAME", "main")


def _brand(args: argparse.Namespace) -> Brand:
    slug = os.environ.get("GITHUB_REPOSITORY", "local/repo")
    return brand(*org_text(args, slug), slug)


def _registry_auth() -> tuple[str, str] | None:
    token = os.environ.get("GITHUB_TOKEN")
    return (os.environ.get("GITHUB_ACTOR", "hermes"), token) if token else None


def _load_report(path: Path) -> HermesReport | None:
    if not path.is_file():
        return None
    return HermesReport.model_validate_json(path.read_text(encoding="utf-8"))


def _save_report(
    path: Path, report: HermesReport | None, smoke: list[SmokeEntry], lines: list[str]
) -> None:
    """Acrescenta smoke e ações ao relatório do commit (que o workflow publica depois)."""
    if report is None:
        return
    updated = report.model_copy(update={"smoke": tuple(smoke), "delivery": tuple(lines)})
    write_output(path, updated.model_dump_json(by_alias=True, indent=2) + "\n")


def _hooks(
    args: argparse.Namespace,
    auto: tuple[PullRequests, HermesRepoConfig, str],
    head: str,
    outbox: Outbox,
) -> tuple[PromoteHooks, list[SmokeEntry]]:
    prs, config, base = auto
    repo, identity = GitRepo(args.repo), _brand(args)
    collected: list[SmokeEntry] = []

    def announce(env: str) -> Announce:
        return lambda found: outbox.add(released(env, found))

    def smoke(env: str, digests: dict[str, tuple[str, str]]) -> list[SmokeResult]:
        results = run_smoke(args.repo, env, digests, config.alvos.smoke, _registry_auth())
        collected.extend(
            SmokeEntry(target=r.target, environment=env, ok=r.ok, detail=r.detail) for r in results
        )
        return results

    hooks = PromoteHooks(
        smoke=smoke,
        rollback=lambda env, targets, reason: open_rollback(
            prs,
            repo,
            RollbackRequest(
                env, targets, reason, head, base, identity, outbox, f"smoke falhou em {env.name}"
            ),
        ),
        was_rolled_back=lambda env: was_rolled_back(repo, head, env),
        tag_candidate=_tagger(args, prs, base),
        release=lambda env, number: _release(
            args.repo, prs, release_items(Worktree(args.repo), env, number), announce(env)
        ),
        release_hotfix=lambda env, number: _release(
            args.repo, prs, hotfix_release_items(Worktree(args.repo), env, number), announce(env)
        ),
    )
    return hooks, collected


def _release(
    root: Path,
    prs: PullRequests,
    found: tuple[list[ReleaseItem], list[str]],
    announce: Announce | None = None,
) -> list[str]:
    """Liberação da candidata ou do hotfix que entrou em produção (tags e Release)."""
    tree, repo = Worktree(root), GitRepo(root)
    items, notes = found
    units = [t.id for t in discover_targets(tree.list_files())]
    tagger = partial(tag_images, root, auth=_registry_auth())
    releases = Releases(prs.gh, prs.repo)
    return notes + publish_release(releases, repo, tagger, items, units, announce)


def _tagger(args: argparse.Namespace, prs: PullRequests, base: str) -> Tagger:
    """Grava ``rc.<N>``; a etiqueta só acompanha candidata que ainda não está na main."""
    on_main = partial(prs.file_exists, base)
    return lambda found: tag_candidate(args.repo, found, _registry_auth(), on_main)


def _main_config_text(args: argparse.Namespace) -> str | None:
    """hermes.yml da main (a entrega roda depois do merge: o checkout é confiável)."""
    path = Path(args.repo) / "hermes.yml"
    return path.read_text(encoding="utf-8") if path.is_file() else None


def _promote_on_demand(args: argparse.Namespace) -> int:
    """Promoção pedida à mão: abre o mesmo PR da cadeia automática para ``--ambiente``."""
    auto = _automation(args)
    if auto is None:
        return ExitCode.INFRASTRUCTURE_ERROR
    prs, config, base = auto
    slug = os.environ.get("GITHUB_REPOSITORY", "local/repo")
    dev, _ = dev_mode(*org_text(args, slug), _main_config_text(args))
    actor = os.environ.get("GITHUB_ACTOR", "") or "desconhecido"
    outbox = outbox_for(args, slug, config)
    ctx = ReleaseContext(
        head_sha=GitRepo(args.repo).resolve("HEAD"),
        base_branch=base,
        dev_mode=dev,
        paused=tuple(config.ciclo.entrega.pausar),
        brand=_brand(args),
        requested=ManualRequest(actor, args.motivo or ""),
        targets=requested_targets(args.target),
        outbox=outbox,
    )
    tagger = _tagger(args, prs, base)
    result = promote_on_demand(prs, Worktree(args.repo), config, ctx, args.ambiente, tagger)
    out = sys.stdout if result.code is ExitCode.PASS else sys.stderr
    prefix = "" if result.code is ExitCode.PASS else "✗ "
    out.write("".join(f"{prefix}{line}\n" for line in result.lines))
    _write_lines(flush(args, outbox, slug))
    return result.code


def _promote_line(args: argparse.Namespace, event: LineEvent) -> int:
    """Push da linha de manutenção: abre o PR urgente para a main (ADR 0026)."""
    token, slug = os.environ.get("HERMES_TOKEN"), os.environ["GITHUB_REPOSITORY"]
    report = _load_report(args.report)
    if not event.is_push or event.line is None or report is None:
        _write_lines(["linha de manutenção: nada a entregar neste evento"])
        return ExitCode.PASS
    if not token:
        sys.stderr.write("✗ HERMES_TOKEN ausente: PR aberto com GITHUB_TOKEN não dispara o CI.\n")
        return ExitCode.INFRASTRUCTURE_ERROR
    outbox, facts = outbox_for(args, slug, event.config), event.facts
    paused = tuple(event.config.ciclo.entrega.pausar)
    ctx = ReleaseContext(
        facts.head_sha, facts.default_branch, False, paused, _brand(args), outbox=outbox
    )
    data = HotfixInput(event.config, report, ctx, from_sha=event.main)
    prs = PullRequests(GitHubClient(token), slug)
    lines = open_line_hotfix(prs, event.line, data, facts.default_branch)
    lines += flush(args, outbox, slug)
    _save_report(args.report, report, [], lines)
    _write_lines(lines)
    return ExitCode.PASS


def _promote(args: argparse.Namespace) -> int:
    if args.ambiente:
        return _promote_on_demand(args)
    if os.environ.get("GITHUB_EVENT_NAME"):
        facts = event_facts(args)
        slug = os.environ.get("GITHUB_REPOSITORY", "local/repo")
        on_line = facts.line_branch is not None
        event = line_event(args, facts, org_text(args, slug)) if on_line else None
        if event is not None:
            return _promote_line(args, event)
    auto = _automation(args)
    if auto is None:
        return ExitCode.INFRASTRUCTURE_ERROR
    prs, config, base = auto
    facts, repo = event_facts(args), GitRepo(args.repo)
    report = _load_report(args.report)
    slug = os.environ.get("GITHUB_REPOSITORY", "local/repo")
    outbox = outbox_for(args, slug, config)
    hooks, smoke = _hooks(args, auto, facts.head_sha, outbox)
    dev, _ = dev_mode(*org_text(args, slug), _main_config_text(args))
    changed = changed_files(args, facts)
    subject = repo.subject(facts.head_sha)
    data = PromoteInput(config, facts, report, changed, base, subject, dev, _brand(args), outbox)
    try:
        lines = promote(prs, Worktree(args.repo), data, hooks)
    except SmokeUnavailableError as exc:
        # A falha do job vira o aviso "falha" no hermes status; aqui só o que já aconteceu.
        sys.stderr.write(f"✗ infraestrutura: smoke não pôde rodar; nada promovido.\n{exc}\n")
        _write_lines(flush(args, outbox, slug))
        _save_report(args.report, report, smoke, ["smoke indisponível: nada promovido"])
        return ExitCode.INFRASTRUCTURE_ERROR
    lines += flush(args, outbox, slug)
    _save_report(args.report, report, smoke, lines)
    _write_lines(lines)
    return ExitCode.PASS


def _write_lines(lines: list[str]) -> None:
    """Uma linha por ação; no Actions, avisos (``⚠``) também viram anotação do run."""
    annotate = bool(os.environ.get("GITHUB_ACTIONS"))
    for line in lines:
        warn = annotate and line.startswith("⚠")
        sys.stdout.write(f"::warning title=Hermes::{line[1:].strip()}\n" if warn else line + "\n")


def _rollback(args: argparse.Namespace) -> int:
    auto = _automation(args)
    if auto is None:
        return ExitCode.INFRASTRUCTURE_ERROR
    prs, config, base = auto
    env = next((e for e in env_specs(config) if e.name == args.ambiente), None)
    if env is None:
        sys.stderr.write(f"✗ ambiente '{args.ambiente}' não existe no hermes.yml\n")
        return ExitCode.CONFIG_ERROR
    repo = GitRepo(args.repo)
    head = repo.resolve("HEAD")
    slug = os.environ.get("GITHUB_REPOSITORY", "local/repo")
    outbox = outbox_for(args, slug, config)
    req = RollbackRequest(env, args.target or [], args.motivo, head, base, _brand(args), outbox)
    lines = open_rollback(prs, repo, req)
    _write_lines(lines + flush(args, outbox, slug))
    return ExitCode.PASS


def register(sub: Any) -> None:
    """Adiciona ``promote`` e ``rollback`` ao parser do ``hermes``."""
    promote_cmd = sub.add_parser("promote")
    promote_cmd.set_defaults(handler=_promote)
    promote_cmd.add_argument("--repo", type=Path, default=Path())
    promote_cmd.add_argument("--base", help="só local: base de comparação")
    promote_cmd.add_argument("--head", default="HEAD", help="só local")
    promote_cmd.add_argument("--report", type=Path, default=Path("hermes-report.json"))
    promote_cmd.add_argument("--ambiente", help="sob demanda: ambiente de destino")
    promote_cmd.add_argument(
        "--target", action="append", help="sob demanda: repita ou separe por vírgula"
    )
    promote_cmd.add_argument("--motivo", help="sob demanda: vai para o PR")
    rollback_cmd = sub.add_parser("rollback")
    rollback_cmd.set_defaults(handler=_rollback)
    rollback_cmd.add_argument("--repo", type=Path, default=Path())
    rollback_cmd.add_argument("--ambiente", required=True)
    rollback_cmd.add_argument("--target", action="append", help="repita para vários")
    rollback_cmd.add_argument("--motivo", default="rollback solicitado manualmente")
