"""Confirmação da implantação pelo GitHub Deployments (ADR 0031). Puro: sem IO.

O CD (Argo CD Notifications, Flux, um script) cria um Deployment no repositório com ``ref`` = o
commit da ``main`` que ele aplicou e ``environment`` = o ambiente do Hermes (``dev``) ou o
ambiente e o target (``dev/loja-api``), e posta o estado (``success``, ``failure``, ``error``).
Aqui se decide, a partir do que o GitHub tem, se a promoção já está no ambiente.
"""

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from enum import StrEnum

__all__ = [
    "DEFAULT_MINUTES",
    "DEPLOY_RULE",
    "MAX_MINUTES",
    "NO_DEPLOY_CHECK",
    "DeployCheck",
    "DeployPrefs",
    "Deployment",
    "NotDeployed",
    "Verdict",
    "cause_hint",
    "deployment_names",
    "judge",
    "judge_targets",
    "latest_state",
    "resolve_check",
]

DEPLOY_RULE = "DPL001"
"""A promoção não foi confirmada no ambiente: nada segue (próximo passo, Release)."""
DEFAULT_MINUTES = 15
MAX_MINUTES = 30
"""Teto do prazo: o job de entrega tem 45 minutos e ainda faz smoke e PRs."""
_FAILED = frozenset({"failure", "error"})
_IGNORED = frozenset({"inactive"})
"""``inactive``: o GitHub marca assim o deployment que um mais novo substituiu."""


@dataclass(frozen=True)
class DeployPrefs:
    """Um nível da configuração (org, repo ou ambiente). ``None`` = herda."""

    confirm: bool | None = None
    minutes: int | None = None


@dataclass(frozen=True)
class DeployCheck:
    """O que vale num ambiente: confirmar a implantação e em quanto tempo."""

    confirm: bool = False
    minutes: int = DEFAULT_MINUTES


NO_DEPLOY_CHECK = DeployCheck()


def resolve_check(*levels: DeployPrefs | None) -> DeployCheck:
    """Do mais geral ao mais específico (org, repo, ambiente): o mais específico vence."""
    check = NO_DEPLOY_CHECK
    for level in (lv for lv in levels if lv is not None):
        confirm = check.confirm if level.confirm is None else level.confirm
        minutes = check.minutes if level.minutes is None else level.minutes
        check = DeployCheck(confirm, minutes)
    return check


@dataclass(frozen=True)
class Deployment:
    """Um GitHub Deployment e o estado mais recente dele (``None`` = sem estado)."""

    id: int
    sha: str
    environment: str
    state: str | None
    description: str = ""
    url: str = ""


@dataclass(frozen=True)
class NotDeployed:
    """Uma promoção que o CD não confirmou nesta execução (DPL001): o caminho até produção do
    PR de código mostra o ambiente sem a mudança, e o próximo passo, bloqueado."""

    env: str
    commit: str
    """Commit da ``main`` (o da promoção) que não foi confirmado."""
    targets: tuple[str, ...]
    failed: bool
    """O CD informou ``failure``/``error`` (``False``: prazo esgotado ou sem leitura)."""
    line: str = ""


def cause_hint(numbers: Sequence[int]) -> str:
    """O que destrava a main depois de uma promoção que não implantou: desfazer a causa (o PR de
    código que a promoção levou), não o commit da promoção (que deixa a mudança na ``main``)."""
    if not numbers:
        what = "o PR de código que a promoção levou"
    elif len(numbers) == 1:
        what = f"o PR de código que a promoção levou, #{numbers[0]}"
    else:
        listed = ", ".join(f"#{n}" for n in numbers)
        what = f"o PR de código que causou a falha, entre os que a promoção levou ({listed})"
    return (
        f"Para destravar, reverta {what} (botão Revert do GitHub) ou corrija num PR 'fix: ...'. "
        "Reverter o commit da promoção não resolve: a mudança continua na main"
    )


class Verdict(StrEnum):
    """O que o GitHub diz da implantação."""

    CONFIRMED = "confirmada"
    FAILED = "falhou"
    PENDING = "pendente"


def latest_state(states: Sequence[str]) -> str | None:
    """Estado que vale, dos estados do deployment do mais novo ao mais antigo."""
    return next((s for s in states if s not in _IGNORED), None)


def deployment_names(env: str, targets: Sequence[str]) -> tuple[str, ...]:
    """Nomes de ``environment`` que confirmam o ambiente: ele inteiro e cada target."""
    return (env, *(f"{env}/{t}" for t in sorted(set(targets))))


def judge(
    found: Sequence[Deployment], covers: Callable[[str], bool]
) -> tuple[Verdict, Deployment | None]:
    """Algum deployment do commit (ou de um descendente) com ``success`` confirma. Senão, o mais
    novo deles decide: ``failure``/``error`` falhou; qualquer outro estado (ou nenhum) espera."""
    mine = sorted((d for d in found if covers(d.sha)), key=lambda d: d.id, reverse=True)
    done = next((d for d in mine if d.state == "success"), None)
    if done is not None:
        return Verdict.CONFIRMED, done
    if mine and mine[0].state in _FAILED:
        return Verdict.FAILED, mine[0]
    return Verdict.PENDING, mine[0] if mine else None


def judge_targets(
    found: Sequence[Deployment], env: str, targets: Sequence[str], covers: Callable[[str], bool]
) -> tuple[Verdict, Deployment | None]:
    """Cada target precisa da confirmação do ambiente inteiro ou da dele (``env/target``).

    Um target que falhou basta para falhar; sem targets, vale o ambiente inteiro."""
    if not targets:
        return judge([d for d in found if d.environment == env], covers)
    result: tuple[Verdict, Deployment | None] | None = None
    for target in sorted(set(targets)):
        names = {env, f"{env}/{target}"}
        verdict = judge([d for d in found if d.environment in names], covers)
        if verdict[0] is Verdict.FAILED:
            return verdict
        if result is None or result[0] is Verdict.CONFIRMED:
            result = verdict
    return result or (Verdict.CONFIRMED, None)
