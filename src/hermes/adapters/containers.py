"""Execução em contêiner via Dagger. Único módulo que conhece o SDK do Dagger.

O código-fonte entra montado em ``/src`` (sem ``.git`` e sem diretórios de build). Cada
receita roda isolada; caches de pacote são volumes nomeados do Dagger.
"""

import asyncio
import base64
import json
import os
import posixpath
import re
import sys
import time
from collections.abc import AsyncIterator, MutableMapping, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass, replace
from pathlib import Path

import dagger
from dagger import dag

from hermes.domain.config_check import KUBECONFORM_IMAGE, KUSTOMIZE_IMAGE
from hermes.domain.database import MigrationBuild
from hermes.domain.recipes import SOURCE_MOUNT, Recipe
from hermes.domain.registry import is_registry_failure
from hermes.domain.release import CRANE_IMAGE
from hermes.domain.signature import COSIGN_IMAGE
from hermes.domain.source_scope import EXCLUDED

__all__ = [
    "OPA_IMAGE",
    "ContainerInfraError",
    "ContainerRunner",
    "CosignAccess",
    "RunResult",
    "ToolError",
    "session",
]


class ToolError(Exception):
    """Ferramenta em contêiner falhou (a mensagem traz o fim do log)."""


class ContainerInfraError(Exception):
    """Dagger ou registry indisponível: nada foi avaliado (código de saída 4)."""


@dataclass(frozen=True)
class CosignAccess:
    """Credenciais do cosign: (usuário, token) do registry e (URL, token) do OIDC do Actions."""

    auth: tuple[str, str] | None = None
    oidc: tuple[str, str] | None = None


_LOG_TAIL = 20000
CURL_IMAGE = "curlimages/curl:8.11.1"
# openpolicyagent/opa:1.23.0-static
OPA_IMAGE = (
    "openpolicyagent/opa@sha256:5eda3af02ff7b2c5f12bbf893a5bdebfde3adb8d6338e7fcf1f37d90b819e88d"
)
SMOKE_SECONDS = 180
"""Limite de uma tentativa do smoke, depois de as imagens serem baixadas."""
_CURL = (
    *("curl", "-fsS", "--retry", "15", "--retry-connrefused", "--retry-delay", "2"),
    *("--retry-max-time", "150", "--max-time", "10"),
)
_CURL_NO_DNS = (5, 6)
"""Saídas do curl em que o endereço nem foi resolvido."""
_NONROOT_HOME = "/home/nonroot"  # usuário 65532 das imagens distroless do cosign e do crane


@dataclass(frozen=True)
class RunResult:
    """Resultado de uma receita: passou?, código de saída, fim do log e duração."""

    ok: bool
    exit_code: int
    log: str
    seconds: float
    infra: bool = False
    """Falha de infraestrutura (registry, engine), não do código ou do app."""
    report: str | None = None
    """Relatório JSON do scanner, inteiro."""


def _tail(text: str) -> str:
    return text[-_LOG_TAIL:]


def _escape(path: str) -> str:
    """Caminho como padrão literal do filtro do Dagger."""
    return re.sub(r"([\\*?\[\]{}!])", r"\\\1", path)


def _failed(exc: dagger.DaggerError, started: float) -> RunResult:
    """Comando que saiu com erro é do código; qualquer outra falha do Dagger é infraestrutura."""
    seconds = time.monotonic() - started
    if isinstance(exc, dagger.ExecError):
        return RunResult(False, exc.exit_code, _tail(f"{exc.stdout}\n{exc.stderr}"), seconds)
    return RunResult(False, -1, _tail(str(exc)), seconds, infra=True)


def _build_failed(exc: dagger.DaggerError, started: float) -> RunResult:
    """No build, erro de consulta também pode ser do Dockerfile (``COPY`` de arquivo que não
    existe, imagem base inexistente); só rede e registry são infraestrutura."""
    result = _failed(exc, started)
    if isinstance(exc, dagger.QueryError) and not is_registry_failure(result.log):
        return replace(result, infra=False)
    return result


def _smoke_failed(exc: dagger.DaggerError, started: float, remote: bool) -> RunResult:
    """Falha do health depois de as imagens serem baixadas: é do app, a menos que o Dagger ou o DNS
    do runner tenha falhado."""
    result = _failed(exc, started)
    if isinstance(exc, dagger.ExecError):  # do curl ou do próprio serviço
        no_dns = remote and result.exit_code in _CURL_NO_DNS
        return replace(result, infra=no_dns, log=result.log.strip() or _tail(str(exc)))
    if isinstance(exc, dagger.QueryError) and not is_registry_failure(result.log):
        return replace(result, infra=False)  # ex.: imagem sem comando para rodar
    return result


