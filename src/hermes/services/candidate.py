"""Candidata e aceite (UAT) na cadeia de promoção (ADR 0012).

1. Promoção para o ambiente anterior à produção entrou: abre o PR da candidata, que congela
   os digests que diferem dos de produção em ``infra/releases/candidata-<N>.yaml``.
2. Aceite: APPROVED no PR da candidata por quem pode aceitar (ACE001 no CI até lá).
3. Merge da candidata: abre o PR de produção com os digests do manifesto e o registro do
   aceite. A produção ainda exige a aprovação de produção (PRD001).

Target cuja versão já foi liberada em outro commit ganha uma linha no PR (REL003, ADR 0033):
mesmo conteúdo vai sem tag nova; conteúdo novo recebe a próxima versão livre.
"""

from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, field

from hermes.adapters.github_prs import PullRequests
from hermes.adapters.worktree import FileTree
from hermes.adapters.yaml_loader import dump_yaml
from hermes.domain.branding import DEFAULT_BRAND, Brand
from hermes.domain.notifications import approval_pending
from hermes.domain.overlay_images import ImageRef
from hermes.domain.promotion import EnvSpec, Origin, promotion_branch
from hermes.domain.quarantine import NO_QUARANTINE, Quarantine
from hermes.domain.release import (
    Candidate,
    candidate_branch,
    candidate_path,
    differing_digests,
    next_candidate_number,
    parse_candidate_path,
)
from hermes.domain.trail import Stage, StageKind
from hermes.services.approvals import dev_hint
from hermes.services.four_eyes import Eyes
from hermes.services.main_state import MainState
from hermes.services.open_prs import open_family
from hermes.services.outbox import Outbox
from hermes.services.overlays import HermesPr, digests_in, env_versions, origins_in
from hermes.services.pr_texts import (
    Extras,
    ManualRequest,
    candidate_body,
    candidate_rows,
    title_suffix,
    with_before,
)
from hermes.services.release import ReleaseItem, Tags, taken_notice, taken_versions
from hermes.services.replacing import Plan, Replacement, open_replacing

__all__ = [
    "ReleaseContext",
    "Tagger",
    "merged_candidate",
    "no_longer_valid",
    "open_candidate",
]

Digests = Mapping[str, ImageRef]
_NO_ORIGINS: Mapping[str, Origin] = {}

Tagger = Callable[[Candidate], list[str]]
"""Grava ``rc.<N>`` no registry (efeito com contêiner, injetado)."""

_HEADER = "# Candidata gerada pelo Hermes. Imutável depois do merge (REL001).\n"


@dataclass(frozen=True)
class ReleaseContext:
    """Commit avaliado, branch padrão e se o modo desenvolvimento vale para o aceite."""

    head_sha: str
    base_branch: str
    dev_mode: bool = False
    paused: tuple[str, ...] = ()
    """Ambientes congelados (``ciclo.entrega.pausar``)."""
    brand: Brand = DEFAULT_BRAND
    requested: ManualRequest | None = None
    """Promoção sob demanda: quem pediu e o motivo (``None`` na cadeia automática)."""
    targets: tuple[str, ...] = ()
    """Só estes targets (vazio = todos os que diferem)."""
    outbox: Outbox = field(default_factory=Outbox)
    """Avisos desta execução (Teams, ADR 0024)."""
    eyes: Eyes = field(default_factory=Eyes)
    """Quatro olhos do aceite (ADR 0030); o código entregue já foi conferido no CI (ACE001)."""
    state: MainState | None = None
    """A branch padrão agora (ADR 0028); ``None`` só fora do CI."""
    quarantine: Quarantine = NO_QUARANTINE
    held: Mapping[str, str] = field(default_factory=dict)
    """Targets que esta execução não leva adiante, com o motivo (reprovados na origem)."""
    tags: Tags | None = None
    """Commit de cada tag de versão, para o aviso REL003 (``None``: sem aviso)."""
    path: tuple[Stage, ...] = ()
    """Etapas do ciclo, para o título e o caminho nos PRs (vazio = sem etapa)."""

    def taken(self, tree: FileTree, env: str, digests: Digests) -> list[ReleaseItem]:
        """Alvos de ``env`` cuja versão já foi liberada em outro commit (REL003)."""
        return [] if self.tags is None else taken_versions(self.tags, tree, env, digests)

    @property
    def from_sha(self) -> str:
        """Commit de onde nasce a branch do PR: a ponta atual da branch padrão."""
        return self.state.tip if self.state is not None else self.head_sha

    def wanted(self, available: Digests, extra: frozenset[str]) -> Digests:
        """Digests dos targets pedidos e dos que o PR substituído levava (sem pedido, todos)."""
        if not self.targets:
            return dict(available)
        chosen = {*self.targets, *extra}
        return {t: d for t, d in available.items() if t in chosen}

    def rejected(
        self,
        env: EnvSpec,
        digests: Digests,
        origins: Mapping[str, Origin] = _NO_ORIGINS,
        source: bool = True,
    ) -> dict[str, str]:
        """Target -> motivo dos digests rejeitados em ``env`` (ou na origem dele). Imagem
        reconstruída do mesmo conteúdo (pela origem) é a mesma rejeição."""
        envs = [env.name, *([env.promotes_from] if source and env.promotes_from else [])]
        found: dict[str, str] = {}
        for target, ref in digests.items():
            origin = origins.get(target)
            content = origin.content_hash if origin is not None else None
            hits = [self.quarantine.find(e, target, ref.digest, content) for e in envs]
            hit = next((h for h in hits if h is not None), None)
            if hit is not None:
                found[target] = hit.describe()
            elif target in self.held:
                found[target] = self.held[target]
        return found


