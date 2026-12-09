"""Quarentena no CI do PR (QUA001 a QUA003, ADR 0028). Todas bloqueiam e não são dispensáveis.

- QUA001: o PR leva a um ambiente um digest que um rollback tirou dele (ou do ambiente anterior).
- QUA002: liberação inválida, junto com outra mudança, ou mudança numa que já existe.
- QUA003: liberação espera a aprovação de alguém, exceto quem abriu o PR.

As rejeições e as liberações vêm da branch padrão: o PR não libera a si mesmo (ADR 0003).
"""

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

from hermes.adapters.git import GitRepo
from hermes.adapters.github_prs import PullRequests
from hermes.adapters.yaml_loader import ContractError, load_yaml, parse_contract
from hermes.contracts.quarantine import QuarantineRelease
from hermes.contracts.repo_config import HermesRepoConfig
from hermes.domain.findings import Finding, FindingClass, Severity
from hermes.domain.four_eyes import EyesMode
from hermes.domain.freeze import PrIdentity
from hermes.domain.hotfix import is_hermes_hotfix
from hermes.domain.promotion import origin_path, overlay_path, parse_overlay_path
from hermes.domain.quarantine import RELEASES_PREFIX, Quarantine
from hermes.domain.release import parse_candidate_path
from hermes.services.approvals import approvers_of, dev_hint
from hermes.services.four_eyes import Eyes
from hermes.services.quarantine import load_quarantine

__all__ = ["QuarantineCheck", "quarantine_findings"]

Reader = Callable[[str], str | None]


@dataclass(frozen=True)
class QuarantineCheck:
    """O PR avaliado, a revisão da branch padrão e como ler o head."""

    repo: GitRepo
    base: str
    config: HermesRepoConfig
    pr: PrIdentity
    changed: Sequence[str]
    read_head: Reader
    dev_mode: bool = False
    rollback: bool = False
    """PR de rollback com prova: só a quarentena do próprio ambiente o barra."""
    eyes: EyesMode = EyesMode.ESTRITO
    """Quatro olhos da org: quem empurrou commit na liberação não a aprova (ADR 0030)."""


def _block(rule: str, message: str, fix: str, location: str) -> Finding:
    return Finding(rule, Severity.BLOCK, FindingClass.POLICY, message, fix, location, False)


def _doc(text: str | None, path: str) -> dict[str, Any]:
    try:
        doc = load_yaml(text or "", path)
    except ContractError:
        return {}
    return doc if isinstance(doc, dict) else {}


def _digests(text: str | None, path: str) -> set[str]:
    images = _doc(text, path).get("images") or []
    found = [i for i in images if isinstance(i, dict)] if isinstance(images, list) else []
    return {str(i["digest"]) for i in found if i.get("digest")}


def _sources(check: QuarantineCheck, env: str) -> list[str]:
    """Ambientes cuja rejeição impede a entrada em ``env``: ele e o anterior."""
    if check.rollback or is_hermes_hotfix(check.pr):
        return [env]
    spec = next((e for e in check.config.ciclo.ambientes if e.nome == env), None)
    return [env, *([spec.promove_de] if spec is not None and spec.promove_de else [])]


def _entering(check: QuarantineCheck) -> list[tuple[str, str, str, str]]:
    """(caminho, target, ambiente, digest) que o PR faz entrar."""
    found: list[tuple[str, str, str, str]] = []
    for path in check.changed:
        parsed = parse_overlay_path(path)
        if parsed is not None and path == overlay_path(*parsed):
            new = _digests(check.read_head(path), path)
            old = _digests(check.repo.read_file(check.base, path), path)
            found += [(path, *parsed, d) for d in sorted(new - old)]
        elif parse_candidate_path(path) is not None:
            doc = _doc(check.read_head(path), path)
            targets = doc.get("alvos")
            for target, ref in (targets if isinstance(targets, dict) else {}).items():
                digest = str(ref.get("digest")) if isinstance(ref, dict) else ""
                found.append((path, str(target), str(doc.get("para")), digest))
    return found


