"""Entrega da linha: o PR urgente do hotfix, com overlay e registro na ``main`` (ADR 0026)."""

from collections.abc import Callable
from dataclasses import dataclass

from hermes.adapters.git import GitTree
from hermes.adapters.github_prs import PullRequests
from hermes.adapters.yaml_loader import ContractError, load_yaml
from hermes.contracts.repo_config import HermesRepoConfig
from hermes.contracts.report import HermesReport
from hermes.domain.hotfix import HOTFIX_PR_BRANCH_PREFIX, HotfixRecord, parse_record_path
from hermes.domain.maintenance import downgrade_problem
from hermes.domain.maintenance_rules import Problem
from hermes.domain.promotion import Origin, origin_path
from hermes.domain.versioning import Version
from hermes.services.hotfix_pr import HotfixInput, build_record, hotfix_target, open_urgent
from hermes.services.hotfix_texts import line_superseded_comment
from hermes.services.maintenance import (
    Line,
    history_problems,
    line_next,
    line_upstreams,
    protection_problems,
)
from hermes.services.overlays import SUPERSEDED_LABEL, digests_in, origins_in

__all__ = ["LineGate", "delivery_problem", "open_line_hotfix"]

Reader = Callable[[str], str | None]


def delivery_problem(line: Line, config: HermesRepoConfig, new: Version) -> Problem | None:
    """LIN008: a produção (na main) só recebe a linha se for da mesma série, com versão menor e
    num commit da própria linha: nada é rebaixado nem perdido sem aviso."""
    tree = GitTree(line.repo, line.main)
    env = next((e.nome for e in config.ciclo.ambientes if e.producao), None)
    if env is None:
        return Problem("LIN008", "não há ambiente de produção no hermes.yml da main")
    origin = origins_in(tree, env, digests_in(tree, env)).get(line.target.id)
    message = downgrade_problem(line.name, origin.version if origin else None, new)
    if message is None and origin is not None and origin.commit not in _own_commits(line):
        message = (
            f"a produção roda o commit {origin.commit[:7]}, que não é o de nascimento da linha "
            "nem um commit dela: a entrega trocaria mudanças sem aviso"
        )
    if message is None:
        return None
    return Problem("LIN008", f"{line.target.id}@{env}: {message}", line.name.branch)


def _own_commits(line: Line) -> set[str]:
    fork = line.repo.merge_base(line.main, line.head)
    return {fork, *line.repo.commits(line.main, line.head)}


def _supersede_same_line(prs: PullRequests, data: HotfixInput, branch: str, pr: int) -> list[str]:
    """Fecha o PR urgente anterior da mesma linha: este já leva as correções dele."""
    lines: list[str] = []
    for number, head in prs.open_prs_with_prefix(HOTFIX_PR_BRANCH_PREFIX):
        if number == pr:
            continue
        records = [
            text for path, text in prs.files_at(number, head).items() if parse_record_path(path)
        ]
        if not any(_line_of(text) == branch for text in records):
            continue
        note = line_superseded_comment(data.ctx.brand, branch, pr)
        for closed in prs.close_open_with_prefix(head, pr, note, SUPERSEDED_LABEL):
            lines.append(f"PR #{closed} fechado (substituído pelo da mesma linha)")
    return lines


def _line_of(text: str | None) -> str | None:
    try:
        doc = load_yaml(text or "", "registro")
    except ContractError:
        return None
    return str(doc.get("linha")) if isinstance(doc, dict) and doc.get("linha") else None


