"""HOT008: o PR urgente de hotfix é exatamente o que o Hermes abriria (ADR 0020).

Sem identidade própria de bot, o Hermes reconhece o PR urgente pelo título e pela branch. Por
isso ele é conferido por inteiro: um registro novo e válido, overlays só do ambiente de produção
e só dos targets do registro, com os mesmos digests, e o PR de origem mergeado de uma branch
``hotfix/`` pelo declarante. Só então os digests do registro dispensam a candidata (REL002).
"""

from collections.abc import Callable, Sequence
from dataclasses import dataclass

from hermes.adapters.github_prs import PullRequests
from hermes.adapters.yaml_loader import ContractError, load_yaml
from hermes.domain.findings import Finding
from hermes.domain.hotfix import HOTFIX_BRANCH_PREFIX, HotfixRecord, parse_record_path
from hermes.domain.hotfix_rules import integrity_finding
from hermes.domain.maintenance import is_line_ref
from hermes.domain.promotion import overlay_path, parse_overlay_path

__all__ = ["UrgentPr", "verify_urgent_pr"]

Reader = Callable[[str], str | None]
LineGate = Callable[[HotfixRecord, Reader], list[str]]


@dataclass(frozen=True)
class UrgentPr:
    """O PR urgente avaliado e o que a base já tem."""

    number: int
    production: str | None
    """Ambiente de produção do hotfix (``None`` = hotfix desligado na base)."""
    changed: Sequence[str]
    base_files: frozenset[str]
    base_records: Sequence[HotfixRecord]
    read_head: Reader
    line_gate: LineGate | None = None
    """Confere registro de linha de manutenção (``None`` = linhas desligadas na base)."""


def _load(read: Reader, path: str) -> HotfixRecord | None:
    try:
        doc = load_yaml(read(path) or "", path)
        return HotfixRecord.from_doc(doc) if isinstance(doc, dict) else None
    except (ContractError, KeyError, TypeError, ValueError):
        return None


def _new_record(pr: UrgentPr) -> tuple[HotfixRecord | None, list[str]]:
    records = [p for p in pr.changed if parse_record_path(p) is not None]
    old = [p for p in records if p in pr.base_files]
    new = [p for p in records if p not in pr.base_files]
    problems = [f"altera registro que já existe ({p})" for p in old]
    if len(new) != 1:
        return None, [*problems, "precisa adicionar exatamente um registro .hermes/hotfix/<N>.yml"]
    record = _load(pr.read_head, new[0])
    if record is None or parse_record_path(new[0]) != record.number:
        return None, [*problems, f"registro {new[0]} inválido"]
    return record, problems


def _record_problems(record: HotfixRecord, pr: UrgentPr) -> list[str]:
    problems: list[str] = []
    if record.environment != pr.production:
        problems.append(f"o registro aponta para {record.environment}, não para {pr.production}")
    if record.posmortem_url:
        problems.append("posmortem_url precisa nascer vazio")
    if not record.targets:
        problems.append("o registro não tem nenhum target")
    if any(r.pr == record.pr for r in pr.base_records):
        problems.append(f"o PR #{record.pr} já gerou outro hotfix")
    return problems


def _overlay_digests(pr: UrgentPr, path: str) -> set[str]:
    try:
        doc = load_yaml(pr.read_head(path) or "", path) or {}
    except ContractError:
        return set()
    images = doc.get("images", []) if isinstance(doc, dict) else []
    return {str(i["digest"]) for i in images if isinstance(i, dict) and i.get("digest")}


def _file_problems(record: HotfixRecord, pr: UrgentPr) -> list[str]:
    problems: list[str] = []
    for path in pr.changed:
        if parse_record_path(path) is not None:
            continue
        parsed = parse_overlay_path(path)
        if parsed is None or parsed[1] != record.environment or parsed[0] not in record.targets:
            problems.append(f"{path} não faz parte do hotfix")
    for target, ref in sorted(record.targets.items()):
        if _overlay_digests(pr, overlay_path(target, record.environment)) != {ref.digest}:
            problems.append(f"overlay de {target} em {record.environment} difere do registro")
    return problems


def _origin_problems(prs: PullRequests, record: HotfixRecord, pr: UrgentPr) -> list[str]:
    origin = prs.summary(record.pr)
    if origin is None or not origin.merged:
        return [f"o PR #{record.pr} do registro não foi mergeado"]
    problems: list[str] = []
    if record.line:
        problems += _line_problems(record, origin.base_ref, pr)
    elif pr.line_gate is not None and is_line_ref(origin.base_ref):
        problems.append(f"o PR #{record.pr} entrou na linha {origin.base_ref}, não na main")
    elif not origin.head_ref.startswith(HOTFIX_BRANCH_PREFIX):
        problems.append(f"o PR #{record.pr} não veio de uma branch {HOTFIX_BRANCH_PREFIX}")
    if origin.author != record.declarant:
        problems.append(f"o declarante do registro não é o autor do PR #{record.pr}")
    return problems


def _line_problems(record: HotfixRecord, base_ref: str, pr: UrgentPr) -> list[str]:
    if pr.line_gate is None:
        return ["o registro vem de uma linha de manutenção, desligada na base"]
    if base_ref != record.line:
        return [f"o PR #{record.pr} não entrou na linha {record.line}"]
    return pr.line_gate(record, pr.read_head)


def verify_urgent_pr(prs: PullRequests, pr: UrgentPr) -> tuple[HotfixRecord | None, list[Finding]]:
    """Registro do PR urgente (se legível) e os achados HOT008."""
    location = f"PR #{pr.number}"
    if pr.production is None:
        problem = "hotfix desligado na base (ciclo.hotfix, canal hotfix_pr e produção)"
        return None, [integrity_finding(problem, location)]
    record, problems = _new_record(pr)
    if record is not None:
        problems += _record_problems(record, pr) + _file_problems(record, pr)
        problems += _origin_problems(prs, record, pr)
    return record, [integrity_finding(p, location) for p in problems]
