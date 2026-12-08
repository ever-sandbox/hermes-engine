"""PRs abertos que um merge no ambiente deixa velhos: promoções (depois de um rollback) e
rollbacks (depois de uma promoção). Cada um é refeito sobre a ponta da branch padrão só com o que
ainda vale (ADR 0028).
"""

from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass

from hermes.adapters.github_prs import PullRequests
from hermes.adapters.worktree import FileTree
from hermes.domain.branding import DEFAULT_BRAND
from hermes.domain.four_eyes import add_requesters
from hermes.domain.overlay_images import ImageRef
from hermes.domain.promotion import EnvSpec, Origin, parse_overlay_path, promotion_branch
from hermes.domain.rollback import ROLLBACK_PREFIX, rollback_branch
from hermes.services.candidate import ReleaseContext
from hermes.services.overlays import SUPERSEDED_LABEL, digests_in, origins_in
from hermes.services.pr_texts import superseded_comment

__all__ = ["PromotionCheck", "refresh_promotions", "trim_rollbacks"]


@dataclass(frozen=True)
class PromotionCheck:
    """O digest de uma promoção aberta ainda é o estado desejado do ambiente?"""

    tree: FileTree
    env: EnvSpec
    ctx: ReleaseContext
    first: str

    def invalid(self, target: str, digest: str, origin: Origin | None) -> str | None:
        """Motivo para o target sair do PR, ou ``None``."""
        origins = {target: origin} if origin is not None else {}
        rejected = self.ctx.rejected(self.env, {target: ImageRef("", digest)}, origins)
        if rejected:
            return rejected[target]
        if self.env.name == self.first:
            return self._old_build(target, origin)
        if self.env.production or self.env.promotes_from is None:
            return None
        there = digests_in(self.tree, self.env.promotes_from).get(target)
        if there is not None and there.digest == digest:
            return None
        return f"{self.env.promotes_from} não está mais com este digest"

    def _old_build(self, target: str, origin: Origin | None) -> str | None:
        state = self.ctx.state
        if state is None or origin is None:
            return None
        stale = state.stale_content(frozenset({target}), origin.commit)
        return "o código mudou num commit mais novo; a execução dele entrega" if stale else None


Invalid = Callable[[str, str, Origin | None], str | None]
"""(target, digest, origem) -> motivo para não entrar mais no ambiente, ou ``None``."""


def refresh_promotions(
    prs: PullRequests, env: str, base_sha: str, invalid: Invalid | None = None
) -> list[str]:
    """PRs de promoção abertos para ``env`` refeitos sobre ``base_sha`` com o mesmo conteúdo.

    Depois de um rollback no ambiente, a promoção aberta (de um build mais novo) mexe nos mesmos
    overlays e fica em conflito; o GitHub não roda CI em PR com conflito e ninguém o reabriria.
    O target que não pode mais entrar (digest rejeitado, conteúdo velho) sai, com o motivo.
    """
    lines: list[str] = []
    for number, branch in prs.open_prs_with_prefix(promotion_branch(env, "")):
        files = prs.files_at(number, branch)
        gone = _invalid_targets(files, env, invalid) if invalid is not None else {}
        kept = {p: t for p, t in files.items() if _target_of(p) not in gone}
        lines += [f"⚠ PR #{number}: {t} saiu: {why}" for t, why in sorted(gone.items())]
        if gone and not any(_target_of(p) for p in kept):
            note = superseded_comment(DEFAULT_BRAND, "Fechado: nada mais a promover.", gone)
            prs.close_open_with_prefix(branch, 0, note, SUPERSEDED_LABEL)
            lines.append(f"PR #{number} fechado: nada mais a promover em {env}")
            continue
        message = f"chore(hermes): promover {env} (refeito sobre o rollback)"
        message = add_requesters(message, prs.requesters(number))
        prs.rewrite_branch(branch, base_sha, kept, message)
        lines.append(f"PR #{number} refeito sobre a main depois do rollback de {env}")
    return lines


def _target_of(path: str) -> str | None:
    parsed = parse_overlay_path(path)
    return parsed[0] if parsed is not None else None


def _invalid_targets(files: Mapping[str, str | None], env: str, invalid: Invalid) -> dict[str, str]:
    """Targets do PR que não podem mais entrar, com o motivo."""
    tree = _PrTree(files)
    found = digests_in(tree, env)
    origins = origins_in(tree, env, found)
    reasons = {t: invalid(t, ref.digest, origins.get(t)) for t, ref in found.items()}
    return {t: why for t, why in reasons.items() if why}


@dataclass(frozen=True)
class _PrTree:
    """Os arquivos que um PR muda, lidos como uma árvore."""

    files: Mapping[str, str | None]

    def read(self, rel: str) -> str | None:
        return self.files.get(rel)

    def list_files(self) -> tuple[str, ...]:
        return tuple(p for p, text in self.files.items() if text is not None)


def trim_rollbacks(
    prs: PullRequests, env: str, base_sha: str, promoted: Collection[str]
) -> list[str]:
    """Uma promoção entrou em ``env``: o rollback aberto dos **mesmos** targets fica obsoleto (os
    outros targets dele continuam, num PR refeito)."""
    lines: list[str] = []
    for number, branch in prs.open_prs_with_prefix(rollback_branch(env, "")):
        files = prs.files_at(number, branch)
        targets = {t for t in map(_target_of, files) if t}
        old = targets & set(promoted)
        if not old:
            continue
        if old == targets:
            note = (
                f"Obsoleto: uma promoção mais nova entrou em {env}. Reabra o rollback se ainda "
                "for necessário (Actions → hermes-rollback)."
            )
            prs.close_open_with_prefix(branch, 0, note)
            lines.append(f"PR de rollback #{number} fechado (promoção mais nova em {env})")
            continue
        kept = {p: t for p, t in files.items() if _target_of(p) not in old}
        message = f"{ROLLBACK_PREFIX} {env} (refeito sobre uma promoção)"
        message = add_requesters(message, prs.requesters(number))
        prs.rewrite_branch(branch, base_sha, kept, message)
        lines.append(f"PR de rollback #{number} refeito sem {', '.join(sorted(old))}")
    return lines
