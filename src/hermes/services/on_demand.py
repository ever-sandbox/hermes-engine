"""Promoção sob demanda (``hermes promote --ambiente``): abre pelo ``workflow_dispatch`` o
mesmo PR que a cadeia automática abriria para o ambiente pedido (ADR 0019).

Os digests vêm do overlay do ambiente de origem (``promove_de``). Destino produtivo abre a
candidata; os demais, a promoção comum. O dispatch só abre o PR: CI, aprovações e
congelamento continuam valendo nele.
"""

from collections.abc import Sequence
from dataclasses import dataclass

from hermes.adapters.github_prs import PullRequests
from hermes.adapters.worktree import FileTree
from hermes.contracts.repo_config import HermesRepoConfig
from hermes.domain.findings import ExitCode
from hermes.domain.promotion import EnvSpec
from hermes.domain.release import differing_digests
from hermes.services.candidate import ReleaseContext, Tagger, open_candidate
from hermes.services.overlays import digests_in, origins_in
from hermes.services.promote import env_specs
from hermes.services.promotion_pr import Move, open_promotion

__all__ = ["OnDemandResult", "promote_on_demand", "requested_targets"]


@dataclass(frozen=True)
class OnDemandResult:
    """Código de saída e as linhas para o dev (stdout se passou, stderr se recusou)."""

    code: ExitCode
    lines: tuple[str, ...]


def _refuse(code: ExitCode, message: str) -> OnDemandResult:
    return OnDemandResult(code, (message,))


def requested_targets(values: Sequence[str] | None) -> tuple[str, ...]:
    """Targets pedidos: aceita a flag repetida e lista separada por vírgula; vazio = todos."""
    found = [t.strip() for value in values or () for t in value.split(",")]
    return tuple(dict.fromkeys(t for t in found if t))


def _route(envs: Sequence[EnvSpec], name: str) -> tuple[EnvSpec, EnvSpec] | OnDemandResult:
    """(origem, destino) do ambiente pedido, ou a recusa com código 2."""
    names = ", ".join(e.name for e in envs)
    dest = next((e for e in envs if e.name == name), None)
    if dest is None:
        return _refuse(
            ExitCode.CONFIG_ERROR, f"ambiente '{name}' não existe no hermes.yml (há: {names})"
        )
    source = next((e for e in envs if e.name == dest.promotes_from), None)
    if source is None:
        return _refuse(
            ExitCode.CONFIG_ERROR,
            f"ambiente '{name}' não tem promove_de: ele recebe só build novo da main. "
            "Peça a promoção para um ambiente seguinte da cadeia.",
        )
    return source, dest


def promote_on_demand(
    prs: PullRequests,
    tree: FileTree,
    config: HermesRepoConfig,
    ctx: ReleaseContext,
    env: str,
    tagger: Tagger | None = None,
) -> OnDemandResult:
    """Valida o pedido e abre a promoção (ou a candidata) para ``env``."""
    route = _route(env_specs(config), env)
    if isinstance(route, OnDemandResult):
        return route
    source, dest = route
    if dest.name in ctx.paused:
        return _refuse(
            ExitCode.BLOCKED_BY_POLICY,
            f"ambiente '{dest.name}' está congelado (ciclo.entrega.pausar): nada aberto. "
            "Tire o ambiente de pausar no hermes.yml para promover.",
        )
    available = digests_in(tree, source.name)
    unknown = [t for t in ctx.targets if t not in available]
    if unknown:
        return _refuse(
            ExitCode.CONFIG_ERROR,
            f"target(s) sem imagem em {source.name}: {', '.join(unknown)}",
        )
    differ = differing_digests(available, digests_in(tree, dest.name))
    changes = {t: d for t, d in differ.items() if not ctx.targets or t in ctx.targets}
    if not changes:
        message = f"⚠ nada a promover: {dest.name} já tem os mesmos digests de {source.name}"
        return OnDemandResult(ExitCode.PASS, (message,))
    rejected = ctx.rejected(dest, changes, origins_in(tree, source.name, changes))
    if rejected and (ctx.targets or rejected.keys() == changes.keys()):
        lines = [f"{t}: {why}" for t, why in sorted(rejected.items())]
        lines.append("nada aberto. Para liberar: hermes quarentena mostra o arquivo do PR.")
        return OnDemandResult(ExitCode.BLOCKED_BY_POLICY, tuple(lines))
    if dest.production:
        lines = open_candidate(prs, tree, ctx, source, dest, tagger)
    else:
        origins = origins_in(tree, source.name, available)
        move = Move(dest, available, f"promoção de {source.name}", origins, source.name)
        lines = open_promotion(prs, tree, ctx, move)
    return OnDemandResult(ExitCode.PASS, tuple(lines))