def open_candidate(
    prs: PullRequests,
    tree: FileTree,
    ctx: ReleaseContext,
    source: EnvSpec,
    target: EnvSpec,
    tagger: Tagger | None = None,
) -> list[str]:
    """PR da candidata com os digests de ``source`` que ainda não estão em ``target``.

    Com ``tagger``, grava ``rc.<N>`` nas imagens depois de abrir o PR.
    """
    made: list[Candidate] = []

    def make(sha: str, extra: frozenset[str]) -> Plan:
        wanted = ctx.wanted(digests_in(tree, source.name), extra)
        changes = differing_digests(wanted, digests_in(tree, target.name))
        rejected = ctx.rejected(target, changes, origins_in(tree, source.name, changes))
        changes = {t: d for t, d in changes.items() if t not in rejected}
        left = {**no_longer_valid(extra - set(changes), tree, source.name, target.name), **rejected}
        if not changes:
            both = f"{source.name} e {target.name} já têm os mesmos digests"
            held = "o que falta liberar está em quarentena ou em rollback"
            why = held if rejected else both
            return Plan(None, left_out=left, why_not=f"{why}: nada a liberar")
        number = next_candidate_number(tree.list_files())
        origins = origins_in(tree, source.name, changes)
        versions = {t: o.version for t, o in origins.items() if o.version}
        candidate = Candidate(number, source.name, target.name, sha, changes, versions)
        made.append(candidate)
        taken = [taken_notice(i) for i in ctx.taken(tree, source.name, changes)]
        pr = _candidate_pr(ctx, target, candidate, left, taken, env_versions(tree, target.name))
        return Plan(pr, frozenset(changes), left)

    ask = Replacement(
        family=candidate_branch(target.name, ""),
        make=_with_open_production(prs, target, make),
        tree=tree,
        sha=ctx.head_sha,
        state=ctx.state,
        also=(promotion_branch(target.name, ""),),
        strict=True,
        note=f"Candidata substituída pela candidata {next_candidate_number(tree.list_files())}",
        brand=ctx.brand,
    )
    number, lines = open_replacing(prs, ask)
    return lines + (tagger(made[-1]) if tagger is not None and number is not None else [])


def _with_open_production(
    prs: PullRequests, target: EnvSpec, make: Callable[[str, frozenset[str]], Plan]
) -> Callable[[str, frozenset[str]], Plan]:
    """A candidata nova também leva os targets da produção aberta: o merge dela a substitui."""
    waiting = frozenset(
        t for p in open_family(prs, promotion_branch(target.name, "")) for t in p.targets
    )
    return lambda sha, extra: make(sha, extra | waiting)


def _candidate_pr(
    ctx: ReleaseContext,
    target: EnvSpec,
    candidate: Candidate,
    left_out: Mapping[str, str],
    taken: Sequence[str],
    before: Mapping[str, str],
) -> HermesPr:
    number, sha = candidate.number, candidate.commit
    rows = with_before(candidate_rows(candidate), before)
    dev = dev_hint(ctx.dev_mode).strip().removeprefix("(").removesuffix(")")
    acceptance = "quem pode: veja em **O que acontece**" + (f"; {dev}" if dev else "")
    return HermesPr(
        branch=candidate_branch(target.name, sha),
        from_sha=ctx.from_sha,
        base=ctx.base_branch,
        files={candidate_path(number): _HEADER + dump_yaml(candidate.to_doc())},
        title=f"hermes: candidata {number} para {target.name} ({sha[:7]})"
        + title_suffix(ctx.path, StageKind.CANDIDATE, target.name, rows),
        body=candidate_body(
            ctx.brand,
            candidate,
            acceptance,
            Extras(ctx.requested, left_out, taken, ctx.path, target),
        ),
        approvers=target.acceptance_approvers,
        brand=ctx.brand,
        notice=approval_pending(
            target.name,
            f"candidata {number}",
            target.acceptance_approvers,
            "Aceite (UAT) da candidata",
            tuple(candidate.digests),
        ),
        outbox=ctx.outbox,
    )


def no_longer_valid(
    targets: Collection[str], tree: FileTree, source: str, env: str
) -> dict[str, str]:
    """Por que cada target do PR substituído não está no novo."""
    there, here = digests_in(tree, source), digests_in(tree, env)
    found: dict[str, str] = {}
    for target in targets:
        if target not in there:
            found[target] = f"não tem mais imagem em {source}"
        elif there[target] == here.get(target):
            found[target] = f"{env} já tem o mesmo digest de {source}"
    return found


def merged_candidate(changed: Sequence[str]) -> int | None:
    """Número da candidata, se o commit só adicionou um manifesto (merge do PR da candidata)."""
    numbers = [parse_candidate_path(p) for p in changed]
    return numbers[0] if len(numbers) == 1 and numbers[0] is not None else None
