"""Comandos de plataforma: ``hermes ci``, ``hermes status`` e ``hermes setup org``.

Lêem o ambiente do GitHub Actions (``GITHUB_*``) e delegam aos serviços.
"""

import argparse
import json
import os
import sys
from datetime import UTC, date, datetime
from functools import partial
from pathlib import Path
from typing import Any

from hermes.adapters.containers import ContainerInfraError
from hermes.adapters.git import GitError, GitRepo
from hermes.adapters.github import GitHubClient, GitHubError, client_from_env
from hermes.adapters.github_prs import PullRequests
from hermes.adapters.github_releases import Releases
from hermes.adapters.worktree import Worktree, write_output
from hermes.adapters.yaml_loader import ContractError
from hermes.contracts.report import HermesReport
from hermes.domain.branch_protection import LINE_CHECK
from hermes.domain.ci_event import DELIVERED, EventFacts, delivers, needs_verdict
from hermes.domain.commits import title_finding
from hermes.domain.findings import ExitCode, Finding
from hermes.domain.freeze import PrIdentity
from hermes.domain.gate_jobs import JOB_GATES, POLICY_JOB
from hermes.domain.hotfix import is_hermes_hotfix
from hermes.domain.levels import Gate
from hermes.domain.org_setup import REQUIRED_CHECK
from hermes.domain.tokens import fallback_warning
from hermes.entrypoints.actions_log import planned_gates, print_evidence
from hermes.entrypoints.database_context import database_config_findings, database_pr_findings
from hermes.entrypoints.event_context import (
    brand,
    changed_files,
    dev_history,
    dev_mode,
    event_facts,
    governance_findings,
    org_text,
    repo_config,
    run_url,
    trusted_repo_text,
)
from hermes.entrypoints.exec_context import exec_options
from hermes.entrypoints.live_pr import live_facts
from hermes.entrypoints.loosening_context import cycle_loosening, org_approvers
from hermes.entrypoints.maintenance_context import (
    LineEvent,
    is_proven_rollback,
    line_checks_enabled,
    line_event,
    line_gate,
    main_regressions,
)
from hermes.entrypoints.notify_commands import notify_failure
from hermes.entrypoints.production_context import (
    code_history,
    delivery_eyes,
    environment_changes,
)
from hermes.entrypoints.quarantine_commands import pr_quarantine_findings
from hermes.entrypoints.repository import repo_slug
from hermes.entrypoints.signing_commands import engine_repo, write_job_outputs
from hermes.entrypoints.tokens import pull_requests, setup_token_problem
from hermes.entrypoints.trunk_context import trunk_pr_findings
from hermes.services.app_setup import REFUSED
from hermes.services.approvals import ProductionChange, production_findings
from hermes.services.ci_run import CiContext, run_ci
from hermes.services.freeze import FreezeCheck, frozen_environment_findings
from hermes.services.hotfix_rules import HotfixCheck, hotfix_findings, overdue_warning
from hermes.services.infra import aborted_report, infra_finding
from hermes.services.org_setup import apply_steps, plan_setup
from hermes.services.production_render import RenderOutcome
from hermes.services.release import tag_lookup
from hermes.services.release_policy import ReleaseCheck, release_findings
from hermes.services.report_markdown import COMMENT_MARKER, gate_markdown, report_markdown
from hermes.services.setup_step import Step
from hermes.services.status_text import status_text
from hermes.services.team_approvers import team_warning
from hermes.services.validation import config_error, load_org

__all__ = ["register"]

OrgText = tuple[str | None, str]
"""Conteúdo do hermes-org.yml (ou ``None``) e de onde veio."""


