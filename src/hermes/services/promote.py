"""Caso de uso ``hermes promote``: abre o PR de promoção certo depois de um push confiável.

- Build novo (relatório com imagens): PR para o primeiro ambiente com os digests novos.
- Merge de uma promoção para X: PR para o ambiente seguinte com os digests de X; se o
  seguinte é produção, abre a candidata (aceite UAT) em vez da promoção direta.
- Merge da candidata: PR de produção com os digests congelados e o registro do aceite.
- Build vindo de um PR ``hotfix/``: também abre o PR urgente do hotfix (ADR 0020).
Ambiente automático ganha auto-merge; congelado (``entrega.pausar``) é pulado.
"""

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field

from hermes.adapters.github_prs import PullRequests
from hermes.adapters.worktree import Worktree
from hermes.contracts.repo_config import HermesRepoConfig
from hermes.contracts.report import HermesReport
from hermes.domain.branding import DEFAULT_BRAND, Brand
from hermes.domain.ci_event import EventFacts
from hermes.domain.hotfix import HOTFIX_DIR, is_hotfix_commit, parse_record_path
from hermes.domain.notifications import failure, rollback_done
from hermes.domain.promotion import (
    EnvSpec,
    first_environment,
    next_environment,
    parse_overlay_path,
    promoted_environment,
)
from hermes.domain.release import RELEASES_DIR, differing_digests, parse_acceptance_path
from hermes.domain.rollback import is_promotion_commit, is_rollback_commit, rollback_branch
from hermes.services.candidate import (
    ReleaseContext,
    Tagger,
    merged_candidate,
    open_candidate,
    promote_candidate,
)
from hermes.services.four_eyes import Eyes
from hermes.services.hotfix_pr import HotfixInput, open_hotfix
from hermes.services.notifications import merged_notice
from hermes.services.outbox import Outbox
from hermes.services.overlays import digests_in, origins_in, refresh_promotions
from hermes.services.promotion_pr import Move, open_promotion, report_origins
from hermes.services.smoke import SmokeResult

__all__ = ["PromoteHooks", "PromoteInput", "SmokeUnavailableError", "env_specs", "promote"]


class SmokeUnavailableError(RuntimeError):
    """Smoke não pôde rodar (infraestrutura): nem rollback nem próxima promoção."""


@dataclass(frozen=True)
class PromoteInput:
    """Tudo que a promoção precisa saber sobre o commit avaliado."""

    config: HermesRepoConfig
    facts: EventFacts
    report: HermesReport | None
    changed: Sequence[str]
    base_branch: str
    head_subject: str = ""
    dev_mode: bool = False
    brand: Brand = DEFAULT_BRAND
    outbox: Outbox = field(default_factory=Outbox)
    eyes: Eyes = field(default_factory=Eyes)

    @property
    def release(self) -> ReleaseContext:
        """Contexto para candidata e aceite."""
        paused = tuple(self.config.ciclo.entrega.pausar)
        return ReleaseContext(
            self.facts.head_sha,
            self.base_branch,
            self.dev_mode,
            paused,
            self.brand,
            outbox=self.outbox,
            eyes=self.eyes,
        )


@dataclass(frozen=True)
class PromoteHooks:
    """Efeitos com contêiner/git, injetados para manter a decisão testável."""

    smoke: Callable[[str, dict[str, tuple[str, str]]], list[SmokeResult]]
    rollback: Callable[[EnvSpec, list[str], str], list[str]]
    was_rolled_back: Callable[[str], bool] = lambda _env: False
    tag_candidate: Tagger | None = None
    release: Callable[[str, int], list[str]] | None = None
    """Liberação (tags, Release) da candidata ``N`` que entrou no ambiente de produção."""
    release_hotfix: Callable[[str, int], list[str]] | None = None
    """Liberação do hotfix ``N`` que entrou no ambiente de produção (ADR 0020)."""


def env_specs(config: HermesRepoConfig) -> list[EnvSpec]:
    """Ambientes do hermes.yml no formato do domínio."""
    return [
        EnvSpec(e.nome, e.promove_de, e.automatico, e.producao, e.aprovadores, e.smoke, e.aceite)
        for e in config.ciclo.ambientes
    ]


def _touched(changed: Sequence[str]) -> list[str]:
    """Targets com overlay alterado no commit."""
    return [p[0] for p in map(parse_overlay_path, changed) if p is not None]


def _open(prs: PullRequests, tree: Worktree, move: Move, data: PromoteInput) -> list[str]:
    return open_promotion(prs, tree, data.release, move)


