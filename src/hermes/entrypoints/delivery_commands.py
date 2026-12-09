"""Comandos de entrega: ``hermes promote`` e ``hermes rollback``.

O ``promote`` sem ``--ambiente`` roda depois do ``hermes ci`` e do ``hermes assinar``, num job
próprio, e grava no ``hermes-report.json`` o smoke e as ações tomadas, para o
portal mostrar o que aconteceu naquele commit. Com ``--ambiente``, é a promoção
sob demanda (workflow ``hermes-promover``).
"""

import argparse
import json
import os
import sys
from collections.abc import Sequence
from dataclasses import dataclass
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
from hermes.domain.deployments import NotDeployed
from hermes.domain.findings import ExitCode
from hermes.domain.notifications import released
from hermes.domain.overlay_images import ImageRef
from hermes.domain.quarantine import Quarantine
from hermes.domain.targets import discover_targets
from hermes.domain.trail import stages
from hermes.entrypoints.delivery_context import (
    check_reader,
    delivered_reader,
    deploy_confirmer,
    main_state,
)
from hermes.entrypoints.event_context import (
    brand,
    changed_files,
    dev_history,
    dev_mode,
    event_facts,
    eyes_mode,
    org_text,
    repo_config,
)
from hermes.entrypoints.maintenance_context import LineEvent, line_event
from hermes.entrypoints.notify_commands import flush, outbox_for
from hermes.entrypoints.repository import base_branch, repo_slug
from hermes.entrypoints.signing_commands import checked_report
from hermes.entrypoints.tokens import automation_token
from hermes.services.candidate import ReleaseContext, Tagger
from hermes.services.catch_up import CatchUp, catch_up
from hermes.services.four_eyes import Eyes
from hermes.services.hotfix_pr import HotfixInput
from hermes.services.main_state import MainState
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
from hermes.services.quarantine import load_quarantine
from hermes.services.release import (
    Announce,
    ReleaseItem,
    hotfix_release_items,
    publish_release,
    release_items,
    tag_lookup,
)
from hermes.services.release_tags import tag_candidate, tag_images
from hermes.services.report_trust import ReportRefusedError
from hermes.services.rollback import (
    ALL_TARGETS,
    RollbackRequest,
    open_rollback,
    rollback_problem,
    was_rolled_back,
)
from hermes.services.smoke import SmokeRequest, SmokeResult, run_smoke
from hermes.services.trail import refresh_trails

__all__ = ["register"]


@dataclass(frozen=True)
class _Auto:
    """O que a automação usa: PRs com o token aceito, a config e a branch base."""

    prs: PullRequests
    config: HermesRepoConfig
    base: str
    state: MainState
    quarantine: Quarantine
    notes: tuple[str, ...] = ()


def _automation(args: argparse.Namespace, sha: str = "HEAD") -> _Auto | ExitCode:
    """Token, e a configuração e a quarentena da ponta atual da branch padrão: a execução pode ser
    antiga (``services/main_state``)."""
    slug = repo_slug(args)
    granted = automation_token(slug)
    if isinstance(granted, ExitCode):
        return granted
    base = base_branch(args)
    state = main_state(args, sha, base)
    config = repo_config(
        args, *org_text(args, slug), base_text=state.repo.read_file(state.tip, "hermes.yml")
    )
    prs = PullRequests(GitHubClient(granted.token), slug, requested_by=_requesters())
    notes = (granted.warning,) if granted.warning else ()
    quarantine = load_quarantine(state.repo, state.tip)
    return _Auto(prs, config, base, state, quarantine, notes)


def _requesters() -> tuple[str, ...]:
    """Quem disparou à mão (e quem reexecutou), para o rodapé dos commits (ADR 0030)."""
    if os.environ.get("GITHUB_EVENT_NAME") != "workflow_dispatch":
        return ()
    names = (os.environ.get(n, "") for n in ("GITHUB_ACTOR", "GITHUB_TRIGGERING_ACTOR"))
    return tuple(dict.fromkeys(n for n in names if n))