def _approval_findings(
    args: argparse.Namespace,
    facts: EventFacts,
    slug: str,
    dev_mode: bool,
    org: OrgText,
    render: RenderOutcome,
) -> list[Finding]:
    if facts.pr_number is None or not os.environ.get("GITHUB_TOKEN"):
        return []
    prs = pull_requests(slug)
    changed, repo, tree = changed_files(args, facts), GitRepo(args.repo), Worktree(args.repo)
    base = facts.base_sha or facts.head_sha
    pr = PrIdentity(facts.pr_number, facts.pr_title, facts.pr_branch)
    base_files, read_base = frozenset(repo.list_files(base)), partial(repo.read_file, base)
    # Aprovadores e ambientes vêm da base: o PR não aprova a si mesmo trocando o hermes.yml.
    config = repo_config(args, *org, base_text=read_base("hermes.yml"))
    gate = line_gate(args, facts, prs, org)
    history = code_history(args, base, org)
    prod = {e.nome for e in config.ciclo.ambientes if e.producao}
    eyes = delivery_eyes(prs, history, prod, changed, render)
    author = facts.pr_author or prs.author_and_reviews(facts.pr_number)[0]
    hotfix = hotfix_findings(
        prs,
        HotfixCheck(
            pr,
            author,
            changed,
            base_files,
            read_base,
            tree.read,
            datetime.now(UTC),
            dev_mode,
            gate,
            eyes,
        ),
    )
    check = ReleaseCheck(
        config=config,
        pr_number=facts.pr_number,
        changed=changed,
        base_files=base_files,
        head_files=frozenset(tree.list_files()),
        read_base=read_base,
        read_head=tree.read,
        dev_mode=dev_mode,
        hotfix_digests=hotfix.allowed,
        history=history,
        rendered=render.refs,
        tags=tag_lookup(Releases(prs.gh, prs.repo), GitRepo(args.repo)),
    )
    # O PR urgente de hotfix troca a aprovação de produção (PRD001) pela de hotfix (HOT006).
    production = (
        []
        if is_hermes_hotfix(pr)
        else production_findings(
            prs,
            config,
            facts.pr_number,
            changed,
            dev_mode,
            ProductionChange(render.environments, eyes),
        )
    )
    rollback = is_proven_rollback(args, facts)
    lost = [] if rollback else main_regressions(args, check, hotfix.allowed, gate is not None)
    loosened = cycle_loosening(args, facts, prs, org)
    found = [*hotfix.findings, *production, *release_findings(prs, check), *lost, *loosened]
    readable = prs.reads_teams
    return [*found, *team_warning(config, found, readable, org_approvers(org))]


def _overdue_findings(args: argparse.Namespace, facts: EventFacts) -> list[Finding]:
    """Fora de PR (push, agendado), o pós-mortem vencido aparece como aviso (HOT005)."""
    if facts.pr_number is not None:
        return []
    tree = Worktree(args.repo)
    return overdue_warning(tree.read, tree.list_files(), datetime.now(UTC))


def _freeze_findings(
    args: argparse.Namespace, facts: EventFacts, render: RenderOutcome
) -> list[Finding]:
    if facts.pr_number is None or facts.base_sha is None:
        return []
    check = FreezeCheck(
        pr=PrIdentity(facts.pr_number, facts.pr_title, facts.pr_branch),
        changed=changed_files(args, facts),
        read_base=partial(GitRepo(args.repo).read_file, facts.base_sha),
        read_head=Worktree(args.repo).read,
        rollback=partial(is_proven_rollback, args, facts),
        rendered=render.touched,
    )
    return frozen_environment_findings(check)


def _line_findings(line: LineEvent, prs: PullRequests) -> list[Finding]:
    found = line.findings(prs)
    return [*found, *team_warning(line.config, found, prs.reads_teams)]


def _ci(args: argparse.Namespace) -> int:
    """``hermes ci``. Se a avaliação não termina, o relatório sai com o motivo (o portal e o
    comentário do PR dependem dele) e o erro segue para o código de saída de sempre."""
    try:
        return _evaluate(args)
    except (GitError, GitHubError, ContainerInfraError) as exc:
        _write_aborted(args, infra_finding("hermes ci", str(exc)))
        raise
    except (ContractError, FileNotFoundError, ValueError) as exc:
        fix = "Corrija a configuração indicada na mensagem."
        _write_aborted(args, config_error("CFG001", str(exc), fix, "."))
        raise


def _evaluated_sha(args: argparse.Namespace) -> str:
    """Commit avaliado (head do PR); se nem o evento puder ser lido, o do job."""
    try:
        return event_facts(args).head_sha
    except (GitError, GitHubError, OSError, KeyError, ValueError):
        return os.environ.get("GITHUB_SHA", "")


def _write_aborted(args: argparse.Namespace, finding: Finding) -> None:
    sha = _evaluated_sha(args)
    event = os.environ.get("GITHUB_EVENT_NAME", "")
    slug = os.environ.get("GITHUB_REPOSITORY", "local/repo")
    report = aborted_report(slug, sha, event, args.engine_ref, run_url(), finding)
    if report is not None:
        write_output(args.report, report.model_dump_json(by_alias=True, indent=2) + "\n")
        summary = os.environ.get("GITHUB_STEP_SUMMARY")
        if summary:
            write_output(Path(summary), report_markdown(report), append=True)


