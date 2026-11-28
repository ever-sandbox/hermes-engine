"""Caso de uso ``hermes promote``: abre o PR de promoção certo depois de um push confiável.

- Build novo (relatório com imagens): PR para o primeiro ambiente com os digests novos.
- Merge de uma promoção para X: PR para o ambiente seguinte com os digests de X.
Ambiente automático ganha auto-merge; congelado (``entrega.pausar``) é pulado.
"""

from collections.abc import Callable, Sequence
from dataclasses import dataclass

from hermes.adapters.github_prs import PullRequests
from hermes.adapters.worktree import Worktree
from hermes.adapters.yaml_loader import dump_yaml, load_yaml
from hermes.contracts.repo_config import HermesRepoConfig
from hermes.contracts.report import HermesReport
from hermes.domain.ci_event import EventFacts
from hermes.domain.promotion import (
    EnvSpec,
    first_environment,
    next_environment,
    overlay_path,
    parse_overlay_path,
    promoted_environment,
    promotion_branch,
    with_image_digest,
)
from hermes.domain.rollback import is_rollback_commit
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


@dataclass(frozen=True)
class PromoteHooks:
    """Efeitos com contêiner/git, injetados para manter a decisão testável."""

    smoke: Callable[[str, dict[str, tuple[str, str]]], list[SmokeResult]]
    rollback: Callable[[EnvSpec, list[str], str], list[str]]
    was_rolled_back: Callable[[str], bool] = lambda _env: False


@dataclass(frozen=True)
class _Move:
    env: EnvSpec
    digests: dict[str, tuple[str, str]]  # alvo -> (imagem, digest)
    origin: str


def env_specs(config: HermesRepoConfig) -> list[EnvSpec]:
    """Ambientes do hermes.yml no formato do domínio."""
    return [
        EnvSpec(e.nome, e.promove_de, e.automatico, e.producao, e.aprovadores, e.smoke)
        for e in config.ciclo.ambientes
    ]


def _digests_in(tree: Worktree, env: str) -> dict[str, tuple[str, str]]:
    found: dict[str, tuple[str, str]] = {}
    for path in tree.list_files():
        parsed = parse_overlay_path(path)
        if parsed is None or parsed[1] != env:
            continue
        doc = load_yaml(tree.read(path) or "", path) or {}
        for image in doc.get("images", []):
            if image.get("digest"):
                found[parsed[0]] = (str(image["name"]), str(image["digest"]))
    return found


def _files(tree: Worktree, move: _Move) -> dict[str, str]:
    files: dict[str, str] = {}
    for target, (image, digest) in sorted(move.digests.items()):
        path = overlay_path(target, move.env.name)
        current = load_yaml(tree.read(path) or "", path)
        files[path] = dump_yaml(with_image_digest(current, image, digest))
    return files


def _body(move: _Move, sha: str) -> str:
    rows = "\n".join(f"| `{t}` | `{d[:19]}…` |" for t, (_, d) in sorted(move.digests.items()))
    if move.env.production:
        gate = (
            "Produção: o `Hermes CI` só passa com aprovação de um aprovador que não seja o autor."
        )
    elif move.env.automatic:
        gate = "Auto-merge ligado: entra quando o `Hermes CI` passar."
    else:
        gate = "Faça o merge para promover."
    return (
        f"Promoção para **{move.env.name}** ({move.origin}, commit `{sha[:7]}`).\n\n"
        f"| Alvo | Digest |\n|---|---|\n{rows}\n\n{gate}\n\n_Aberto pelo Hermes._"
    )


def _open(prs: PullRequests, tree: Worktree, move: _Move, data: PromoteInput) -> list[str]:
    sha = data.facts.head_sha
    if move.env.name in data.config.ciclo.entrega.pausar:
        return [f"ambiente {move.env.name} congelado (entrega.pausar): promoção não aberta"]
    branch = promotion_branch(move.env.name, sha)
    prs.open_branch_with_files(
        branch, sha, _files(tree, move), f"chore(hermes): promover {move.env.name}"
    )
    title = f"hermes: promover {move.env.name} ({sha[:7]})"
    number, node_id, url = prs.create(branch, data.base_branch, title, _body(move, sha))
    closed = prs.close_open_with_prefix(
        f"hermes/promover-{move.env.name}-", number, f"Substituído por #{number}."
    )
    if move.env.automatic:
        prs.enable_auto_merge(node_id)
    return [f"PR #{number} aberto: {url}", *(f"PR #{n} fechado (substituído)" for n in closed)]


def _after_promotion(
    prs: PullRequests,
    tree: Worktree,
    data: PromoteInput,
    hooks: PromoteHooks | None,
    current: EnvSpec,
) -> list[str]:
    envs = env_specs(data.config)
    digests = _digests_in(tree, current.name)
    lines: list[str] = []
    if current.smoke and hooks is not None:
        results = hooks.smoke(current.name, digests)
        lines += [f"smoke {r.target}@{current.name}: {r.detail}" for r in results]
        if any(r.infra for r in results):
            raise SmokeUnavailableError("\n".join(lines))
        failed = [r.target for r in results if not r.ok]
        if failed:
            reason = f"smoke falhou em {current.name}: {', '.join(failed)}"
            return lines + hooks.rollback(current, failed, reason)
    nxt = next_environment(envs, current.name)
    if nxt is None:
        return [*lines, f"{current.name} é o último ambiente: ciclo concluído"]
    move = _Move(nxt, digests, f"promoção de {current.name}")
    return lines + _open(prs, tree, move, data)


def promote(
    prs: PullRequests, tree: Worktree, data: PromoteInput, hooks: PromoteHooks | None = None
) -> list[str]:
    """Decide e executa: promoção inicial, smoke + próxima promoção, ou rollback."""
    facts, config = data.facts, data.config
    if not facts.trusted:
        return ["evento não confiável: nenhuma promoção (só push no branch padrão promove)"]
    if is_rollback_commit(data.head_subject):
        return ["merge de rollback: cadeia de promoção suspensa até o próximo build"]
    envs = env_specs(config)
    current = promoted_environment(data.changed, envs)
    # Merge de promoção nunca é "build novo", mesmo que algo tenha sido construído.
    if current is None and data.report is not None and data.report.artifacts:
        digests = {a.target: (a.image, a.digest) for a in data.report.artifacts}
        return _open(prs, tree, _Move(first_environment(envs), digests, "build novo"), data)
    if current is None:
        return ["nada a promover neste commit"]
    if hooks is not None and hooks.was_rolled_back(current):
        return [f"{current} voltou a um digest anterior (rollback): cadeia suspensa"]
    env = next(e for e in envs if e.name == current)
    return _after_promotion(prs, tree, data, hooks, env)
