"""Gate ``build``: constrói a imagem de cada alvo afetado sem publicar (dry run).

Roda em eventos não confiáveis (PR, fila de merge, dispatch): o mesmo Dockerfile e o mesmo
contexto (raiz do repo) do build que publica na main, mas sem login, sem push, sem tag e sem
assinatura. Assim, um Dockerfile quebrado aparece no PR, não depois do merge. Alvos sem
Dockerfile (bibliotecas) ficam de fora. Alvos de uma onda constroem em paralelo; a onda
seguinte começa quando a anterior termina.
"""

import asyncio
from collections.abc import Sequence
from pathlib import Path
from typing import Protocol

from hermes.adapters.containers import RunResult
from hermes.contracts.report import GateResult
from hermes.domain.findings import Finding, FindingClass
from hermes.domain.levels import Enforcement, Gate
from hermes.domain.logs import summarize_log
from hermes.domain.status import CheckStatus
from hermes.domain.targets import Target
from hermes.domain.waiving import GATE_RULE
from hermes.services.infra import infra_judged

__all__ = ["ImageBuilder", "build_waves", "judge_build", "reproduce_command"]

Judged = tuple[GateResult, Finding | None]


class ImageBuilder(Protocol):
    """O que o gate precisa do runner de contêiner: o build que o publish também usa."""

    async def build_image(self, dockerfile: str) -> RunResult: ...


def reproduce_command(target: Target) -> str:
    """Comando para reproduzir o build localmente (contexto = raiz do repositório)."""
    return f"docker build -f {target.dockerfile} ."


def judge_build(target: Target, enforcement: Enforcement, result: RunResult) -> Judged:
    """Gate ``build`` do alvo: BLD001 se o Dockerfile falhou, INF001 se foi infraestrutura."""
    if result.infra:
        what = f"build da imagem de {target.id}"
        return infra_judged(Gate.BUILD, enforcement, what, result.log, target.id)
    status = CheckStatus.PASSED if result.ok else CheckStatus.FAILED
    gate = GateResult(gate=Gate.BUILD, target=target.id, enforcement=enforcement, status=status)
    if result.ok:
        return gate, None
    message = (
        f"build da imagem (sem publicar) falhou no alvo {target.id} "
        f"({target.dockerfile}):\n{summarize_log(result.log)}"
    )
    fix = (
        f"Reproduza na raiz do repositório com `{reproduce_command(target)}` e corrija o "
        "Dockerfile ou o que ele copia; a imagem quebrada não poderia ser publicada na main."
    )
    finding = Finding(
        GATE_RULE[Gate.BUILD][0],
        enforcement.severity,
        FindingClass.VALIDATION,
        message,
        fix,
        target.id,
        waivable=False,
    )
    return gate, finding


async def build_waves(
    builder: ImageBuilder,
    root: Path,
    waves: Sequence[Sequence[Target]],
    enforcement: Enforcement,
) -> list[Judged]:
    """Build sem publicar de cada alvo com Dockerfile, onda a onda, em paralelo na onda."""
    if enforcement is Enforcement.OFF:
        return []
    judged: list[Judged] = []
    for wave in waves:
        images = [t for t in wave if (root / t.dockerfile).is_file()]
        results = await asyncio.gather(*(builder.build_image(t.dockerfile) for t in images))
        judged += [judge_build(t, enforcement, r) for t, r in zip(images, results, strict=True)]
    return judged
