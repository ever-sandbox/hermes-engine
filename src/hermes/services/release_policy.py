"""Regras de liberação avaliadas no PR (ADR 0012). Bloqueiam e não são dispensáveis, menos o
REL003, que só avisa.

- REL001: arquivo de ``infra/releases/`` que já existe na base não muda nem some.
- ACE001: PR que adiciona uma candidata espera o aceite (UAT) de quem pode aceitar.
- REL002: digest novo num overlay de produção precisa estar numa candidata aceita; o aceite é
  reconferido na API (PR mergeado, com o manifesto e com aprovação válida). O PR urgente de
  hotfix conferido pelo HOT008 também libera os digests do seu registro (ADR 0020).
- REL003 (aviso): a candidata ou o PR de produção leva um target cuja versão já foi liberada em
  outro commit (tag ``<alvo>/vX.Y.Z``) com **outro conteúdo**: na liberação ele recebe a próxima
  versão livre (ADR 0033). Imagem reconstruída do mesmo conteúdo não é aviso: só uma linha no
  corpo do PR.
"""

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from hermes.adapters.github_prs import PullRequests
from hermes.adapters.yaml_loader import ContractError, load_yaml
from hermes.contracts.repo_config import HermesRepoConfig
from hermes.domain.findings import Finding, FindingClass, Severity
from hermes.domain.four_eyes import EyesMode
from hermes.domain.overlay_images import released_digests
from hermes.domain.promotion import parse_overlay_path
from hermes.domain.release import (
    NEW_VERSION_HINT,
    RELEASES_DIR,
    Acceptance,
    Candidate,
    acceptance_path,
    candidate_path,
    manifest_hash,
    parse_acceptance_path,
    parse_candidate_path,
)
from hermes.services.approvals import approval_state, approvers_of, dev_hint
from hermes.services.four_eyes import CodeHistory, Eyes
from hermes.services.overlays import digests_in
from hermes.services.production_render import RenderedRef
from hermes.services.release import ReleaseItem, Tags, taken_notice, taken_versions

__all__ = ["ReleaseCheck", "release_findings"]

Reader = Callable[[str], str | None]


@dataclass(frozen=True)
class ReleaseCheck:
    """O que o PR muda e como ler a base e o head."""

    config: HermesRepoConfig
    pr_number: int
    changed: Sequence[str]
    base_files: frozenset[str]
    head_files: frozenset[str]
    read_base: Reader
    read_head: Reader
    dev_mode: bool = False
    hotfix_digests: frozenset[tuple[str, str]] = frozenset()
    """(target, digest) liberados por um PR urgente de hotfix válido (HOT008, ADR 0020)."""
    history: CodeHistory | None = None
    """Código entregue, para os quatro olhos do aceite (ADR 0030)."""
    rendered: Sequence[RenderedRef] = ()
    """Imagens que o PR põe no render da produção, venham de onde vierem (ADR 0029)."""
    tags: Tags | None = None
    """Commit de cada tag de versão, para o aviso REL003 (``None``: sem aviso)."""
    _verified: dict[int, bool] = field(default_factory=dict, compare=False)


def _block(rule: str, message: str, fix: str, location: str) -> Finding:
    return Finding(rule, Severity.BLOCK, FindingClass.POLICY, message, fix, location, False)


def _immutable(check: ReleaseCheck) -> list[Finding]:
    return [
        _block(
            "REL001",
            f"{path} já foi liberado e é imutável.",
            "Desfaça a mudança; uma nova candidata gera um arquivo novo.",
            path,
        )
        for path in check.changed
        if path.startswith(RELEASES_DIR + "/") and path in check.base_files
    ]


def _acceptors(check: ReleaseCheck, env_name: str) -> tuple[str, ...]:
    env = next((e for e in check.config.ciclo.ambientes if e.nome == env_name), None)
    return (env.aceite or env.aprovadores) if env is not None else ()


