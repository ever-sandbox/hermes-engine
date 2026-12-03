"""Smoke depois da promoção: o target promovido responde no health?"""

import asyncio
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from hermes.adapters.containers import ContainerInfraError, RunResult, session
from hermes.contracts.repo_config import SmokeCheck

__all__ = ["SmokeResult", "run_smoke"]


@dataclass(frozen=True)
class SmokeResult:
    """Resultado do smoke de um target num ambiente."""

    target: str
    ok: bool
    detail: str
    infra: bool = False


def _judge(target: str, check: SmokeCheck, result: RunResult) -> SmokeResult:
    if result.infra:
        return SmokeResult(target, False, f"smoke indisponível: {result.log[:200]}", infra=True)
    if not result.ok:
        return SmokeResult(target, False, f"health falhou (exit {result.exit_code})")
    if check.contem and check.contem not in result.log:
        return SmokeResult(target, False, f"resposta sem '{check.contem}'")
    return SmokeResult(target, True, f"ok em {result.seconds:.0f}s")


async def _run(
    root: Path,
    env: str,
    digests: Mapping[str, tuple[str, str]],
    checks: Mapping[str, SmokeCheck],
    auth: tuple[str, str] | None,
) -> list[SmokeResult]:
    selected = sorted(t for t in digests if t in checks)
    async with session(root) as runner:
        results = await asyncio.gather(
            *(
                runner.smoke(
                    f"{digests[t][0]}@{digests[t][1]}",
                    checks[t].porta,
                    checks[t].caminho,
                    checks[t].urls.get(env),
                    auth,
                )
                for t in selected
            )
        )
    return [_judge(t, checks[t], r) for t, r in zip(selected, results, strict=True)]


def run_smoke(
    root: Path,
    env: str,
    digests: Mapping[str, tuple[str, str]],
    checks: Mapping[str, SmokeCheck],
    auth: tuple[str, str] | None = None,
) -> list[SmokeResult]:
    """Smoke dos targets promovidos que têm configuração de smoke (os demais são pulados).

    ``auth`` = (usuário, token) do registry, para imagens privadas.
    """
    if not any(t in checks for t in digests):
        return []
    try:
        return asyncio.run(_run(root, env, digests, checks, auth))
    except ContainerInfraError as exc:
        detail = f"smoke indisponível: {str(exc)[:200]}"
        return [SmokeResult(t, False, detail, infra=True) for t in digests if t in checks]