def _off_default_branch() -> bool:
    """Disparo manual fora da branch padrão: recusado (o código e a config não são revisados)."""
    path = os.environ.get("GITHUB_EVENT_PATH")
    if os.environ.get("GITHUB_EVENT_NAME") != "workflow_dispatch" or not path:
        return False
    event = json.loads(Path(path).read_text(encoding="utf-8"))
    default = event.get("repository", {}).get("default_branch")
    if default and os.environ.get("GITHUB_REF") == f"refs/heads/{default}":
        return False
    sys.stderr.write(f"✗ rode a partir da branch padrão ({default})\n")
    return True


def _brand(args: argparse.Namespace) -> Brand:
    slug = repo_slug(args)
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
    auto: _Auto,
    head: str,
    outbox: Outbox,
    unconfirmed: list[NotDeployed],
) -> tuple[PromoteHooks, list[SmokeEntry]]:
    prs, config, base = auto.prs, auto.config, auto.base
    repo, identity = GitRepo(args.repo), _brand(args)
    collected: list[SmokeEntry] = []

    def announce(env: str) -> Announce:
        return lambda found: outbox.add(released(env, found))

    def smoke(env: str, digests: dict[str, ImageRef]) -> list[SmokeResult]:
        ask = SmokeRequest(args.repo, env, digests, config.alvos.smoke, _registry_auth())
        results = run_smoke(ask)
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
                env,
                targets,
                reason,
                auto.state.tip,
                base,
                identity,
                outbox,
                f"smoke falhou em {env.name}",
                auto.quarantine,
            ),
        ),
        was_rolled_back=lambda env: was_rolled_back(repo, head, env),
        delivered=delivered_reader(prs.repo, prs),
        tag_candidate=_tagger(args, prs, base),
        release=lambda env, number: _release(
            args.repo, prs, release_items(Worktree(args.repo), env, number), announce(env)
        ),
        release_hotfix=lambda env, number: _release(
            args.repo, prs, hotfix_release_items(Worktree(args.repo), env, number), announce(env)
        ),
        confirm=deploy_confirmer(repo_slug(args), prs, auto.state, base, unconfirmed),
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


def _main_config_text(auto: _Auto) -> str | None:
    """hermes.yml da ponta da branch padrão."""
    return auto.state.repo.read_file(auto.state.tip, "hermes.yml")


def _dev_mode(args: argparse.Namespace, slug: str, auto: _Auto) -> bool:
    """Modo desenvolvimento pela ponta da branch padrão."""
    history = dev_history(args, auto.state.tip)
    return dev_mode(*org_text(args, slug), _main_config_text(auto), history)[0]


def _promote_on_demand(args: argparse.Namespace) -> int:
    """Promoção pedida à mão: abre o mesmo PR da cadeia automática para ``--ambiente``."""
    if _off_default_branch():
        return ExitCode.BLOCKED_BY_POLICY
    auto = _automation(args)
    if isinstance(auto, ExitCode):
        return auto
    prs, config, base = auto.prs, auto.config, auto.base
    _write_lines(list(auto.notes))
    slug = repo_slug(args)
    dev = _dev_mode(args, slug, auto)
    actor = os.environ.get("GITHUB_ACTOR", "") or "desconhecido"
    outbox = outbox_for(args, slug, config)
    ctx = ReleaseContext(
        head_sha=auto.state.tip,
        base_branch=base,
        dev_mode=dev,
        paused=tuple(config.ciclo.entrega.pausar),
        brand=_brand(args),
        requested=ManualRequest(actor, args.motivo or ""),
        targets=requested_targets(args.target),
        outbox=outbox,
        state=auto.state.at(auto.state.tip),
        quarantine=auto.quarantine,
        tags=tag_lookup(Releases(prs.gh, prs.repo), GitRepo(args.repo)),
        path=stages(env_specs(config)),
    )
    tagger = _tagger(args, prs, base)
    result = promote_on_demand(prs, auto.state.tree, config, ctx, args.ambiente, tagger)
    out = sys.stdout if result.code is ExitCode.PASS else sys.stderr
    prefix = "" if result.code is ExitCode.PASS else "✗ "
    out.write("".join(f"{prefix}{line}\n" for line in result.lines))
    _write_lines(flush(args, outbox, slug))
    return result.code


