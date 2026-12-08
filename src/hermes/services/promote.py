"""Caso de uso ``hermes promote``: abre o PR de promoção certo depois de um push confiável.

- Build novo (relatório com imagens): PR para o primeiro ambiente com os digests novos.
- Merge de uma promoção para X: PR para o ambiente seguinte com os digests de X; se o
  seguinte é produção, abre a candidata (aceite UAT) em vez da promoção direta.
- Merge da candidata: PR de produção com os digests congelados e o registro do aceite.
- Merge de rollback: suspende a cadeia, refaz as promoções abertas e confere a volta (smoke).
- Build vindo de um PR ``hotfix/``: também abre o PR urgente do hotfix (ADR 0020).
Ambiente automático ganha auto-merge; congelado (``entrega.pausar``) é pulado.

A execução pode ser antiga (lenta, reexecutada): com ``data.state``, tudo é calculado da ponta da
branch padrão, e o que um commit mais novo já mudou fica com a execução dele (ADR 0028).
"""

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, replace

from hermes.adapters.github_prs import PullRequests
from hermes.adapters.worktree import FileTree
from hermes.contracts.repo_config import HermesRepoConfig
from hermes.contracts.report import HermesReport
from hermes.domain.branding import DEFAULT_BRAND, Brand
from hermes.domain.ci_event import EventFacts
from hermes.domain.deployments import resolve_check
from hermes.domain.hotfix import HOTFIX_DIR, is_hotfix_commit, parse_record_path
from hermes.domain.notifications import failure, rollback_done
from hermes.domain.overlay_images import ImageRef
from hermes.domain.promotion import (
    EnvSpec,
    first_environment,
    next_environment,
    parse_overlay_path,
    promoted_environment,
)
from hermes.domain.quarantine import NO_QUARANTINE, Quarantine
from hermes.domain.release import RELEASES_DIR, parse_acceptance_path
from hermes.domain.rollback import is_promotion_commit, is_rollback_commit
from hermes.domain.trail import stages
from hermes.services.candidate import (
    ReleaseContext,
    Tagger,
    merged_candidate,
    open_candidate,
)
from hermes.services.deploy_confirmation import Confirm, Gate, deployment_gate
from hermes.services.four_eyes import Eyes
from hermes.services.hotfix_pr import HotfixInput, open_hotfix
from hermes.services.main_state import MainState, undelivered
from hermes.services.notifications import merged_notice
from hermes.services.outbox import Outbox
from hermes.services.overlays import built_refs, digests_in, origins_in
from hermes.services.production import promote_candidate
from hermes.services.promotion_pr import Move, open_promotion, report_origins
from hermes.services.refresh import PromotionCheck, refresh_promotions, trim_rollbacks
from hermes.services.release import Tags
from hermes.services.released import resume_released
from hermes.services.smoke import SmokeResult
from hermes.services.smoke_scope import held_targets, smoke_scope

__all__ = [
    "PromoteHooks",
    "PromoteInput",
    "SmokeUnavailableError",
    "delivery_step",
    "env_specs",
    "promote",
]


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
    state: MainState | None = None
    quarantine: Quarantine = NO_QUARANTINE
    tags: Tags | None = None
    """Commit de cada tag de versão, para o aviso REL003 (``None``: sem aviso)."""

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
            state=self.state,
            quarantine=self.quarantine,
            tags=self.tags,
            path=stages(env_specs(self.config)),
        )


@dataclass(frozen=True)
class PromoteHooks:
    """Efeitos com contêiner/git, injetados para manter a decisão testável."""

    smoke: Callable[[str, dict[str, ImageRef]], list[SmokeResult]]
    rollback: Callable[[EnvSpec, list[str], str], list[str]]
    was_rolled_back: Callable[[str], bool] = lambda _env: False
    tag_candidate: Tagger | None = None
    delivered: Callable[[str], bool] | None = None
    """A execução de entrega do commit terminou bem? (``None``: não há como saber)."""
    release: Callable[[str, int], list[str]] | None = None
    """Liberação (tags, Release) da candidata ``N`` que entrou no ambiente de produção."""
    release_hotfix: Callable[[str, int], list[str]] | None = None
    """Liberação do hotfix ``N`` que entrou no ambiente de produção (ADR 0020)."""
    confirm: Confirm | None = None
    """Espera o CD confirmar a implantação (ADR 0031); ``None``: não há como saber."""