def _after_promotion(
    prs: PullRequests,
    tree: Worktree,
    data: PromoteInput,
    hooks: PromoteHooks | None,
    current: EnvSpec,
) -> list[str]:
    envs = env_specs(data.config)
    digests = digests_in(tree, current.name)
    lines: list[str] = []
    if current.smoke and hooks is not None:
        results = hooks.smoke(current.name, digests)
        lines += [f"smoke {r.target}@{current.name}: {r.detail}" for r in results]
        if any(r.infra for r in results):
            raise SmokeUnavailableError("\n".join(lines))
        failed = [r.target for r in results if not r.ok]
        if failed:
            reason = f"smoke falhou em {current.name}: {', '.join(failed)}"
            data.outbox.add(
                failure(f"smoke em {current.name}", f"smoke falhou em {current.name}", failed)
            )
            return lines + hooks.rollback(current, failed, reason)
    nxt = next_environment(envs, current.name)
    if nxt is None:
        return [
            *lines,
            f"{current.name} é o último ambiente: ciclo concluído",
            *_release(data, hooks, current),
        ]
    if nxt.production:
        if nxt.name in data.config.ciclo.entrega.pausar:
            return [*lines, f"ambiente {nxt.name} congelado (entrega.pausar): sem candidata"]
        tagger = hooks.tag_candidate if hooks is not None else None
        return lines + open_candidate(prs, tree, data.release, current, nxt, tagger)
    origins = origins_in(tree, current.name, digests)
    move = Move(nxt, digests, f"promoção de {current.name}", origins)
    return lines + _open(prs, tree, move, data)


def _release(data: PromoteInput, hooks: PromoteHooks | None, env: EnvSpec) -> list[str]:
    if not env.production or hooks is None:
        return []
    numbers = [n for n in map(parse_acceptance_path, data.changed) if n is not None]
    if hooks.release is not None and len(numbers) == 1:
        return hooks.release(env.name, numbers[0])
    hotfixes = [n for n in map(parse_record_path, data.changed) if n is not None]
    hotfix = is_hotfix_commit(data.head_subject) and len(hotfixes) == 1
    if hooks.release_hotfix is not None and hotfix:
        return hooks.release_hotfix(env.name, hotfixes[0])
    return []


def promote(
    prs: PullRequests, tree: Worktree, data: PromoteInput, hooks: PromoteHooks | None = None
) -> list[str]:
    """Decide e executa: promoção inicial, smoke + próxima promoção, ou rollback."""
    facts, config = data.facts, data.config
    if not facts.trusted:
        return ["evento não confiável: nenhuma promoção (só push no branch padrão promove)"]
    envs = env_specs(config)
    if is_rollback_commit(data.head_subject):
        lines = ["merge de rollback: cadeia de promoção suspensa até o próximo build"]
        env = promoted_environment(data.changed, envs)
        if env:
            data.outbox.add(rollback_done(env, _touched(data.changed)))
        return lines + (refresh_promotions(prs, env, facts.head_sha) if env else [])
    candidate = merged_candidate(data.changed)
    if candidate is not None:
        return promote_candidate(prs, tree, data.release, envs, candidate)
    lines = _from_overlays(prs, tree, data, hooks, envs)
    if data.report is None:
        return lines
    return lines + open_hotfix(prs, tree, HotfixInput(config, data.report, data.release))


def _from_overlays(
    prs: PullRequests,
    tree: Worktree,
    data: PromoteInput,
    hooks: PromoteHooks | None,
    envs: list[EnvSpec],
) -> list[str]:
    records = (RELEASES_DIR + "/", HOTFIX_DIR + "/")
    overlays = [p for p in data.changed if not p.startswith(records)]
    current = promoted_environment(overlays, envs)
    # Merge de promoção nunca é "build novo", mesmo que algo tenha sido construído.
    if current is None and data.report is not None and data.report.artifacts:
        report = data.report
        first = first_environment(envs)
        built = {a.target: (a.image, a.digest) for a in report.artifacts}
        digests = differing_digests(built, digests_in(tree, first.name))
        if not digests:
            return [f"imagens iguais às de {first.name} (cache de conteúdo): nada a promover"]
        origins = report_origins(report, digests)
        move = Move(first, digests, "build novo", origins)
        return _open(prs, tree, move, data)
    if current is None:
        return ["nada a promover neste commit"]
    subject = data.head_subject
    promotion = is_promotion_commit(subject) or is_hotfix_commit(subject)
    if hooks is not None and not promotion and hooks.was_rolled_back(current):
        return [f"{current} voltou a um digest anterior (rollback): cadeia suspensa"]
    env = next(e for e in envs if e.name == current)
    if promotion:
        head = (data.facts.head_sha, is_hotfix_commit(subject), _touched(data.changed))
        merged_notice(prs, tree, data.outbox, current, head)
    stale = prs.close_open_with_prefix(
        rollback_branch(current, ""),
        0,
        f"Obsoleto: uma promoção mais nova entrou em {current}. Reabra o rollback se ainda for "
        "necessário (Actions → hermes-rollback).",
    )
    closed = [f"PR de rollback #{n} fechado (promoção mais nova em {current})" for n in stale]
    return closed + _after_promotion(prs, tree, data, hooks, env)