def _rules(
    args: argparse.Namespace, facts: EventFacts, line: LineEvent | None, org: OrgText, slug: str
) -> tuple[RenderOutcome, tuple[Finding, ...]]:
    """Render da produção e as regras do evento (governança, aprovações, título...).

    Num job de gate (ADR 0032), as regras são do job ``politica``: só a assinatura precisa do
    render, e só o ``build`` precisa das regras (a linha publica só sem bloqueio).
    """
    gate = getattr(args, "gate", None)
    if gate not in {None, POLICY_JOB, Gate.BUILD.value}:
        wants = gate == Gate.SIGNATURE.value and line is None
        return (environment_changes(args, facts, org) if wants else RenderOutcome()), ()
    trusted = line.main_text if line else trusted_repo_text(args, facts)
    history = dev_history(args, line.main if line else facts.base_sha)
    dev, dev_findings = dev_mode(*org, trusted, history)
    title = title_finding(facts.pr_title, facts.pr_branch)
    render = RenderOutcome() if line else environment_changes(args, facts, org)
    approvals = (
        _line_findings(line, pull_requests(slug))
        if line
        else _approval_findings(args, facts, slug, dev, org, render)
    )
    if line is None:
        approvals += pr_quarantine_findings(args, facts, org, dev)
    frozen = [*_freeze_findings(args, facts, render), *_overdue_findings(args, facts)]
    governed = governance_findings(*org, slug)
    titled = (title,) if title else ()
    # Só no job politica (ou tudo junto): é ele que tem statuses: read (ADR 0035); banco, 0037.
    trunk = (
        [
            *trunk_pr_findings(args, facts, org, trusted, partial(_check_state, slug)),
            *database_pr_findings(args, facts, org, trusted),
            *database_config_findings(args.repo, org, trusted),
        ]
        if gate in {None, POLICY_JOB}
        else []
    )
    found = (*dev_findings, *governed, *approvals, *frozen, *render.findings, *titled, *trunk)
    return render, found


def _check_state(slug: str, sha: str, context: str) -> str | None:
    """Status do commit (TBD003). Sem token, ``GitHubError``: a main fica "não se sabe"."""
    return PullRequests(client_from_env(), slug).check_state(sha, context)


def _evaluate(args: argparse.Namespace) -> int:
    slug = os.environ.get("GITHUB_REPOSITORY", "local/repo")
    org, org_source = org_text(args, slug)
    floor, policy = load_org(org, org_source)
    facts = live_facts(args, event_facts(args))
    line = line_event(args, facts, (org, org_source))
    trusted = line.main_text if line else trusted_repo_text(args, facts)
    render, extra = _rules(args, facts, line, (org, org_source), slug)
    line_ok = line is not None and line.may_publish(extra)
    banco = ((org, org_source), trusted)
    exec_opts = exec_options(args, facts, engine_repo(org, org_source), banco, line_ok)
    ctx = CiContext(
        slug,
        facts,
        args.engine_ref,
        run_url(),
        floor,
        policy,
        exec_opts,
        extra,
        line.run() if line else None,
        line_checks_enabled(trusted, (org, org_source)),
        render.verify,
        args.gate,
        print_evidence,
    )
    report = run_ci(GitRepo(args.repo), Worktree(args.repo), ctx, date.today())
    write_output(args.report, report.model_dump_json(by_alias=True, indent=2) + "\n")
    delivering = delivers(facts, line is not None)
    outputs = {"entregar": str(delivering).lower()}
    if args.gate == POLICY_JOB:
        outputs["gates"] = planned_gates(report, delivering)
    write_job_outputs(args.report, **outputs)
    identity = brand(org, org_source, slug)
    markdown = (
        gate_markdown(report, args.gate, identity)
        if args.gate
        else report_markdown(report, identity)
    )
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    write_output(Path(summary), markdown, append=True) if summary else sys.stdout.write(markdown)
    return int(report.exit_code)