def env_specs(config: HermesRepoConfig) -> list[EnvSpec]:
    """Ambientes do hermes.yml no formato do domínio."""
    cycle = config.ciclo.implantacao.prefs() if config.ciclo.implantacao else None
    return [
        EnvSpec(
            e.nome,
            e.promove_de,
            e.automatico,
            e.producao,
            e.aprovadores,
            e.smoke,
            e.aceite,
            resolve_check(cycle, e.implantacao.prefs() if e.implantacao else None),
        )
        for e in config.ciclo.ambientes
    ]


def _gate(prs: PullRequests, data: PromoteInput, hooks: PromoteHooks | None, env: EnvSpec) -> Gate:
    """O CD já aplicou o commit no ambiente? (DPL001, ADR 0031)"""
    confirm = hooks.confirm if hooks is not None else None
    head = (data.facts.head_sha, data.changed)
    return deployment_gate(prs, data.outbox, confirm, env, head)


def _touched(changed: Sequence[str]) -> list[str]:
    """Targets com overlay alterado no commit."""
    return list(dict.fromkeys(p[0] for p in map(parse_overlay_path, changed) if p is not None))


def _overtaken(data: PromoteInput, env: str) -> tuple[str | None, frozenset[str]]:
    """(commit mais novo que mexeu no ambiente, targets que commits mais novos mudaram nele)."""
    if data.state is None or data.state.current:
        return None, frozenset()
    return data.state.touched_after(env), data.state.overtaken(env)


def _smoke(
    data: PromoteInput,
    hooks: PromoteHooks | None,
    env: EnvSpec,
    digests: dict[str, ImageRef],
) -> tuple[list[str], list[str]]:
    """(linhas, targets que falharam); infraestrutura fora do ar levanta erro."""
    if not env.smoke or hooks is None or not digests:
        return [], []
    results = hooks.smoke(env.name, digests)
    lines = [f"smoke {r.target}@{env.name}: {r.detail}" for r in results]
    if any(r.infra for r in results):
        raise SmokeUnavailableError("\n".join(lines))
    failed = [r.target for r in results if not r.ok]
    if failed:
        what = f"smoke falhou em {env.name}"
        data.outbox.add(failure(f"smoke em {env.name}", what, failed))
    return lines, failed


def _verify(
    prs: PullRequests,
    tree: FileTree,
    data: PromoteInput,
    hooks: PromoteHooks | None,
    env: EnvSpec,
    overtaken: frozenset[str],
) -> tuple[list[str], list[str], dict[str, str]]:
    """Smoke do que este commit mudou: (linhas, targets a voltar, targets que não seguem)."""
    nxt = next_environment(env_specs(data.config), env.name)
    delivered = hooks.delivered if hooks is not None else None
    scope = smoke_scope(tree, data.state, env, nxt, _touched(data.changed), delivered)
    wanted = (scope.tested | scope.restored) - overtaken
    digests = {t: d for t, d in digests_in(tree, env.name).items() if t in wanted}
    lines, failed = _smoke(data, hooks, env, digests)
    held = {
        **(held_targets(prs, env.name) if nxt is not None else {}),
        **{t: f"a versão restaurada falhou no smoke de {env.name}" for t in failed},
    }
    return lines, [t for t in failed if t in scope.tested], held


def _after_promotion(
    prs: PullRequests,
    tree: FileTree,
    data: PromoteInput,
    hooks: PromoteHooks | None,
    current: EnvSpec,
) -> list[str]:
    gate = _gate(prs, data, hooks, current)
    if not gate.open:
        return gate.lines  # sem smoke, sem próximo passo e sem Release
    return gate.lines + _deployed(prs, tree, data, hooks, current)


