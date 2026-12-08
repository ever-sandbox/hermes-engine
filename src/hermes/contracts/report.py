"""Contrato ``hermes-report.json``: a evidência única de uma execução.

O mesmo arquivo alimenta o resumo do job, o comentário do PR, o portal e o CLI, para que
essas superfícies nunca divirjam.
"""

from datetime import datetime
from enum import StrEnum
from typing import Literal

from pydantic import ConfigDict, Field

from hermes.contracts.common import RepoSlug, StrictModel, TargetPath
from hermes.domain.findings import RULE_ID_PATTERN, ExitCode, FindingClass, Severity
from hermes.domain.levels import Enforcement, Gate, GateMode, SecurityLevel
from hermes.domain.status import CacheStatus, CheckStatus

__all__ = [
    "Artifact",
    "EngineInfo",
    "Event",
    "FindingModel",
    "GateResult",
    "HermesReport",
    "ImageKind",
    "Plan",
    "RunInfo",
    "SbomInfo",
    "SecurityInfo",
    "SmokeEntry",
    "TargetPlan",
]

DIGEST_PATTERN = r"^sha256:[a-f0-9]{64}$"


class Event(StrEnum):
    """Evento que originou a execução (vem do CI, nunca de flag ou config)."""

    PULL_REQUEST = "pull_request"
    MERGE_GROUP = "merge_group"
    PUSH = "push"
    SCHEDULE = "schedule"
    DISPATCH = "dispatch"
    LOCAL = "local"


class ImageKind(StrEnum):
    """Papel da imagem publicada: a aplicação do target ou as migrações de banco (ADR 0037)."""

    APP = "app"
    MIGRATION = "migration"


class EngineInfo(StrictModel):
    """Versão do engine que produziu o relatório."""

    version: str
    ref: str


class RunInfo(StrictModel):
    """Contexto da execução."""

    repo: RepoSlug
    sha: str = Field(pattern=r"^[a-f0-9]{40}$")
    base_sha: str | None = Field(default=None, pattern=r"^[a-f0-9]{40}$")
    event: Event
    url: str | None = None
    started_at: datetime
    finished_at: datetime


class TargetPlan(StrictModel):
    """Um alvo do plano e o motivo de ter entrado (ou não)."""

    id: str = Field(min_length=1)
    path: TargetPath
    stack: str = Field(min_length=1)
    selected: bool
    reasons: tuple[str, ...] = Field(description="Explicação legível de --why.")
    content_hash: str | None = None
    cache: CacheStatus = CacheStatus.UNKNOWN
    resumed: bool = Field(
        default=False,
        description="Não mudou neste commit: entrou porque ainda não chegou ao 1º ambiente.",
    )


class Plan(StrictModel):
    """Plano determinístico: alvos e ondas (waves) em ordem de dependência."""

    hash: str = Field(min_length=1)
    targets: tuple[TargetPlan, ...]
    waves: tuple[tuple[str, ...], ...]


class FindingModel(StrictModel):
    """Achado serializado."""

    rule_id: str = Field(pattern=RULE_ID_PATTERN)
    severity: Severity
    finding_class: FindingClass
    message: str
    fix: str
    location: str | None = None
    waivable: bool = True


class GateResult(StrictModel):
    """Resultado de um gate, opcionalmente por alvo."""

    gate: Gate
    target: str | None = None
    enforcement: Enforcement
    status: CheckStatus
    findings: tuple[FindingModel, ...] = ()
    """Achados deste gate (o relatório juntado preenche; ``findings`` da raiz traz todos)."""
    seconds: float | None = None
    """Duração do gate, em segundos (ADR 0032)."""


class Artifact(StrictModel):
    """Imagem publicada; referenciada sempre por digest."""

    target: str
    image: str
    digest: str = Field(pattern=DIGEST_PATTERN)
    tags: tuple[str, ...] = ()
    signed: bool = False
    """Assinada pelo workflow do engine (cosign keyless) nesta execução."""
    version: str | None = None
    """Versão SemVer do target neste build (ADR 0013)."""
    content_hash: str | None = None
    """Hash do conteúdo que a main construiu: vínculo do cache (ADR 0029). Linha não tem."""
    kind: ImageKind = ImageKind.APP
    """``migration``: a imagem ``<target>-banco`` com as migrações do target (ADR 0037)."""


class VersionInfo(StrictModel):
    """Versão SemVer calculada para um target do plano (no PR, é a versão prevista)."""

    target: str
    version: str
    previous: str | None = None
    """Última versão liberada (tag ``<alvo>/vX.Y.Z``); ``None`` se nunca houve."""
    level: Literal["", "patch", "minor", "major"] = ""


class SecurityInfo(StrictModel):
    """Nível e modo efetivos aplicados nesta execução (depois do piso da org)."""

    level: SecurityLevel
    mode: GateMode


class SbomInfo(StrictModel):
    """Onde o SBOM desta execução foi publicado (artefato do Actions)."""

    artifact: str
    path: str


class SmokeEntry(StrictModel):
    """Smoke de um target num ambiente, rodado depois de a promoção entrar."""

    target: str
    environment: str
    ok: bool
    detail: str


class HermesReport(StrictModel):
    """Raiz do ``hermes-report.json``."""

    model_config = ConfigDict(title="hermes-report v1", populate_by_name=True)

    schema_version: Literal["hermes-report/v1"] = Field(alias="schema")
    engine: EngineInfo
    run: RunInfo
    verdict: CheckStatus
    exit_code: ExitCode
    plan: Plan
    gates: tuple[GateResult, ...]
    findings: tuple[FindingModel, ...] = ()
    artifacts: tuple[Artifact, ...] = ()
    security: SecurityInfo | None = None
    sbom: SbomInfo | None = None
    smoke: tuple[SmokeEntry, ...] = ()
    """Preenchido pelo ``hermes promote`` no push que mergeou uma promoção."""
    delivery: tuple[str, ...] = ()
    """Ações do ``hermes promote`` neste commit (PRs, candidata, rollback)."""
    versions: tuple[VersionInfo, ...] = ()
    """SemVer dos targets do plano (ADR 0013)."""