def _lines_on(args: argparse.Namespace, gh: GitHubClient, slug: str, facts: EventFacts) -> bool:
    """Evento de linha, com as linhas ligadas na main?

    Se sim, o ``hermes status`` publica ``Hermes CI`` e ``Hermes Linha``. O segundo é exigido pelo
    ruleset das linhas: um engine que não as conhece nunca o publica, e o merge fica bloqueado
    (falha fechada, como no ADR 0006)."""
    if facts.line_branch is None:
        return False
    main = gh.read_file(slug, "hermes.yml")
    return line_checks_enabled(main[0] if main else None, org_text(args, slug))


def _contexts(facts: EventFacts, lines: bool) -> list[str]:
    """Status a publicar. O status é por commit, e o mesmo commit pode ser head de PRs para bases
    diferentes: só o avaliado contra a branch padrão (ou uma linha ligada) publica, porque quem
    governa a avaliação é a base."""
    if facts.targets_default:
        return [REQUIRED_CHECK]
    return [REQUIRED_CHECK, LINE_CHECK] if lines else []


def _status(args: argparse.Namespace) -> int:
    facts, slug = event_facts(args), repo_slug(args)
    gh = client_from_env()
    lines = _lines_on(args, gh, slug, facts)
    needs = json.loads(os.environ.get("NEEDS_JSON", "{}"))
    delivering = delivers(facts, lines)
    failures = needs_verdict(needs, delivering)
    done = DELIVERED if delivering else "todos os jobs passaram"
    told = status_text(_read_report(args.report), failures)
    state = told.state if told else "failure" if failures else "success"
    body = {
        "state": state,
        "description": told.description if told else ("; ".join(failures) or done)[:140],
        "target_url": run_url(),
    }
    contexts = _contexts(facts, lines)
    for context in contexts:
        gh.call("POST", f"/repos/{slug}/statuses/{facts.head_sha}", {**body, "context": context})
    base = facts.target_branch or "desconhecida"
    note = f" (não publicado: {base} não é a branch padrão nem uma linha ligada)"
    published = "" if contexts else note
    sys.stdout.write(f"{REQUIRED_CHECK}: {state} em {facts.head_sha[:7]}{published}\n")
    if failures and facts.trusted:
        notify_failure(args, slug, facts.head_sha, "; ".join(failures))
    return ExitCode.CHECK_FAILED if state == "failure" else ExitCode.PASS