def _app(image_ref: str, auth: tuple[str, str] | None) -> dagger.Container:
    app = dag.container()
    if auth is not None:
        secret = dag.set_secret("hermes-registry-token", auth[1])
        app = app.with_registry_auth(image_ref.split("/", 1)[0], auth[0], secret)
    return app.from_(image_ref)


@dataclass(frozen=True)
class ContainerRunner:
    """Executa receitas sobre um diretório do host. Use dentro de ``dagger.connection()``."""

    root: Path
    versioned: tuple[str, ...] = ()
    """Pastas de build versionadas (``versioned_outputs``): só o scan de segredos as vê."""

    def _source(self) -> dagger.Directory:
        return dag.host().directory(str(self.root), exclude=list(EXCLUDED))

    def _scanned(self, recipe: Recipe) -> dagger.Directory:
        source = self._source()
        if not (recipe.versioned and self.versioned):
            return source
        escaped = [_escape(p) for p in self.versioned]
        include = [*escaped, *(f"{p}/**" for p in escaped)]
        extra = dag.host().directory(str(self.root), include=include, exclude=[".git"])
        return source.with_directory("/", extra)

    def _container(self, recipe: Recipe) -> dagger.Container:
        ctr = dag.container().from_(recipe.image)
        ctr = ctr.with_mounted_directory(recipe.mount, self._scanned(recipe))
        ctr = ctr.with_workdir(recipe.workdir)
        for path, content in recipe.files:
            ctr = ctr.with_new_file(path, content)
        output = recipe.report or (recipe.export[0] if recipe.export else None)
        if output is not None:
            ctr = ctr.with_directory(posixpath.dirname(output), dag.directory())
        if recipe.cache_path and recipe.cache_key:
            ctr = ctr.with_mounted_cache(recipe.cache_path, dag.cache_volume(recipe.cache_key))
        for command in recipe.commands:
            ctr = ctr.with_exec(list(command))
        return ctr

    async def run(self, recipe: Recipe) -> RunResult:
        """Roda a receita; falha vira ``ok=False`` com o log (``infra`` se não é do comando)."""
        started = time.monotonic()
        ctr = self._container(recipe)
        report: str | None = None
        try:
            out = await ctr.stdout()
            if recipe.report is not None:
                report = await ctr.file(recipe.report).contents()
            if recipe.export is not None:
                inside, host = recipe.export
                await ctr.file(inside).export(str(self.root / host))
        except dagger.DaggerError as exc:
            result = _failed(exc, started)
            return replace(result, infra=result.infra or recipe.report is not None)
        return RunResult(True, 0, _tail(out), time.monotonic() - started, report=report)

    async def smoke(
        self, image_ref: str, port: int, path: str, url: str | None, auth: tuple[str, str] | None
    ) -> RunResult:
        """Health HTTP: na URL do ambiente, ou na imagem (por digest) subida como serviço.

        Imagem que não pôde ser baixada é infraestrutura; depois de baixada, o serviço que morre,
        não abre a porta ou não responde é falha do app."""
        started = time.monotonic()
        curl = dag.container().from_(CURL_IMAGE)
        # Sem isto, um engine persistente devolveria o health de uma execução anterior.
        curl = curl.with_env_variable("HERMES_NONCE", str(time.time_ns()))
        app = _app(image_ref, auth).with_exposed_port(port) if url is None else None
        try:
            for image in (curl, app):
                if image is not None:
                    await image.sync()
        except dagger.DaggerError as exc:
            return replace(_failed(exc, started), infra=True)
        target = url or f"http://app:{port}"
        if app is not None:
            curl = curl.with_service_binding("app", app.as_service())
        try:
            # O Dagger espera a porta abrir sem limite próprio.
            async with asyncio.timeout(SMOKE_SECONDS):
                out = await curl.with_exec([*_CURL, target.rstrip("/") + path]).stdout()
        except TimeoutError:
            log = f"sem resposta em {SMOKE_SECONDS}s (a porta {port} abriu?)"
            return RunResult(False, -1, log, time.monotonic() - started)
        except dagger.DaggerError as exc:
            return _smoke_failed(exc, started, url is not None)
        return RunResult(True, 0, _tail(out), time.monotonic() - started)

    async def cosign(self, args: Sequence[str], ref: str, access: CosignAccess) -> RunResult:
        """Roda o cosign (assinar/verificar) com credencial do registry e, se houver, OIDC."""
        ctr = _nonroot_tool(COSIGN_IMAGE, ref, access.auth)
        if access.oidc is not None:
            url, token = access.oidc
            ctr = ctr.with_env_variable("ACTIONS_ID_TOKEN_REQUEST_URL", url)
            ctr = ctr.with_secret_variable(
                "ACTIONS_ID_TOKEN_REQUEST_TOKEN", dag.set_secret("hermes-oidc-token", token)
            )
            ctr = ctr.with_env_variable("HERMES_NONCE", str(time.time_ns()))  # assinar não é cache
        return await _exec_tool(ctr, args)

    async def crane(self, args: Sequence[str], ref: str, auth: tuple[str, str] | None) -> RunResult:
        """Roda o crane (etiquetas no registry) com credencial do registry, sem cache."""
        ctr = _nonroot_tool(CRANE_IMAGE, ref, auth)
        return await _exec_tool(ctr.with_env_variable("HERMES_NONCE", str(time.time_ns())), args)

    async def opa_eval(
        self, regras: Path, data_file: Path, input_file: Path, args: list[str]
    ) -> str:
        """``opa`` com regras em ``/politicas``, catálogo e estado montados; saída inteira."""
        ctr = (
            dag.container()
            .from_(OPA_IMAGE)
            .with_mounted_directory("/politicas", dag.host().directory(str(regras)))
            .with_mounted_file("/catalogo.yml", dag.host().file(str(data_file)))
            .with_mounted_file("/estado.json", dag.host().file(str(input_file)))
        )
        try:
            return await ctr.with_exec(args, use_entrypoint=True).stdout()
        except dagger.ExecError as exc:
            raise ToolError(_tail(f"{exc.stdout}\n{exc.stderr}")) from exc
        except dagger.DaggerError as exc:
            raise ToolError(_tail(str(exc))) from exc

    async def render_overlay(self, directory: str) -> RunResult:
        """``kustomize build`` de um overlay sob ``root``, sem rede; a saída inteira em ``report``.

        Sem rede por dentro (proxy inexistente e git só local): referência remota que escape da
        conferência estática falha em vez de ser baixada."""
        started = time.monotonic()
        try:
            ctr = (
                dag.container()
                .from_(KUSTOMIZE_IMAGE)
                .with_mounted_directory(SOURCE_MOUNT, dag.host().directory(str(self.root)))
                .with_workdir(SOURCE_MOUNT)
            )
            for name in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy"):
                ctr = ctr.with_env_variable(name, "http://127.0.0.1:9")
            ctr = ctr.with_env_variable("NO_PROXY", "").with_env_variable(
                "GIT_ALLOW_PROTOCOL", "none"
            )
            out = await ctr.with_exec(["build", directory], use_entrypoint=True).stdout()
        except dagger.DaggerError as exc:
            return _failed(exc, started)
        return RunResult(True, 0, "", time.monotonic() - started, report=out)

    async def validate_overlay(self, directory: str) -> RunResult:
        """``kustomize build`` do overlay e ``kubeconform -strict`` do resultado."""
        started = time.monotonic()
        try:
            yaml_text = await (
                dag.container()
                .from_(KUSTOMIZE_IMAGE)
                .with_mounted_directory(SOURCE_MOUNT, self._source())
                .with_workdir(SOURCE_MOUNT)
                .with_exec(["build", directory], use_entrypoint=True)
                .stdout()
            )
            rendered = dag.directory().with_new_file("rendered.yaml", yaml_text)
            out = await (
                dag.container()
                .from_(KUBECONFORM_IMAGE)
                .with_mounted_directory("/in", rendered)
                .with_exec(
                    ["-strict", "-summary", "-ignore-missing-schemas", "/in/rendered.yaml"],
                    use_entrypoint=True,
                )
                .stdout()
            )
        except dagger.DaggerError as exc:
            return _failed(exc, started)
        return RunResult(True, 0, _tail(out), time.monotonic() - started)

    def _image(self, dockerfile: str) -> dagger.Container:
        """Build da imagem do Dockerfile, com contexto = raiz do repo. Único ponto de build."""
        return self._source().docker_build(dockerfile=dockerfile)

    async def build_image(self, dockerfile: str) -> RunResult:
        """Build sem publicar (dry run): sem login, sem push, sem tag."""
        started = time.monotonic()
        try:
            await self._image(dockerfile).sync()
        except dagger.DaggerError as exc:
            return _build_failed(exc, started)
        return RunResult(True, 0, "", time.monotonic() - started)

    async def publish_image(
        self, dockerfile: str, address: str, username: str, token: str
    ) -> RunResult:
        """Build da imagem (o mesmo do dry run) e push; o log é a referência com digest."""
        built = await self.build_image(dockerfile)
        if not built.ok:
            return built
        started = time.monotonic()
        secret = dag.set_secret("hermes-registry-token", token)
        registry = address.split("/", 1)[0]
        image = self._image(dockerfile)
        try:
            ref = await image.with_registry_auth(registry, username, secret).publish(address)
        except dagger.DaggerError as exc:
            return RunResult(False, -1, _tail(str(exc)), time.monotonic() - started, infra=True)
        return RunResult(True, 0, ref, time.monotonic() - started)

    def _migration(
        self, build: MigrationBuild, version: str, auth: tuple[str, str] | None
    ) -> dagger.Container:
        """Imagem de migração (ADR 0037): o equivalente a ``build.dockerfile(version)``, montado
        com a API do Dagger (credencial do registry para baixar a base, se for o da org). Só a
        pasta do target é enviada; o Dagger endereça por conteúdo, e a versão faz parte dele."""
        ctr = _app(build.base_image, auth)
        folder = dag.host().directory(str(self.root / build.folder), exclude=[".git"])
        ctr = ctr.with_directory(build.destination, folder)
        for name, value in build.env(version):
            ctr = ctr.with_env_variable(name, value)
        return ctr

    async def build_migration(
        self, build: MigrationBuild, version: str, auth: tuple[str, str] | None = None
    ) -> RunResult:
        """Build da imagem de migração sem publicar."""
        started = time.monotonic()
        try:
            await self._migration(build, version, auth).sync()
        except dagger.DaggerError as exc:
            return _build_failed(exc, started)
        return RunResult(True, 0, "", time.monotonic() - started)

    async def publish_migration(
        self, build: MigrationBuild, version: str, address: str, auth: tuple[str, str]
    ) -> RunResult:
        """Build e push da imagem de migração; o log é a referência com digest. ``auth`` é a
        credencial do registry de ``address`` (a da base só vai junto se for o mesmo)."""
        same = build.base_image.split("/", 1)[0] == address.split("/", 1)[0]
        built = await self.build_migration(build, version, auth if same else None)
        if not built.ok:
            return built
        started = time.monotonic()
        secret = dag.set_secret("hermes-registry-token", auth[1])
        image = self._migration(build, version, auth if same else None)
        registry = address.split("/", 1)[0]
        try:
            ref = await image.with_registry_auth(registry, auth[0], secret).publish(address)
        except dagger.DaggerError as exc:
            return RunResult(False, -1, _tail(str(exc)), time.monotonic() - started, infra=True)
        return RunResult(True, 0, ref, time.monotonic() - started)


