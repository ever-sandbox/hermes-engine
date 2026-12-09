"""Caminho de uma mudança até produção (Fase C): as etapas, onde ela está e o que falta.

As etapas são as do ciclo, em ordem: o PR de código, cada ambiente da cadeia e, antes do
ambiente de produção que promove de outro, a candidata (ADR 0012). No ciclo padrão são 5:
código → dev → homolog → candidata → prod.
"""

import re
from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum

from hermes.domain.promotion import EnvSpec, next_environment
from hermes.domain.reviewers import mentions

__all__ = [
    "CODE_PR",
    "Stage",
    "StageKind",
    "StageState",
    "blocked_text",
    "code_pr_number",
    "path_line",
    "stage_of",
    "stages",
    "step_label",
    "waiting_text",
]

_PR_SUFFIX = re.compile(r"\(#([1-9][0-9]*)\)\s*$")


class StageKind(StrEnum):
    CODE = "codigo"
    ENV = "ambiente"
    CANDIDATE = "candidata"


class StageState(StrEnum):
    DONE = "✅"
    WAITING = "⏳"
    TODO = "○"
    FAILED = "❌"
    """A promoção entrou no git, mas o CD informou falha na implantação (DPL001)."""
    UNCONFIRMED = "⚠️"
    """A promoção entrou no git, mas a implantação não foi confirmada no prazo (DPL001)."""


@dataclass(frozen=True)
class Stage:
    """Uma etapa do caminho: o nome que o humano lê e o ambiente dela (vazio no código)."""

    label: str
    kind: StageKind
    env: EnvSpec | None = None


CODE_PR = Stage("código", StageKind.CODE)


def stages(envs: Sequence[EnvSpec]) -> tuple[Stage, ...]:
    """Etapas do ciclo em ordem; ambiente fora da cadeia (sem origem alcançável) fica de fora."""
    found: list[Stage] = [CODE_PR]
    current = next((e for e in envs if e.promotes_from is None), None)
    seen: set[str] = set()
    while current is not None and current.name not in seen:
        seen.add(current.name)
        if current.production and current.promotes_from:
            found.append(Stage("candidata", StageKind.CANDIDATE, current))
        found.append(Stage(current.name, StageKind.ENV, current))
        current = next_environment(envs, current.name)
    return tuple(found)


def stage_of(path: Sequence[Stage], kind: StageKind, env: str) -> int | None:
    """Posição (0 = código) da etapa ``kind`` do ambiente ``env``."""
    return next(
        (i for i, s in enumerate(path) if s.kind is kind and s.env and s.env.name == env), None
    )


def step_label(path: Sequence[Stage], kind: StageKind, env: str) -> str:
    """``etapa 3/5`` (vazio se a etapa não está no caminho)."""
    index = stage_of(path, kind, env)
    return "" if index is None else f"etapa {index + 1}/{len(path)}"


def path_line(path: Sequence[Stage], states: Sequence[StageState], note: str = "") -> str:
    """``código ✅ → dev ✅ → homolog ⏳ #212 → candidata ○ → prod ○``."""
    parts = []
    for stage, state in zip(path, states, strict=True):
        extra = f" {note}" if state is StageState.WAITING and note else ""
        parts.append(f"{stage.label} {state.value}{extra}")
    return " → ".join(parts)


def waiting_text(stage: Stage, number: int | None) -> str:
    """O que a etapa espera, e de quem, em uma frase."""
    env = stage.env
    if env is None:
        return "merge do PR de código"
    if number is None:
        kind = "candidata" if stage.kind is StageKind.CANDIDATE else "promoção"
        return f"a {kind} para {env.name} abre quando a etapa anterior recebe a mudança"
    pr = f"PR #{number}"
    if stage.kind is StageKind.CANDIDATE:
        return f"aceite (UAT) no {pr}: {mentions(env.acceptance_approvers)}"
    if env.production:
        return f"aprovação de produção no {pr}: {mentions(env.approvers)}"
    if env.automatic:
        return f"o {pr} entra sozinho quando o `Hermes CI` passar"
    return f"merge manual do {pr} (qualquer pessoa com acesso de escrita)"


def blocked_text(stage: Stage, following: Stage | None, failed: bool) -> str:
    """O próximo passo quando a implantação de ``stage`` não foi confirmada (DPL001)."""
    env = stage.env.name if stage.env is not None else stage.label
    why = "o CD informou falha" if failed else "o CD não confirmou no prazo"
    nxt = ""
    if following is not None and following.env is not None:
        kind = "candidata" if following.kind is StageKind.CANDIDATE else "promoção"
        nxt = f"; a {kind} para {following.env.name} não abre"
    return (
        f"bloqueado em {env}: a implantação não foi confirmada (DPL001: {why}){nxt}. Até a "
        "correção, nada segue: corrija com um PR `fix: ...` ou reverta o PR que causou a falha "
        "(botão *Revert* do GitHub)"
    )


def code_pr_number(subject: str) -> int | None:
    """Número do PR de código no assunto do squash (``feat: x (#12)``); PR do Hermes = ``None``."""
    if subject.startswith("hermes:"):
        return None
    match = _PR_SUFFIX.search(subject)
    return int(match[1]) if match else None
