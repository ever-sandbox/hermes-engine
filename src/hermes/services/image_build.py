"""Gate ``build``: constrói a imagem de cada alvo afetado sem publicar (dry run).

Roda em eventos não confiáveis (PR, fila de merge, dispatch): o mesmo Dockerfile e o mesmo
contexto (raiz do repo) do build que publica na main, mas sem login, sem push, sem tag e sem
assinatura. Assim, um Dockerfile quebrado aparece no PR, não depois do merge. Alvos sem
Dockerfile (bibliotecas) ficam de fora. Alvos de uma onda constroem em paralelo; a onda
seguinte começa quando a anterior termina.
"""

import asyncio
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

from hermes.adapters.containers import RunResult
from hermes.contracts.report import GateResult
from hermes.domain.database import MigrationBuild
from hermes.domain.findings import Finding, FindingClass
from hermes.domain.levels import Enforcement, Gate
from hermes.domain.logs import summarize_log
from hermes.domain.overlay_images import MIGRATION_SUFFIX
from hermes.domain.status import CheckStatus
from hermes.domain.targets import Target
from hermes.domain.waiving import GATE_RULE
from hermes.services.infra import infra_judged

__all__ = [
    "ImageBuilder",
    "MigrationJob",
    "build_waves",
    "judge_build",
    "judge_migration",
    "reproduce_command",
]

Judged = tuple[GateResult, Finding | None]


class ImageBuilder(Protocol):
    """O que o gate precisa do runner de contêiner: o build que o publish também usa."""

    async def build_image(self, dockerfile: str) -> RunResult: ...

    async def build_migration(
        self, build: MigrationBuild, version: str, auth: tuple[str, str] | None = None
    ) -> RunResult: ...


@dataclass(frozen=True)
class MigrationJob:
    """Imagens de migração do evento (ADR 0037): o que construir e com qual versão."""

    builds: Mapping[str, MigrationBuild] = field(default_factory=dict)
    versions: Mapping[str, str] = field(default_factory=dict)
    fallback: str = ""
    """Versão quando o target não tem uma calculada (``sha-<12>`` do commit)."""
    auth: tuple[str, str] | None = None
    registry: str | None = None
    """Credencial e registry da org: a credencial só vai para baixar uma base que está nele."""

    def auth_for(self, build: MigrationBuild) -> tuple[str, str] | None:
        """Credencial para baixar a base, se ela está no registry da org."""
        if self.registry is None or self.auth is None:
            return None
        same = build.base_image.split("/", 1)[0] == self.registry.split("/", 1)[0]
        return self.auth if same else None

    def version(self, target: str) -> str:
        """``HERMES_VERSAO`` da imagem: a versão do target (vira a tag do Liquibase)."""
        return self.versions.get(target) or self.fallback


def reproduce_command(target: Target) -> str:
    """Comando para reproduzir o build localmente (contexto = raiz do repositório)."""
    return f"docker build -f {target.dockerfile} ."


def judge_migration(target: str, enforcement: Enforcement, result: RunResult, how: str) -> Judged:
    """Gate ``build`` da imagem de migração do target: BLD001 se falhou, INF001 se foi
    infraestrutura. ``how`` é o Dockerfile equivalente, para reproduzir.

    O resultado do gate leva ``<target>-banco`` (o nome da imagem): o relatório mostra
    "Imagem de migração · <target>" numa linha própria, não uma segunda "Build da imagem". O
    achado continua no target (waivers e avisos por target)."""
    image = f"{target}{MIGRATION_SUFFIX}"
    if result.infra:
        what = f"o build da imagem de migração de `{target}`"
        judged, found = infra_judged(Gate.BUILD, enforcement, what, result.log, target)
        return judged.model_copy(update={"target": image}), found
    status = CheckStatus.PASSED if result.ok else CheckStatus.FAILED
    gate = GateResult(gate=Gate.BUILD, target=image, enforcement=enforcement, status=status)
    if result.ok:
        return gate, None
    message = (
        f"o build da imagem de migração do banco (`{image}`) falhou:\n{summarize_log(result.log)}"
    )
    fix = (
        "Confira banco.imagem_base (a imagem existe e o registry é alcançável) e a pasta do "
        "target. 403 ao baixar a base: o GITHUB_TOKEN deste repositório não lê o pacote; no "
        "GHCR, torne o pacote hermes-liquibase público ou dê leitura a este repositório em "
        "Manage Actions access. Para reproduzir na raiz do repositório, um Dockerfile "
        f"equivalente:\n{how}"
    )
    finding = Finding(
        GATE_RULE[Gate.BUILD][0],
        enforcement.severity,
        FindingClass.VALIDATION,
        message,
        fix,
        target,
        waivable=False,
    )
    return gate, finding


def judge_build(target: Target, enforcement: Enforcement, result: RunResult) -> Judged:
    """Gate ``build`` do alvo: BLD001 se o Dockerfile falhou, INF001 se foi infraestrutura."""
    if result.infra:
        what = f"o build da imagem de `{target.id}`"
        return infra_judged(Gate.BUILD, enforcement, what, result.log, target.id)
    status = CheckStatus.PASSED if result.ok else CheckStatus.FAILED
    gate = GateResult(gate=Gate.BUILD, target=target.id, enforcement=enforcement, status=status)
    if result.ok:
        return gate, None
    message = (
        f"o build da imagem (sem publicar) falhou em `{target.id}` "
        f"(`{target.dockerfile}`):\n{summarize_log(result.log)}"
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
    migrations: MigrationJob | None = None,
) -> list[Judged]:
    """Build sem publicar de cada alvo com Dockerfile, onda a onda, em paralelo na onda; e da
    imagem de migração dos que têm (ADR 0037)."""
    if enforcement is Enforcement.OFF:
        return []
    job = migrations or MigrationJob()
    judged: list[Judged] = []
    for wave in waves:
        images = [t for t in wave if (root / t.dockerfile).is_file()]
        results = await asyncio.gather(*(builder.build_image(t.dockerfile) for t in images))
        judged += [judge_build(t, enforcement, r) for t, r in zip(images, results, strict=True)]
        banco = [job.builds[t.id] for t in images if t.id in job.builds]
        found = await asyncio.gather(
            *(builder.build_migration(b, job.version(b.target), job.auth_for(b)) for b in banco)
        )
        judged += [
            judge_migration(b.target, enforcement, r, b.dockerfile(job.version(b.target)))
            for b, r in zip(banco, found, strict=True)
        ]
    return judged
