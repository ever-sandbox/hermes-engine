"""Caso de uso ``hermes promote``: abre o PR de promoção certo depois de um push confiável.

- Build novo (relatório com imagens): PR para o primeiro ambiente com os digests novos.
- Merge de uma promoção para X: PR para o ambiente seguinte com os digests de X.
Ambiente automático ganha auto-merge; congelado (``entrega.pausar``) é pulado.
"""

from collections.abc import Sequence
from dataclasses import dataclass

from hermes.adapters.github_prs import PullRequests
from hermes.adapters.worktree import Worktree
from hermes.adapters.yaml_loader import dump_yaml, load_yaml
from hermes.contracts.repo_config import HermesRepoConfig
from hermes.contracts.report import HermesReport
from hermes.domain.ci_event import EventFacts
from hermes.domain.promotion import (
    OVERLAY_ROOT,
    EnvSpec,
    first_environment,
    next_environment,
    overlay_path,
    promoted_environment,
    promotion_branch,
    with_image_digest,
)

__all__ = ["PromoteInput", "env_specs", "promote"]


@dataclass(frozen=True)
class PromoteInput:
    """Tudo que a promoção precisa saber sobre o commit avaliado."""

    config: HermesRepoConfig
    facts: EventFacts
    report: HermesReport | None
    changed: Sequence[str]
    base_branch: str


@dataclass(frozen=True)
class _Move:
    env: EnvSpec
    digests: dict[str, tuple[str, str]]  # alvo -> (imagem, digest)
    origin: str


def env_specs(config: HermesRepoConfig) -> list[EnvSpec]:
    """Ambientes do hermes.yml no formato do domínio."""
    return [
        EnvSpec(e.nome, e.promove_de, e.automatico, e.producao, e.aprovadores)
        for e in config.ciclo.ambientes
    ]


def _digests_in(tree: Worktree, env: str) -> dict[str, tuple[str, str]]:
    found: dict[str, tuple[str, str]] = {}
    for path in tree.list_files():
        if not path.startswith(OVERLAY_ROOT) or f"/overlays/{env}/" not in path:
            continue
        doc = load_yaml(tree.read(path) or "", path) or {}
        target = path.split("/")[3]
        for image in doc.get("images", []):
            if image.get("digest"):
                found[target] = (str(image["name"]), str(image["digest"]))
    return found


def _decide(
    report: HermesReport | None, changed: Sequence[str], envs: list[EnvSpec], tree: Worktree
) -> _Move | None:
    if report is not None and report.artifacts:
        digests = {a.target: (a.image, a.digest) for a in report.artifacts}
        return _Move(first_environment(envs), digests, "build novo")
    current = promoted_environment(changed, envs)
    nxt = next_environment(envs, current) if current else None
    if current is None or nxt is None:
        return None
    return _Move(nxt, _digests_in(tree, current), f"promoção de {current}")


def _files(tree: Worktree, move: _Move) -> dict[str, str]:
    files: dict[str, str] = {}
    for target, (image, digest) in sorted(move.digests.items()):
        path = overlay_path(target, move.env.name)
        current = load_yaml(tree.read(path) or "", path)
        files[path] = dump_yaml(with_image_digest(current, image, digest))
    return files


def _body(move: _Move, sha: str) -> str:
    rows = "\n".join(f"| `{t}` | `{d[:19]}…` |" for t, (_, d) in sorted(move.digests.items()))
    gate = (
        "Produção: o `Hermes CI` só passa com aprovação de um aprovador que não seja o autor."
        if move.env.production
        else "Auto-merge ligado: entra quando o `Hermes CI` passar."
        if move.env.automatic
        else "Faça o merge para promover."
    )
    return (
        f"Promoção para **{move.env.name}** ({move.origin}, commit `{sha[:7]}`).\n\n"
        f"| Alvo | Digest |\n|---|---|\n{rows}\n\n{gate}\n\n_Aberto pelo Hermes._"
    )


def promote(prs: PullRequests, tree: Worktree, data: PromoteInput) -> list[str]:
    """Abre (no máximo) um PR de promoção e devolve o que foi feito, em linhas legíveis."""
    facts, config = data.facts, data.config
    if not facts.trusted:
        return ["evento não confiável: nenhuma promoção (só push no branch padrão promove)"]
    move = _decide(data.report, data.changed, env_specs(config), tree)
    if move is None or not move.digests:
        return ["nada a promover neste commit"]
    if move.env.name in config.ciclo.entrega.pausar:
        return [f"ambiente {move.env.name} congelado (entrega.pausar): promoção não aberta"]
    branch = promotion_branch(move.env.name, facts.head_sha)
    prs.open_branch_with_files(
        branch, facts.head_sha, _files(tree, move), f"chore(hermes): promover {move.env.name}"
    )
    title = f"hermes: promover {move.env.name} ({facts.head_sha[:7]})"
    number, node_id, url = prs.create(branch, data.base_branch, title, _body(move, facts.head_sha))
    closed = prs.close_open_with_prefix(
        f"hermes/promover-{move.env.name}-", number, f"Substituído por #{number}."
    )
    if move.env.automatic:
        prs.enable_auto_merge(node_id)
    return [f"PR #{number} aberto: {url}", *(f"PR #{n} fechado (substituído)" for n in closed)]