def _deployed(
    prs: PullRequests,
    tree: FileTree,
    data: PromoteInput,
    hooks: PromoteHooks | None,
    current: EnvSpec,
) -> list[str]:
    """Smoke e o próximo passo, com o commit já no ambiente."""
    nxt = next_environment(env_specs(data.config), current.name)
    newer, overtaken = _overtaken(data, current.name)
    lines, failed, held = _verify(prs, tree, data, hooks, current, overtaken)
    if failed and hooks is not None:
        reason = f"smoke falhou em {current.name}: {', '.join(failed)}"
        return lines + hooks.rollback(current, failed, reason)
    if newer is not None and nxt is not None:
        return [
            *lines,
            f"{current.name} mudou depois deste commit ({newer[:7]}): a próxima etapa é da "
            "execução dele",
        ]
    every = digests_in(tree, current.name)
    release = replace(data.release, held=held)
    if nxt is None:
        return [
            *lines,
            f"{current.name} é o último ambiente: ciclo concluído",
            *_release(data, hooks, current, overtaken),
        ]
    if nxt.production:
        if nxt.name in data.config.ciclo.entrega.pausar:
            return [*lines, f"ambiente {nxt.name} congelado (entrega.pausar): sem candidata"]
        tagger = hooks.tag_candidate if hooks is not None else None
        return lines + open_candidate(prs, tree, release, current, nxt, tagger)
    origins = origins_in(tree, current.name, every)
    move = Move(nxt, every, f"promoção de {current.name}", origins, current.name)
    return lines + open_promotion(prs, tree, release, move)


def _release(
    data: PromoteInput, hooks: PromoteHooks | None, env: EnvSpec, overtaken: frozenset[str]
) -> list[str]:
    if not env.production or hooks is None:
        return []
    undone = sorted(overtaken & set(_touched(data.changed)))
    if undone:
        what = ", ".join(undone)
        return [f"⚠ {env.name}: {what} já mudou num commit mais novo; sem tag nem Release"]
    numbers = [n for n in map(parse_acceptance_path, data.changed) if n is not None]
    if hooks.release is not None and numbers:
        return [line for n in sorted(numbers) for line in hooks.release(env.name, n)]
    hotfixes = [n for n in map(parse_record_path, data.changed) if n is not None]
    hotfix = is_hotfix_commit(data.head_subject) and len(hotfixes) == 1
    if hooks.release_hotfix is not None and hotfix:
        return hooks.release_hotfix(env.name, hotfixes[0])
    return []


def promote(
    prs: PullRequests, tree: FileTree, data: PromoteInput, hooks: PromoteHooks | None = None
) -> list[str]:
    """Decide e executa: promoção inicial, smoke + próxima promoção, ou rollback."""
    if not data.facts.trusted:
        return ["evento não confiável: nenhuma promoção (só push no branch padrão promove)"]
    if data.state is not None and not data.state.on_main():
        sha = data.facts.head_sha[:7]
        return [f"⚠ {sha} não está no histórico da branch padrão: nada entregue"]
    lines = delivery_step(prs, tree, data, hooks)
    lines += _deliver_build(prs, tree, data, lines)
    if data.report is None or not _delivers_hotfix(data):
        return lines
    return lines + open_hotfix(prs, tree, HotfixInput(data.config, data.report, data.release))


def _delivers_hotfix(data: PromoteInput) -> bool:
    """Merge de rollback ou de candidata não traz hotfix; nem a execução que a produção passou."""
    if is_rollback_commit(data.head_subject) or merged_candidate(data.changed) is not None:
        return False
    prod = next((e.name for e in env_specs(data.config) if e.production), None)
    return prod is None or _overtaken(data, prod)[0] is None


def delivery_step(
    prs: PullRequests, tree: FileTree, data: PromoteInput, hooks: PromoteHooks | None
) -> list[str]:
    """Etapa que o commit pede (merge de promoção, candidata, rollback ou liberação); vazia se for
    código."""
    envs = env_specs(data.config)
    if is_rollback_commit(data.head_subject):
        return _after_rollback(prs, tree, data, hooks, envs)
    candidate = merged_candidate(data.changed)
    if candidate is not None:
        return promote_candidate(prs, tree, data.release, envs, candidate)
    tagger = hooks.tag_candidate if hooks is not None else None
    resumed = resume_released(prs, tree, data.release, envs, data.changed, tagger)
    return resumed + _from_overlays(prs, tree, data, hooks, envs)