def _promote_line(args: argparse.Namespace, event: LineEvent) -> int:
    """Push da linha de manutenção: abre o PR urgente para a main (ADR 0026)."""
    slug = repo_slug(args)
    if not event.is_push or event.line is None:
        _write_lines(["linha de manutenção: nada a entregar neste evento"])
        return ExitCode.PASS
    report = checked_report(args.report, event.facts)
    granted = automation_token(slug)
    if isinstance(granted, ExitCode):
        return granted
    outbox, facts = outbox_for(args, slug, event.config), event.facts
    paused = tuple(event.config.ciclo.entrega.pausar)
    ctx = ReleaseContext(
        facts.head_sha, facts.default_branch, False, paused, _brand(args), outbox=outbox
    )
    data = HotfixInput(event.config, report, ctx, from_sha=event.main)
    prs = PullRequests(GitHubClient(granted.token), slug)
    lines = [granted.warning] if granted.warning else []
    lines += open_line_hotfix(prs, event.line, data, facts.default_branch)
    lines += flush(args, outbox, slug)
    _save_report(args.report, report, [], lines)
    _write_lines(lines)
    return ExitCode.PASS


def _promote(args: argparse.Namespace) -> int:
    try:
        return _run_promote(args)
    except ReportRefusedError as exc:
        sys.stderr.write(f"✗ nada promovido: {exc}\n")
        return ExitCode.BLOCKED_BY_POLICY


def _run_promote(args: argparse.Namespace) -> int:
    if args.ambiente:
        return _promote_on_demand(args)
    if os.environ.get("GITHUB_EVENT_NAME"):
        facts = event_facts(args)
        slug = repo_slug(args)
        on_line = facts.line_branch is not None
        event = line_event(args, facts, org_text(args, slug)) if on_line else None
        if event is not None:
            return _promote_line(args, event)
    facts, repo = event_facts(args), GitRepo(args.repo)
    in_ci = bool(os.environ.get("GITHUB_EVENT_NAME"))
    if in_ci and not facts.trusted:
        _write_lines(["evento não confiável: só push na branch padrão promove"])
        return ExitCode.PASS
    report = checked_report(args.report, facts) if in_ci else _load_report(args.report)
    auto = _automation(args, facts.head_sha)
    if isinstance(auto, ExitCode):
        return auto
    prs, config, base = auto.prs, auto.config, auto.base
    slug = repo_slug(args)
    outbox = outbox_for(args, slug, config)
    unconfirmed: list[NotDeployed] = []
    hooks, smoke = _hooks(args, auto, facts.head_sha, outbox, unconfirmed)
    dev = _dev_mode(args, slug, auto)
    changed = changed_files(args, facts)
    subject = repo.subject(facts.head_sha)
    eyes = Eyes(eyes_mode(*org_text(args, slug)))
    data = PromoteInput(
        config,
        facts,
        report,
        changed,
        base,
        subject,
        dev,
        _brand(args),
        outbox,
        eyes,
        auto.state,
        auto.quarantine,
        tag_lookup(Releases(prs.gh, prs.repo), repo),
    )
    tree = auto.state.tree
    try:
        lines = [*auto.notes, *promote(prs, tree, data, hooks)]
        blocked = len(unconfirmed)  # a retomada de commits antigos só avisa (ADR 0028)
        lines += catch_up(prs, tree, data, hooks, CatchUp(check_reader(slug, prs)))
        # Caminho até produção no PR de código (Fase C): só informa, nunca bloqueia.
        trail_envs = env_specs(config)
        lines += refresh_trails(prs, repo, auto.state.tip, trail_envs, _brand(args), unconfirmed)
    except SmokeUnavailableError as exc:
        # A falha do job vira o aviso "falha" no hermes status; aqui só o que já aconteceu.
        sys.stderr.write(f"✗ infraestrutura: smoke não pôde rodar; nada promovido.\n{exc}\n")
        _write_lines(flush(args, outbox, slug))
        _save_report(
            args.report, report, smoke, [*auto.notes, "smoke indisponível: nada promovido"]
        )
        return ExitCode.INFRASTRUCTURE_ERROR
    lines += flush(args, outbox, slug)
    _save_report(args.report, report, smoke, lines)
    _write_lines(lines)
    # DPL001: a etapa não aconteceu; a falha deixa a retomada refazê-la no próximo push.
    return ExitCode.CHECK_FAILED if blocked else ExitCode.PASS