def _read_report(path: Path) -> HermesReport | None:
    """Relatório juntado, se o job o baixou; ilegível vale como ausente (fica o dos jobs)."""
    try:
        return HermesReport.model_validate_json(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _org_or_none(args: argparse.Namespace, slug: str) -> OrgText:
    """Identidade da org para o comentário, que nunca falha por causa dela."""
    try:
        return org_text(args, slug)
    except (GitHubError, OSError) as error:
        sys.stderr.write(f"⚠ comentário sem a identidade da org: {error}\n")
        return None, "hermes-org.yml"


def _comment(args: argparse.Namespace) -> int:
    """Publica (ou atualiza) o relatório como comentário do PR. Nunca reprova o check."""
    facts = event_facts(args)
    token = os.environ.get("GITHUB_TOKEN")
    if facts.pr_number is None or not token or not args.report.exists():
        sys.stdout.write("sem PR, GITHUB_TOKEN ou relatório: comentário não publicado\n")
        return ExitCode.PASS
    slug = os.environ.get("GITHUB_REPOSITORY", "local/repo")
    org, org_source = _org_or_none(args, slug)
    report = HermesReport.model_validate_json(args.report.read_text(encoding="utf-8"))
    try:
        gh = client_from_env({"GITHUB_TOKEN": token})
        body = report_markdown(report, brand(org, org_source, slug))
        prs = PullRequests(gh, slug)
        pr = gh.get(f"/repos/{slug}/pulls/{facts.pr_number}") or {}
        if (pr.get("head") or {}).get("sha", facts.head_sha) != facts.head_sha:
            sys.stdout.write("o PR já tem outro commit: comentário não publicado\n")
            return ExitCode.PASS
        prs.upsert_comment(facts.pr_number, COMMENT_MARKER, body)
    except GitHubError as error:
        sys.stderr.write(f"⚠ comentário não publicado: {error}\n")
        return ExitCode.PASS
    sys.stdout.write(f"comentário do Hermes atualizado no PR #{facts.pr_number}\n")
    return ExitCode.PASS


def _setup_summary(steps: list[Step], applied: bool) -> str:
    """Resumo da governança no job: só o que muda (antes → depois) ou pede alguém."""
    title = "Governança (hermes setup org)" + ("" if applied else ", só o plano")
    lines = [f"### {title}", ""]
    changed = [s for s in steps if s.status not in ("ok", "pular")]
    lines += [f"- **{s.status}** `{s.target}` {s.detail}" for s in changed]
    if not changed:
        lines.append("Nada a mudar.")
    return "\n".join(lines) + "\n"


def _setup(args: argparse.Namespace) -> int:
    gh = client_from_env()
    actions_token = os.environ.get("GITHUB_TOKEN") if os.environ.get("GITHUB_ACTIONS") else None
    problem = setup_token_problem(gh, args.org_name, actions_token)
    if problem:
        sys.stderr.write(f"✗ token recusado: {problem}\n")
        return ExitCode.BLOCKED_BY_POLICY
    warning = fallback_warning(gh.token, os.environ.get("HERMES_APP_RESULTADO", ""))
    if warning and actions_token:
        sys.stdout.write(f"::warning title=Hermes::{warning[1:].strip()}\n")
    steps = plan_setup(gh, args.org_name, args.config.read_text(encoding="utf-8"))
    for step in steps:
        sys.stdout.write(f"[{step.status:9}] {step.target}  {step.detail}\n")
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        write_output(Path(summary), _setup_summary(steps, args.apply), append=True)
    if not args.apply:
        sys.stdout.write("Plano apenas (dry-run). Para aplicar: --apply\n")
        return ExitCode.PASS
    if any(s.status == REFUSED for s in steps) and not args.sem_pat_mesmo_assim:
        sys.stderr.write(
            "✗ nada aplicado: permitir_pat: false deixaria sem token os itens marcados "
            f"'{REFUSED}'. Prepare as Apps ou use --sem-pat-mesmo-assim.\n"
        )
        return ExitCode.BLOCKED_BY_POLICY
    sys.stdout.write(f"aplicados: {apply_steps(steps)} passo(s)\n")
    return ExitCode.PASS


def register(sub: Any) -> None:
    """Adiciona os comandos de plataforma ao parser do ``hermes``."""
    for name, handler, text in (
        ("ci", _ci, "roda o Hermes CI: plano, regras e gates (o mesmo que o workflow)"),
        ("status", _status, "veredito final do Hermes CI (o check exigido pela branch)"),
    ):
        cmd = sub.add_parser(name, help=text, description=text)
        cmd.set_defaults(handler=handler)
        cmd.add_argument("--repo", type=Path, default=Path())
        cmd.add_argument("--base", help="só local: base de comparação")
        cmd.add_argument("--head", default="HEAD", help="só local")
        cmd.add_argument("--report", type=Path, default=Path("hermes-report.json"))
    ci = sub.choices["ci"]
    ci.add_argument("--engine-ref", default="local")
    ci.add_argument("--org", help="caminho do hermes-org.yml")
    ci.add_argument("--execute", action="store_true", help="roda testes e scans em contêiner")
    ci.add_argument(
        "--registry",
        help="prefixo de imagens (padrão: o do hermes-org.yml ou ghcr.io/<dono do repositório>); "
        "publica só em push no branch padrão",
    )
    ci.add_argument(
        "--gate",
        choices=[POLICY_JOB, *(g.value for g in JOB_GATES)],
        help="um job por gate (ADR 0032): avalia só as regras (politica) ou roda só este gate",
    )
    comment = sub.add_parser("comment", help="publica o relatório como comentário do PR")
    comment.set_defaults(handler=_comment)
    comment.add_argument("--repo", type=Path, default=Path())
    comment.add_argument("--base", help="só local: base de comparação")
    comment.add_argument("--head", default="HEAD", help="só local")
    comment.add_argument("--report", type=Path, default=Path("hermes-report.json"))
    comment.add_argument("--org", help="caminho do hermes-org.yml")
    setup = sub.add_parser(
        "setup", help="configura a org no GitHub a partir do hermes-org.yml"
    ).add_subparsers(dest="scope", required=True)
    org = setup.add_parser(
        "org", help="aplica rulesets, variáveis e permissões da org (--apply; sem ele, só mostra)"
    )
    org.set_defaults(handler=_setup)
    org.add_argument("org_name")
    org.add_argument("--config", type=Path, required=True, help="hermes-org.yml local")
    org.add_argument("--apply", action="store_true")
    org.add_argument(
        "--sem-pat-mesmo-assim",
        action="store_true",
        help="publica permitir_pat: false mesmo com repositório sem App pronta",
    )