def _after_rollback(
    prs: PullRequests,
    tree: FileTree,
    data: PromoteInput,
    hooks: PromoteHooks | None,
    envs: list[EnvSpec],
) -> list[str]:
    """Suspende a cadeia, refaz as promoções abertas e confere os targets que voltaram."""
    lines = ["merge de rollback: cadeia de promoção suspensa até o próximo build"]
    name = promoted_environment(data.changed, envs)
    env = next((e for e in envs if e.name == name), None)
    if env is None:
        return lines
    touched = _touched(data.changed)
    data.outbox.add(rollback_done(env.name, touched))
    check = PromotionCheck(tree, env, data.release, first_environment(envs).name)
    lines += refresh_promotions(prs, env.name, data.release.from_sha, check.invalid)
    gate = _gate(prs, data, hooks, env)
    lines += gate.lines
    if not gate.open:
        return lines
    _, overtaken = _overtaken(data, env.name)
    back = {
        t: d for t, d in digests_in(tree, env.name).items() if t in touched and t not in overtaken
    }
    found, failed = _smoke(data, hooks, env, back)
    lines += found
    if failed:
        # Nada de rollback em cascata: voltar mais ainda é decisão de alguém.
        lines.append(
            f"⚠ {env.name}: a versão restaurada de {', '.join(failed)} também falhou no smoke. "
            "Confira o ambiente; para outra versão, use hermes-rollback com target e digest"
        )
    return lines


def _deliver_build(
    prs: PullRequests, tree: FileTree, data: PromoteInput, done: list[str]
) -> list[str]:
    """Imagens deste build que ainda não chegaram ao primeiro ambiente."""
    report = data.report
    if report is None or not report.artifacts:
        return [] if done else ["nada a promover neste commit"]
    state, first = data.state, first_environment(env_specs(data.config))
    built = built_refs(report.artifacts)
    pending = (
        frozenset(undelivered(state.repo, state.tip, first.name, data.quarantine))
        if state is not None
        else frozenset[str]()
    )
    if done:
        # Merge de promoção nunca é "build novo": só retoma o que um push anterior não entregou.
        built = {t: d for t, d in built.items() if t in pending}
        if not built:
            return []
    dropped = _outdated(data, tree, first.name, frozenset(built))
    digests = {t: d for t, d in built.items() if t not in dropped}
    origins = report_origins(report, digests)
    move = Move(first, digests, "build novo", origins, dropped=dropped, pending=pending)
    return open_promotion(prs, tree, data.release, move)


def _outdated(
    data: PromoteInput, tree: FileTree, env: str, built: frozenset[str]
) -> dict[str, str]:
    """Targets que esta execução (antiga) não deve entregar: a main já está na frente."""
    state = data.state
    if state is None or state.current:
        return {}
    here = digests_in(tree, env)
    origins = origins_in(tree, env, here)
    found: dict[str, str] = {
        t: "o código mudou num commit mais novo; a execução dele entrega"
        for t in state.stale_content(built)
    }
    for target in built - set(found):
        origin = origins.get(target)
        if origin is not None and (origin.commit == state.sha or state.newer(origin.commit)):
            found[target] = f"{env} já tem o build {origin.commit[:7]}, que não é mais antigo"
    return found


def _from_overlays(
    prs: PullRequests,
    tree: FileTree,
    data: PromoteInput,
    hooks: PromoteHooks | None,
    envs: list[EnvSpec],
) -> list[str]:
    records = (RELEASES_DIR + "/", HOTFIX_DIR + "/")
    overlays = [p for p in data.changed if not p.startswith(records)]
    current = promoted_environment(overlays, envs)
    if current is None:
        return []
    subject = data.head_subject
    promotion = is_promotion_commit(subject) or is_hotfix_commit(subject)
    if hooks is not None and not promotion and hooks.was_rolled_back(current):
        return [f"{current} voltou a um digest anterior (rollback): cadeia suspensa"]
    env = next(e for e in envs if e.name == current)
    if promotion:
        head = (data.facts.head_sha, is_hotfix_commit(subject), _touched(data.changed))
        merged_notice(prs, tree, data.outbox, current, head)
    closed = trim_rollbacks(prs, current, data.release.from_sha, _touched(data.changed))
    return closed + _after_promotion(prs, tree, data, hooks, env)
