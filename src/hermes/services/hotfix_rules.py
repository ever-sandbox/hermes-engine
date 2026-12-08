"""Regras de hotfix no CI do PR (HOT001 a HOT008, ADR 0020).

A política (``ciclo.hotfix`` e ``ciclo.canais``) e os registros ``.hermes/hotfix/`` vêm sempre
da branch base (ADR 0003): o PR não consegue ligar o hotfix nem apagar um pós-mortem vencido
para passar. Sem ``hermes.yml`` válido na base, o hotfix fica desligado (falha fechada).
"""

from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, replace
from datetime import datetime

from hermes.adapters.github_prs import PullRequests
from hermes.adapters.yaml_loader import ContractError, load_yaml, parse_contract
from hermes.contracts.repo_config import Channel, HermesRepoConfig, HotfixPolicy
from hermes.domain.findings import Finding
from hermes.domain.four_eyes import ApprovalState
from hermes.domain.freeze import PrIdentity
from hermes.domain.hotfix import (
    HotfixRecord,
    is_hermes_hotfix,
    is_hotfix_branch,
    overdue_records,
    parse_record_path,
)
from hermes.domain.hotfix_rules import (
    approval_finding,
    declaration_findings,
    disabled_finding,
    overdue_finding,
    record_edit_finding,
)
from hermes.domain.overlay_images import released_digests
from hermes.services.approvals import approval_state, is_allowed
from hermes.services.four_eyes import Eyes
from hermes.services.hotfix_integrity import LineGate, UrgentPr, verify_urgent_pr
from hermes.services.snapshot import CONFIG_FILE

__all__ = [
    "BaseHotfix",
    "HotfixCheck",
    "HotfixOutcome",
    "base_hotfix",
    "hotfix_findings",
    "overdue_warning",
    "records_in",
]

Reader = Callable[[str], str | None]
Digests = frozenset[tuple[str, str]]


@dataclass(frozen=True)
class BaseHotfix:
    """O que o ``hermes.yml`` da base diz sobre hotfix."""

    policy: HotfixPolicy | None = None
    production: str | None = None
    """Primeiro ambiente com ``producao: true``: é para ele que o hotfix vai."""

    @property
    def enabled(self) -> bool:
        """Hotfix ligado: bloco ``ciclo.hotfix`` e canal ``hotfix_pr``."""
        return self.policy is not None and self.production is not None


def base_hotfix(read_base: Reader) -> BaseHotfix:
    """Política de hotfix da base; arquivo ausente ou inválido = desligado."""
    text = read_base(CONFIG_FILE)
    try:
        config = parse_contract(text or "", f"{CONFIG_FILE} (base)", HermesRepoConfig)
    except ContractError:
        return BaseHotfix()
    cycle = config.ciclo
    if cycle.hotfix is None or Channel.HOTFIX_PR not in cycle.canais:
        return BaseHotfix()
    prod = next((e.nome for e in cycle.ambientes if e.producao), None)
    return BaseHotfix(cycle.hotfix, prod)


def _doc(read: Reader, path: str) -> dict[str, object] | None:
    text = read(path)
    if text is None:
        return None
    try:
        doc = load_yaml(text, path)
    except ContractError:
        return None
    return doc if isinstance(doc, dict) else None


def records_in(read: Reader, files: Iterable[str]) -> list[HotfixRecord]:
    """Registros válidos de hotfix (os inválidos ficam de fora; HOT007 impede que entrem)."""
    found: list[HotfixRecord] = []
    for path in sorted(p for p in files if parse_record_path(p) is not None):
        doc = _doc(read, path)
        try:
            found.append(HotfixRecord.from_doc(doc or {}))
        except (KeyError, TypeError, ValueError):
            continue
    return found


def overdue_warning(read: Reader, files: Iterable[str], now: datetime) -> list[Finding]:
    """HOT005 como aviso (relatório e comentário do PR) quando há pós-mortem vencido."""
    found = overdue_finding(overdue_records(records_in(read, files), now), block=False)
    return [found] if found else []


@dataclass(frozen=True)
class HotfixCheck:
    """O PR avaliado, o que ele muda e como ler a base e o head."""

    pr: PrIdentity
    author: str
    changed: Sequence[str]
    base_files: frozenset[str]
    read_base: Reader
    read_head: Reader
    now: datetime
    dev_mode: bool = False
    line_gate: LineGate | None = None
    """Confere registro vindo de linha de manutenção (ADR 0026); ``None`` = desligadas."""
    eyes: Eyes | None = None
    """Quatro olhos da entrega (ADR 0030)."""


@dataclass(frozen=True)
class HotfixOutcome:
    """Achados e os digests que um PR urgente válido pode levar à produção (para o REL002)."""

    findings: tuple[Finding, ...] = ()
    allowed: Digests = frozenset()


def _declaration(prs: PullRequests, check: HotfixCheck, base: BaseHotfix) -> list[Finding]:
    policy = base.policy
    if policy is None or not base.enabled:
        return [disabled_finding(f"PR #{check.pr.number}")]
    declarant = is_allowed(prs, policy.declarantes, check.author)
    return declaration_findings(
        check.pr.title, check.author, policy.declarantes, declarant, policy.exigir_incidente
    )


def _record_edits(check: HotfixCheck) -> list[Finding]:
    findings: list[Finding] = []
    for path in sorted(p for p in check.changed if p.startswith(".hermes/hotfix/")):
        base = _doc(check.read_base, path) if path in check.base_files else None
        found = record_edit_finding(path, base, _doc(check.read_head, path))
        if found is not None:
            findings.append(found)
    return findings


def _approval(prs: PullRequests, check: HotfixCheck, policy: HotfixPolicy) -> ApprovalState:
    return approval_state(prs, check.pr.number, policy.aprovadores, check.dev_mode, check.eyes)


def _urgent(prs: PullRequests, check: HotfixCheck, base: BaseHotfix) -> HotfixOutcome:
    urgent = UrgentPr(
        number=check.pr.number,
        production=base.production if base.enabled else None,
        changed=check.changed,
        base_files=check.base_files,
        base_records=records_in(check.read_base, check.base_files),
        read_head=check.read_head,
        read_base=check.read_base,
        line_gate=check.line_gate,
    )
    record, problems = verify_urgent_pr(prs, urgent)
    if record is None or base.policy is None:
        return HotfixOutcome(tuple(problems))
    findings = list(problems)
    state = _approval(prs, check, base.policy)
    if not any(check.dev_mode or user != record.declarant for user in state.valid):
        missing = approval_finding(check.pr.number, base.policy.aprovadores, record.declarant)
        findings.append(replace(missing, message=missing.message + state.note))
    released = record.digests.items() if not problems else ()
    allowed = frozenset((t, d) for t, ref in released for d in released_digests(ref))
    return HotfixOutcome(tuple(findings), allowed)


def hotfix_findings(prs: PullRequests, check: HotfixCheck) -> HotfixOutcome:
    """Achados de hotfix do PR e, se for o PR urgente válido, os digests liberados."""
    base = base_hotfix(check.read_base)
    overdue = overdue_records(records_in(check.read_base, check.base_files), check.now)
    declaring = is_hotfix_branch(check.pr.branch)
    findings: list[Finding] = []
    late = overdue_finding(overdue, block=declaring)
    if late is not None:
        findings.append(late)
    if declaring:
        findings += _declaration(prs, check, base)
    if not is_hermes_hotfix(check.pr):
        return HotfixOutcome((*findings, *_record_edits(check)))
    outcome = _urgent(prs, check, base)
    return HotfixOutcome((*findings, *outcome.findings), outcome.allowed)