def _write_lines(lines: list[str]) -> None:
    """Uma linha por ação; no Actions, avisos (``⚠``) também viram anotação do run."""
    annotate = bool(os.environ.get("GITHUB_ACTIONS"))
    for line in lines:
        warn = annotate and line.startswith("⚠")
        sys.stdout.write(f"::warning title=Hermes::{line[1:].strip()}\n" if warn else line + "\n")


def _stale_request(state: MainState, env: str, targets: Sequence[str]) -> str | None:
    """Reexecutar um disparo antigo voltaria o ambiente outra vez: recusa se ele já mudou."""
    moved = state.overtaken(env)
    if not (moved & set(targets) if targets else moved):
        return None
    return f"{env} mudou depois deste pedido: dispare o hermes-rollback de novo para o estado atual"


def _rollback(args: argparse.Namespace) -> int:
    if _off_default_branch():
        return ExitCode.BLOCKED_BY_POLICY
    auto = _automation(args)
    if isinstance(auto, ExitCode):
        return auto
    prs, config, base = auto.prs, auto.config, auto.base
    env = next((e for e in env_specs(config) if e.name == args.ambiente), None)
    if env is None:
        sys.stderr.write(f"✗ ambiente '{args.ambiente}' não existe no hermes.yml\n")
        return ExitCode.CONFIG_ERROR
    state, targets = auto.state, requested_targets(args.target)
    slug = repo_slug(args)
    outbox = outbox_for(args, slug, config)
    req = RollbackRequest(
        env,
        targets,
        args.motivo,
        state.tip,
        base,
        _brand(args),
        outbox,
        quarantine=auto.quarantine,
        digest=args.digest or None,
    )
    problem = _stale_request(state, env.name, [t for t in targets if t != ALL_TARGETS])
    problem = problem or rollback_problem(state.repo, state.tip, req)
    if problem is not None:
        sys.stderr.write(f"✗ {problem}\n")
        return ExitCode.BLOCKED_BY_POLICY
    lines = open_rollback(prs, state.repo, req)
    _write_lines([*auto.notes, *lines, *flush(args, outbox, slug)])
    return ExitCode.PASS


def register(sub: Any) -> None:
    """Adiciona ``promote`` e ``rollback`` ao parser do ``hermes``."""
    promote_cmd = sub.add_parser(
        "promote", help="abre ou atualiza o PR de promoção para o próximo ambiente"
    )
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
    rollback_cmd = sub.add_parser(
        "rollback", help="abre o PR que devolve o ambiente à imagem anterior"
    )
    rollback_cmd.set_defaults(handler=_rollback)
    rollback_cmd.add_argument("--repo", type=Path, default=Path())
    rollback_cmd.add_argument("--ambiente", required=True)
    rollback_cmd.add_argument(
        "--target",
        action="append",
        help="repita ou separe por vírgula (vazio = os da última promoção; * = todos)",
    )
    rollback_cmd.add_argument(
        "--digest", help="digest já usado no ambiente (sha256:...); exige um target"
    )
    rollback_cmd.add_argument("--motivo", default="rollback solicitado manualmente")