def open_line_hotfix(prs: PullRequests, line: Line, data: HotfixInput, default: str) -> list[str]:
    """Abre o PR urgente da linha para a main. Recusa vira linha ``⚠`` explicando."""
    problems = [
        *protection_problems(prs, line.name.branch, default),
        *history_problems(line, prs),
    ]
    new = line_next(line)
    if not problems and new is None:
        return [f"{line.name.branch}: nenhuma correção desde a última tag; nada a entregar"]
    target = _built(line, data)
    if not problems and new is not None and target is not None:
        refused = delivery_problem(line, data.config, new)
        problems += [refused] if refused else []
    if problems:
        return [f"⚠ {p.rule}: {p.message}; a linha não foi entregue" for p in problems]
    number = prs.pr_for_commit(line.head)
    origin = prs.summary(number) if number is not None else None
    policy = hotfix_target(data.config)
    if target is None or origin is None or policy is None:
        return [f"{line.name.branch}: sem imagem deste build; nada a entregar"]
    tree = GitTree(line.repo, line.main)
    extra = {"line": line.name.branch, "upstream": line_upstreams(line)}
    record = build_record(prs, tree, data, origin, policy[1], **extra)
    if not record.targets:
        return [f"{line.name.branch}: imagem igual à de {policy[1]}; nada a levar"]
    pr, lines = open_urgent(prs, tree, data, record)
    intro = f"hotfix {record.number} da linha {line.name.branch} (PR #{origin.number})"
    if pr is None:
        return [intro, *lines]
    return [intro, *lines, *_supersede_same_line(prs, data, line.name.branch, pr)]


def _built(line: Line, data: HotfixInput) -> str | None:
    report: HermesReport = data.report
    return next((a.target for a in report.artifacts if a.target == line.target.id), None)


@dataclass(frozen=True)
class LineGate:
    """Confere, no PR urgente para a main, um registro que diz vir de uma linha (HOT008)."""

    prs: PullRequests
    line_at: Callable[[str, str], tuple[Line | None, list[str]]]
    """(branch, commit) -> linha resolvida contra a base do PR."""
    tip: Callable[[str], str]
    """Ref da ponta da linha em ``origin``."""
    config: HermesRepoConfig
    default: str

    def __call__(self, record: HotfixRecord, read_head: Reader) -> list[str]:
        """Motivos pelos quais o registro não vale."""
        branch = record.line or ""
        line, found = self.line_at(branch, record.commit)
        if line is None:
            return found
        if not line.repo.is_ancestor(record.commit, self.tip(branch)):
            return [f"o commit {record.commit[:7]} não está em {branch}"]
        blocking = [
            *protection_problems(self.prs, branch, self.default),
            *history_problems(line, self.prs),
        ]
        return [f"{p.rule}: {p.message}" for p in blocking] + self._record(line, record, read_head)

    def _record(self, line: Line, record: HotfixRecord, read_head: Reader) -> list[str]:
        new = line_next(line)
        if new is None:
            return [f"{line.name.branch} não tem correção a liberar neste commit"]
        if set(record.targets) != {line.target.id}:
            return [f"o registro precisa ter só o target {line.target.id}"]
        problems: list[str] = []
        ref = record.targets[line.target.id]
        if ref.version != str(new):
            problems.append(f"a versão da linha é {new}, não {ref.version}")
        if record.upstream != line_upstreams(line):
            problems.append("os commits de upstream do registro não são os da linha")
        if self.prs.pr_for_commit(record.commit) != record.pr:
            problems.append(f"o commit {record.commit[:7]} não veio do PR #{record.pr}")
        refused = delivery_problem(line, self.config, new)
        if refused is not None:
            problems.append(f"{refused.rule}: {refused.message}")
        path = origin_path(line.target.id, record.environment)
        origin = _origin(read_head, path)
        wanted = (record.commit, ref.version, ref.digest)
        if origin is None or (origin.commit, origin.version, origin.digest) != wanted:
            problems.append(f"{path} não bate com o registro")
        return problems


def _origin(read: Reader, path: str) -> Origin | None:
    try:
        doc = load_yaml(read(path) or "", path)
        return Origin.from_doc(doc) if isinstance(doc, dict) else None
    except (ContractError, KeyError, TypeError, ValueError):
        return None
