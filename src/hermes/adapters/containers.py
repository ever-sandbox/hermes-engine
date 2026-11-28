"""Execução em contêiner via Dagger. Único módulo que conhece o SDK do Dagger.

O código-fonte entra montado em ``/src`` (sem ``.git`` e sem diretórios de build). Cada
receita roda isolada; caches de pacote são volumes nomeados do Dagger.
"""

import sys
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path

import dagger
from dagger import dag

from hermes.domain.recipes import SOURCE_MOUNT, Recipe

__all__ = ["ContainerRunner", "RunResult", "session"]

_EXCLUDE = [".git", "**/node_modules", "**/bin", "**/obj", "**/target", "**/dist", ".venv"]
_LOG_TAIL = 20000


@dataclass(frozen=True)
class RunResult:
    """Resultado de uma receita: passou?, código de saída, fim do log e duração."""

    ok: bool
    exit_code: int
    log: str
    seconds: float


def _tail(text: str) -> str:
    return text[-_LOG_TAIL:]


@dataclass(frozen=True)
class ContainerRunner:
    """Executa receitas sobre um diretório do host. Use dentro de ``dagger.connection()``."""

    root: Path

    def _source(self) -> dagger.Directory:
        return dag.host().directory(str(self.root), exclude=_EXCLUDE)

    def _container(self, recipe: Recipe) -> dagger.Container:
        ctr = dag.container().from_(recipe.image)
        ctr = ctr.with_mounted_directory(SOURCE_MOUNT, self._source()).with_workdir(SOURCE_MOUNT)
        if recipe.cache_path and recipe.cache_key:
            ctr = ctr.with_mounted_cache(recipe.cache_path, dag.cache_volume(recipe.cache_key))
        for command in recipe.commands:
            ctr = ctr.with_exec(list(command))
        return ctr

    async def run(self, recipe: Recipe) -> RunResult:
        """Roda a receita; falha de comando vira ``ok=False`` com o log, nunca exceção."""
        started = time.monotonic()
        try:
            out = await self._container(recipe).stdout()
        except dagger.ExecError as exc:
            log = _tail(f"{exc.stdout}\n{exc.stderr}")
            return RunResult(False, exc.exit_code, log, time.monotonic() - started)
        return RunResult(True, 0, _tail(out), time.monotonic() - started)

    async def publish_image(self, dockerfile: str, address: str, username: str, token: str) -> str:
        """Build da imagem (contexto = raiz do repo) e push; retorna a referência com digest."""
        secret = dag.set_secret("hermes-registry-token", token)
        registry = address.split("/", 1)[0]
        image = self._source().docker_build(dockerfile=dockerfile)
        return await image.with_registry_auth(registry, username, secret).publish(address)


@asynccontextmanager
async def session(root: Path) -> AsyncIterator[ContainerRunner]:
    """Abre a sessão do Dagger (provisiona o engine se preciso) e entrega o runner."""
    async with dagger.connection(dagger.Config(log_output=sys.stderr)):
        yield ContainerRunner(root)