def _content(check: QuarantineCheck, target: str, env: str, digest: str) -> str | None:
    """Hash de conteúdo do digest que entra: o da branch padrão (a origem de algum ambiente) ou, se
    nenhuma o registra, o da origem que o PR traz."""
    specs = [e.nome for e in check.config.ciclo.ambientes]
    paths = [origin_path(target, e) for e in specs]
    docs = [_doc(check.repo.read_file(check.base, p), p) for p in paths]
    path = origin_path(target, env)
    docs.append(_doc(check.read_head(path), path))
    known = (d.get("hash_conteudo") for d in docs if d.get("digest") == digest)
    return next((str(h) for h in known if h), None)


def _reintroduced(check: QuarantineCheck, quarantine: Quarantine) -> list[Finding]:
    findings: list[Finding] = []
    for path, target, env, digest in _entering(check):
        for where in _sources(check, env):
            hit = quarantine.find(where, target, digest, _content(check, target, env, digest))
            if hit is None:
                continue
            fix = (
                "Promova um build corrigido. Se o digest é bom, libere-o num PR próprio: "
                "hermes quarentena mostra o arquivo."
            )
            findings.append(_block("QUA001", f"{target}@{env}: {hit.describe()}.", fix, path))
            break
    return findings


def _release_files(check: QuarantineCheck, active: Quarantine) -> list[Finding]:
    paths = [p for p in check.changed if p.startswith(RELEASES_PREFIX)]
    fix = "Um PR só com arquivos novos em .hermes/quarentena/ (docs/referencia/cli.md)."
    findings: list[Finding] = []
    if len(paths) != len(check.changed):
        what = "a liberação de quarentena precisa de um PR só dela."
        findings.append(_block("QUA002", what, fix, paths[0]))
    for path in paths:
        problem = _problem(check, path, active)
        if problem is not None:
            findings.append(_block("QUA002", f"{path}: {problem}.", fix, path))
    return findings


def _problem(check: QuarantineCheck, path: str, active: Quarantine) -> str | None:
    if check.repo.read_file(check.base, path) is not None:
        return "liberação que já existe não muda nem some"
    text = check.read_head(path)
    try:
        item = parse_contract(text or "", path, QuarantineRelease)
    except ContractError as error:
        return f"inválida ({error})"
    hit = active.find(item.ambiente, item.alvo, item.digest)
    if hit is None or hit.rollback != item.rollback:
        return "não corresponde a um digest em quarentena na branch padrão"
    return None


def _approvers(check: QuarantineCheck) -> tuple[str, ...]:
    """Quem pode liberar: os aprovadores de produção, qualquer que seja o ambiente."""
    prod = [a for e in check.config.ciclo.ambientes if e.producao for a in e.aprovadores]
    return tuple(dict.fromkeys(prod))


def quarantine_findings(prs: PullRequests | None, check: QuarantineCheck) -> list[Finding]:
    """QUA001 a QUA003 do PR. Sem API (``prs`` nulo), a aprovação não é conferida."""
    releasing = any(p.startswith(RELEASES_PREFIX) for p in check.changed)
    if not releasing and not _entering(check):
        return []
    active = load_quarantine(check.repo, check.base)
    findings = _reintroduced(check, active)
    if not releasing:
        return findings
    findings += _release_files(check, active)
    who = _approvers(check)
    eyes = Eyes(check.eyes)
    if prs is not None and not approvers_of(prs, check.pr.number, who, check.dev_mode, eyes):
        names = ", ".join(who) or "qualquer aprovador"
        findings.append(
            _block(
                "QUA003",
                f"liberação de quarentena aguardando aprovação ({names}, exceto quem abriu o PR).",
                f"Peça revisão a um aprovador{dev_hint(check.dev_mode)}; o CI reavalia sozinho.",
                f"PR #{check.pr.number}",
            )
        )
    return findings