def _awaiting_acceptance(prs: PullRequests, check: ReleaseCheck) -> list[Finding]:
    findings: list[Finding] = []
    for path in check.changed:
        number = parse_candidate_path(path)
        if number is None or path in check.base_files:
            continue
        doc = load_yaml(check.read_head(path) or "", path) or {}
        acceptors = _acceptors(check, str(doc.get("para", "")))
        eyes = _candidate_eyes(prs, check, doc, path)
        state = approval_state(prs, check.pr_number, acceptors, check.dev_mode, eyes)
        if state.valid:
            continue
        who = ", ".join(acceptors) or "qualquer aprovador"
        findings.append(
            _block(
                "ACE001",
                f"candidata {number} aguardando aceite (UAT) de {who}, exceto quem abriu o PR."
                + state.note,
                f"Valide no ambiente e aprove o PR{dev_hint(check.dev_mode)}; fechar = reprovar.",
                f"PR #{check.pr_number}",
            )
        )
    return findings


def _candidate_eyes(
    prs: PullRequests, check: ReleaseCheck, doc: Mapping[str, Any], path: str
) -> Eyes | None:
    if check.history is None:
        return None
    try:
        return check.history.candidate_eyes(prs, Candidate.from_doc(doc))
    except (AttributeError, KeyError, TypeError, ValueError):
        # Manifesto que não se lê não tem como ser aceito.
        msg = f"{path}: candidata ilegível"
        raise ContractError(msg) from None


def _recheck_eyes(prs: PullRequests, check: ReleaseCheck, acc: Acceptance) -> Eyes | None:
    """Aceite novo neste PR é reconferido por inteiro. O que já está na base foi conferido quando
    entrou: a produção mudou, o intervalo é outro e a atividade da branch pode nem existir
    mais (um rollback não pode depender dela)."""
    if check.history is None:
        return None
    if acceptance_path(acc.number) in check.base_files:
        return Eyes(EyesMode.DESLIGADO)
    path = candidate_path(acc.number)
    doc = load_yaml(check.read_base(path) or "", path) or {}
    return _candidate_eyes(prs, check, doc, path)


def _acceptance_valid(prs: PullRequests, check: ReleaseCheck, acc: Acceptance) -> bool:
    if acc.number not in check._verified:
        files = prs.merged_files(acc.pr)
        cand = load_yaml(check.read_base(candidate_path(acc.number)) or "", "candidata") or {}
        acceptors = _acceptors(check, str(cand.get("para", "")))
        check._verified[acc.number] = bool(
            files is not None
            and candidate_path(acc.number) in files
            and approvers_of(prs, acc.pr, acceptors, check.dev_mode, _recheck_eyes(prs, check, acc))
        )
    return check._verified[acc.number]


def _accepted_digests(prs: PullRequests, check: ReleaseCheck, env: str) -> set[tuple[str, str]]:
    allowed: set[tuple[str, str]] = set()
    for path in sorted(check.head_files):
        number = parse_acceptance_path(path)
        manifest = check.read_base(candidate_path(number)) if number is not None else None
        if manifest is None:
            continue
        acc = Acceptance.from_doc(load_yaml(check.read_head(path) or "", path) or {})
        cand = Candidate.from_doc(load_yaml(manifest, candidate_path(acc.number)) or {})
        if acc.manifest_sha256 != manifest_hash(manifest) or cand.target != env:
            continue
        if _acceptance_valid(prs, check, acc):
            allowed |= {(t, d) for t, ref in cand.digests.items() for d in released_digests(ref)}
    return allowed


def _overlay_digests(check: ReleaseCheck, path: str) -> list[str]:
    doc = load_yaml(check.read_head(path) or "", path) or {}
    return [str(i["digest"]) for i in doc.get("images", []) if i.get("digest")]


