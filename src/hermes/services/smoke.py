"""Smoke depois da promoção: o target promovido responde no health?"""

import asyncio
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, replace
from functools import partial
from pathlib import Path

from hermes.adapters.containers import ContainerInfraError, RunResult, session
from hermes.contracts.repo_config import SmokeCheck
from hermes.domain.overlay_images import ImageRef

__all__ = ["ATTEMPTS", "SmokeRequest", "SmokeResult", "run_smoke"]

ATTEMPTS = 3
"""Tentativas antes de reprovar (ou de declarar a infraestrutura fora do ar)."""


@dataclass(frozen=True)
class SmokeResult:
    """Resultado do smoke de um target num ambiente."""

    target: str
    ok: bool
    detail: str
    infra: bool = False


@dataclass(frozen=True)
class SmokeRequest:
    """O que testar: targets (com imagem e digest) de um ambiente."""

    root: Path
    env: str
    digests: Mapping[str, ImageRef]
    checks: Mapping[str, SmokeCheck]
    auth: tuple[str, str] | None = None
    """(usuário, token) do registry, para imagens privadas."""
    wait: float = 10
    """Segundos entre as tentativas."""


def _judge(target: str, check: SmokeCheck, result: RunResult) -> SmokeResult:
    if result.infra:
        return SmokeResult(target, False, f"smoke indisponível: {result.log[:200]}", infra=True)
    if not result.ok:
        last = (result.log.strip().splitlines() or [""])[-1][:120]
        detail = f"health falhou (exit {result.exit_code}): {last}".rstrip(": ")
        return SmokeResult(target, False, detail)
    if check.contem and check.contem not in result.log:
        return SmokeResult(target, False, f"resposta sem '{check.contem}'")
    return SmokeResult(target, True, f"ok em {result.seconds:.0f}s")


async def _attempts(once: Callable[[], Awaitable[SmokeResult]], wait: float) -> SmokeResult:
    """Repete enquanto falhar: rollback e quarentena não saem de uma falha passageira."""
    result = await once()
    for _ in range(ATTEMPTS - 1):
        if result.ok:
            return result
        await asyncio.sleep(wait)
        result = await once()
    if result.ok:
        return result
    return replace(result, detail=f"{result.detail} em {ATTEMPTS} tentativas")


async def _run(ask: SmokeRequest) -> list[SmokeResult]:
    async with session(ask.root) as runner:

        async def once(target: str) -> SmokeResult:
            image, digest, _ = ask.digests[target]
            check = ask.checks[target]
            url = check.urls.get(ask.env)
            found = await runner.smoke(
                f"{image}@{digest}", check.porta, check.caminho, url, ask.auth
            )
            return _judge(target, check, found)

        selected = sorted(t for t in ask.digests if t in ask.checks)
        return list(
            await asyncio.gather(*(_attempts(partial(once, t), ask.wait) for t in selected))
        )


def run_smoke(ask: SmokeRequest) -> list[SmokeResult]:
    """Smoke dos targets pedidos que têm configuração de smoke (os demais são pulados)."""
    if not any(t in ask.checks for t in ask.digests):
        return []
    try:
        return asyncio.run(_run(ask))
    except ContainerInfraError as exc:
        detail = f"smoke indisponível: {str(exc)[:200]}"
        return [SmokeResult(t, False, detail, infra=True) for t in ask.digests if t in ask.checks]