def _nonroot_tool(image: str, ref: str, auth: tuple[str, str] | None) -> dagger.Container:
    """Ferramenta distroless (usuário 65532) com o docker config do registry de ``ref``."""
    ctr = dag.container().from_(image).with_env_variable("HOME", _NONROOT_HOME)
    if auth is None:
        return ctr
    basic = base64.b64encode(f"{auth[0]}:{auth[1]}".encode()).decode()
    config = json.dumps({"auths": {ref.split("/", 1)[0]: {"auth": basic}}})
    secret = dag.set_secret("hermes-docker-config", config)
    return ctr.with_mounted_secret(f"{_NONROOT_HOME}/.docker/config.json", secret, owner="65532")


async def _exec_tool(ctr: dagger.Container, args: Sequence[str]) -> RunResult:
    started = time.monotonic()
    try:
        out = await ctr.with_exec(list(args), use_entrypoint=True).stdout()
    except dagger.DaggerError as exc:
        return _failed(exc, started)
    return RunResult(True, 0, _tail(out), time.monotonic() - started)


DAGGER_HOST_ENV = "HERMES_DAGGER_HOST"
RUNNER_HOST_ENV = "_EXPERIMENTAL_DAGGER_RUNNER_HOST"


def use_external_engine(env: MutableMapping[str, str] = os.environ) -> None:
    """Engine do Dagger externo (ex.: compartilhado no cluster): ``HERMES_DAGGER_HOST`` vira o
    ``_EXPERIMENTAL_DAGGER_RUNNER_HOST`` do CLI. Um ``_EXPERIMENTAL_DAGGER_RUNNER_HOST`` já
    definido prevalece; vazio é apagado (o CLI trata variável vazia como definida e não sobe o
    engine local)."""
    if not env.get(RUNNER_HOST_ENV, "").strip():
        env.pop(RUNNER_HOST_ENV, None)
        if host := env.get(DAGGER_HOST_ENV, "").strip():
            env[RUNNER_HOST_ENV] = host


@asynccontextmanager
async def session(root: Path, versioned: Sequence[str] = ()) -> AsyncIterator[ContainerRunner]:
    """Abre a sessão do Dagger (provisiona o engine se preciso) e entrega o runner."""
    use_external_engine()
    try:
        async with dagger.connection(dagger.Config(log_output=sys.stderr)):
            yield ContainerRunner(root, tuple(versioned))
    except dagger.DaggerError as exc:
        msg = f"Dagger indisponível: {_tail(str(exc))}"
        raise ContainerInfraError(msg) from exc