def _unreleased(target: str, env: str, digest: str, location: str) -> Finding:
    return _block(
        "REL002",
        f"{target}@{env}: digest {digest[:19]}… não está numa candidata aceita.",
        "Produção só recebe candidata aceita: promova pelo fluxo do Hermes (candidata → "
        "aceite → promoção).",
        location,
    )


def _rendered_digests(prs: PullRequests, check: ReleaseCheck) -> list[Finding]:
    """Imagem nova no render: qualquer alvo de uma candidata aceita serve (sidecar da org)."""
    findings: list[Finding] = []
    for ref in check.rendered:
        accepted = _accepted_digests(prs, check, ref.env) | check.hotfix_digests
        if ref.digest not in {d for _, d in accepted}:
            findings.append(_unreleased(ref.target, ref.env, ref.digest, "render do overlay"))
    return findings


def _production_digests(prs: PullRequests, check: ReleaseCheck) -> list[Finding]:
    prod = {e.nome for e in check.config.ciclo.ambientes if e.producao}
    findings: list[Finding] = []
    for path in sorted(check.changed):
        parsed = parse_overlay_path(path)
        if parsed is None or parsed[1] not in prod or path not in check.head_files:
            continue
        target, env = parsed
        allowed = _accepted_digests(prs, check, env) | check.hotfix_digests
        findings += [
            _unreleased(target, env, digest, path)
            for digest in _overlay_digests(check, path)
            if (target, digest) not in allowed
        ]
    return findings


@dataclass(frozen=True)
class _Head:
    """Os arquivos do head do PR como ``FileTree``."""

    check: ReleaseCheck

    def read(self, rel: str) -> str | None:
        return self.check.read_head(rel)

    def list_files(self) -> tuple[str, ...]:
        return tuple(sorted(self.check.head_files))


def _taken_items(check: ReleaseCheck, lookup: Tags) -> dict[str, tuple[ReleaseItem, str]]:
    """Tag -> (alvo, arquivo) das versões já liberadas que o PR leva (candidata nova ou overlay
    de produção)."""
    head = _Head(check)
    prod = {e.nome for e in check.config.ciclo.ambientes if e.producao}
    found: dict[str, tuple[ReleaseItem, str]] = {}
    for path in sorted(check.changed):
        if path not in check.head_files:
            continue
        overlay = parse_overlay_path(path)
        if parse_candidate_path(path) is not None and path not in check.base_files:
            try:
                cand = Candidate.from_doc(load_yaml(check.read_head(path) or "", path) or {})
            except (AttributeError, ContractError, KeyError, TypeError, ValueError):
                continue  # manifesto ilegível não é deste aviso
            items = taken_versions(lookup, head, cand.source, cand.digests)
        elif overlay is not None and overlay[1] in prod:
            ref = digests_in(head, overlay[1]).get(overlay[0])
            items = taken_versions(lookup, head, overlay[1], {overlay[0]: ref}) if ref else []
        else:
            continue
        found |= {i.tag: (i, path) for i in items if i.tag not in found}
    return found


def _taken_versions(check: ReleaseCheck) -> list[Finding]:
    """REL003 (aviso): a versão já foi liberada com outro conteúdo; a liberação dá outra."""
    if check.tags is None:
        return []
    return [
        Finding(
            "REL003",
            Severity.WARN,
            FindingClass.POLICY,
            taken_notice(item),
            "Não bloqueia: a versão final aparece no Release depois de produção. Para escolher "
            f"a versão antes, {NEW_VERSION_HINT}.",
            path,
            False,
        )
        for item, path in _taken_items(check, check.tags).values()
        if not item.same_content and not item.same_as
    ]


def release_findings(prs: PullRequests, check: ReleaseCheck) -> list[Finding]:
    """REL001, ACE001, REL002 e REL003 do PR."""
    return [
        *_immutable(check),
        *_awaiting_acceptance(prs, check),
        *_production_digests(prs, check),
        *_rendered_digests(prs, check),
        *_taken_versions(check),
    ]
