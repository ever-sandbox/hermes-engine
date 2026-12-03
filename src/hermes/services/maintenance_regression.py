"""LIN008 nos PRs de produção da main: não perder a correção que uma linha já entregou.

Depois de um hotfix de linha, a candidata ainda em andamento pode ter sido construída antes da
correção entrar na main. Ela rebaixaria a produção em silêncio (ADR 0026).
"""

from collections.abc import Callable, Collection, Sequence
from dataclasses import dataclass

from hermes.adapters.git import GitRepo
from hermes.adapters.yaml_loader import ContractError, load_yaml
from hermes.domain.findings import Finding
from hermes.domain.hotfix import HotfixRecord
from hermes.domain.maintenance import parse_line, parse_version
from hermes.domain.maintenance_rules import Problem, line_finding
from hermes.domain.promotion import Origin, origin_path, overlay_path
from hermes.domain.targets import Target, discover_targets
from hermes.domain.versioning import release_tag, tag_prefix
from hermes.services.release_policy import ReleaseCheck

__all__ = ["RegressionCheck", "regression_findings"]


@dataclass(frozen=True)
class RegressionCheck:
    """O PR de produção, os registros da base e as linhas que existem."""

    repo: GitRepo
    release: ReleaseCheck
    records: Sequence[HotfixRecord]
    lines: Collection[str] = ()
    exempt: Collection[str] = ()
    """Alvos que este PR entrega pela própria linha (já conferidos pelo HOT008)."""


def _doc(read: Callable[[str], str | None], path: str) -> dict[str, object]:
    try:
        doc = load_yaml(read(path) or "", path)
    except ContractError:
        return {}
    return doc if isinstance(doc, dict) else {}


def _origin(check: RegressionCheck, target: str, env: str) -> Origin | None:
    try:
        return Origin.from_doc(_doc(check.release.read_head, origin_path(target, env)))
    except (KeyError, TypeError, ValueError):
        return None


def _lost_fix(check: RegressionCheck, target: str, origin: Origin | None) -> str | None:
    fixes = {u for r in check.records if r.line and target in r.targets for u in r.upstream}
    if not fixes:
        return None
    if origin is None:
        return "sem hermes-origem.yaml não dá para saber se a correção da linha está neste digest"
    missing = sorted(u for u in fixes if not check.repo.is_ancestor(u, origin.commit))
    if not missing:
        return None
    names = ", ".join(u[:7] for u in missing)
    return f"o build não contém a correção {names}, que a linha já levou para a produção"


def _taken_series(check: RegressionCheck, target: Target, origin: Origin | None) -> str | None:
    version = parse_version(origin.version) if origin is not None else None
    if origin is None or version is None:
        return None
    found = (parse_line(branch) for branch in check.lines)
    owner = next((n for n in found if n and _names(n.target, target) and n.owns(version)), None)
    tag = release_tag(tag_prefix(target.id, not target.path), version)
    if owner is None or tag in _tags(check.repo, origin.commit):
        return None
    return (
        f"a versão {version} é da série da linha {owner.branch}; um build novo da main gera a "
        "versão MINOR seguinte"
    )


def _tags(repo: GitRepo, commit: str) -> tuple[str, ...]:
    return repo.tags_at(commit) if repo.is_ancestor(commit, commit) else ()


def _names(line_target: str, target: Target) -> bool:
    return line_target == target.id if line_target else not target.path


def regression_findings(check: RegressionCheck) -> list[Finding]:
    """LIN008 de cada alvo de produção que o PR muda."""
    release = check.release
    envs = [e.nome for e in release.config.ciclo.ambientes if e.producao]
    findings: list[Finding] = []
    for target in discover_targets(sorted(release.head_files)):
        for env in envs:
            path = overlay_path(target.id, env)
            changed = path in release.changed and target.id not in check.exempt
            if not changed or _same_image(release, path):
                continue
            origin = _origin(check, target.id, env)
            reasons = (
                _lost_fix(check, target.id, origin),
                _taken_series(check, target, origin),
            )
            findings += [
                line_finding(Problem("LIN008", f"{target.id}@{env}: {reason}", path))
                for reason in reasons
                if reason
            ]
    return findings


def _same_image(release: ReleaseCheck, path: str) -> bool:
    base, head = _doc(release.read_base, path), _doc(release.read_head, path)
    return base.get("images") == head.get("images")
