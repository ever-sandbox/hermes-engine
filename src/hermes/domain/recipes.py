"""Receitas de execução: imagem, cache e comandos por stack e por gate.

Puro: só descreve o que rodar. Quem executa (em contêiner, via Dagger) é o adapter.
Mudar uma imagem ou comando é mudar este arquivo, em um só lugar.
"""

import posixpath
from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType

from hermes.domain.levels import Gate
from hermes.domain.targets import Stack, Target

__all__ = [
    "GATE_RECIPES",
    "SBOM_FILE",
    "SECRETS_MOUNT",
    "SOURCE_MOUNT",
    "Recipe",
    "image_name",
    "recipe_for_target",
    "repo_image_path",
]

SOURCE_MOUNT = "/src"


@dataclass(frozen=True)
class Recipe:
    """O que rodar: imagem, volume de cache e comandos em sequência (diretório /src)."""

    image: str
    commands: tuple[tuple[str, ...], ...]
    cache_path: str | None = None
    cache_key: str | None = None
    export: tuple[str, str] | None = None
    """(arquivo no contêiner, nome no host) exportado após sucesso, ex.: o SBOM."""
    report: str | None = None
    """Relatório JSON que decide o resultado (``domain/scan_reports``). Com ele, comando que sai
    com erro é falha da ferramenta, não achado."""
    mount: str = SOURCE_MOUNT
    """Onde o código é montado."""
    workdir: str = SOURCE_MOUNT
    files: tuple[tuple[str, str], ...] = ()
    """(caminho, conteúdo) que o engine põe no contêiner: a configuração fixa da ferramenta."""
    versioned: bool = False
    """Monta também as pastas de build que estiverem versionadas."""


def _dotnet(target: Target) -> Recipe:
    return Recipe(
        image="mcr.microsoft.com/dotnet/sdk:8.0",
        commands=(("dotnet", "test", target.marker, "-c", "Release", "--nologo"),),
        cache_path="/root/.nuget/packages",
        cache_key="hermes-nuget",
    )


def _java(target: Target) -> Recipe:
    if target.marker.endswith("pom.xml"):
        command: tuple[str, ...] = ("mvn", "-B", "-q", "-f", target.marker, "verify")
        return Recipe("maven:3.9-eclipse-temurin-21", (command,), "/root/.m2", "hermes-m2")
    project = target.path or "."
    command = ("gradle", "-p", project, "build", "--no-daemon")
    return Recipe("gradle:8-jdk21", (command,), "/home/gradle/.gradle", "hermes-gradle")


def _angular(target: Target) -> Recipe:
    prefix = target.path or "."
    return Recipe(
        image="node:22-bookworm-slim",
        commands=(
            ("npm", "ci", "--prefix", prefix, "--no-audit", "--no-fund"),
            ("npm", "run", "build", "--prefix", prefix),
        ),
        cache_path="/root/.npm",
        cache_key="hermes-npm",
    )


def recipe_for_target(target: Target) -> Recipe:
    """Build + testes de um alvo, conforme a stack."""
    builders = {Stack.DOTNET: _dotnet, Stack.JAVA: _java, Stack.ANGULAR: _angular}
    return builders[target.stack](target)


# Scanners: a configuração é do engine, nunca do repositório. Os arquivos que cada ferramenta
# procura sozinha no repo (.gitleaks.toml, .gitleaksignore, .trivyignore, trivy.yaml,
# .semgrepignore) e os comentários (gitleaks:allow, nosemgrep) não dispensam achado; exceção só
# por waiver. Trivy e Semgrep os leem do diretório atual: por isso rodam em "/".
_CFG, _OUT, _REPORT = "/hermes-cfg", "/hermes-out", "/hermes-out/report.json"
# O gitleaks sempre lê o .gitleaksignore da pasta escaneada: o repo fica um nível abaixo dela.
_SECRETS_ROOT = "/hermes-scan"
SECRETS_MOUNT = f"{_SECRETS_ROOT}/repo"
_GITLEAKS_CONFIG = "[extend]\nuseDefault = true\n"
_TRIVY = "aquasec/trivy:0.58.1"
_TRIVY_CACHE_PATH, _TRIVY_CACHE_KEY = "/root/.cache/trivy", "hermes-trivy"
_TRIVY_FIXED = ("--config", f"{_CFG}/trivy.yaml", "--ignorefile", f"{_CFG}/trivyignore")
_TRIVY_FILES = ((f"{_CFG}/trivy.yaml", ""), (f"{_CFG}/trivyignore", ""))
_TRIVY_FS = ("trivy", "fs", "--quiet", *_TRIVY_FIXED, "--severity", "HIGH,CRITICAL")
SBOM_FILE = "hermes-sbom.cdx.json"

GATE_RECIPES: Mapping[Gate, Recipe] = MappingProxyType(
    {
        Gate.SECRETS: Recipe(
            image="zricethezav/gitleaks:v8.21.2",
            commands=(
                (
                    "gitleaks",
                    "dir",
                    _SECRETS_ROOT,
                    "--redact",
                    "--no-banner",
                    "--ignore-gitleaks-allow",
                    "--config",
                    f"{_CFG}/gitleaks.toml",
                    "--gitleaks-ignore-path",
                    f"{_CFG}/nenhum",
                    "--exit-code",
                    "0",
                    "--report-format",
                    "json",
                    "--report-path",
                    _REPORT,
                ),
            ),
            report=_REPORT,
            mount=SECRETS_MOUNT,
            workdir="/",
            files=((f"{_CFG}/gitleaks.toml", _GITLEAKS_CONFIG),),
            versioned=True,
        ),
        Gate.SAST: Recipe(
            image="semgrep/semgrep:1.95.0",
            commands=(
                (
                    "semgrep",
                    "scan",
                    "--config",
                    "p/default",
                    "--metrics=off",
                    "--quiet",
                    "--disable-nosem",
                    "--json",
                    "--output",
                    _REPORT,
                    SOURCE_MOUNT,
                ),
            ),
            report=_REPORT,
            workdir="/",
        ),
        # Dependências com CVE HIGH/CRITICAL que já têm correção.
        Gate.VULNERABILITY: Recipe(
            image=_TRIVY,
            commands=(
                (
                    *_TRIVY_FS,
                    "--scanners",
                    "vuln",
                    "--ignore-unfixed",
                    "--format",
                    "json",
                    "--output",
                    _REPORT,
                    SOURCE_MOUNT,
                ),
            ),
            report=_REPORT,
            workdir="/",
            files=_TRIVY_FILES,
            cache_path=_TRIVY_CACHE_PATH,
            cache_key=_TRIVY_CACHE_KEY,
        ),
        # Licenças proibidas (CRITICAL) ou restritas (HIGH) nas dependências.
        Gate.SCA: Recipe(
            image=_TRIVY,
            commands=((*_TRIVY_FS, "--exit-code", "1", "--scanners", "license", SOURCE_MOUNT),),
            workdir="/",
            files=_TRIVY_FILES,
            cache_path=_TRIVY_CACHE_PATH,
            cache_key=_TRIVY_CACHE_KEY,
        ),
        # Inventário CycloneDX do repositório, publicado como artefato.
        Gate.SBOM: Recipe(
            image="anchore/syft:v1.18.1",
            commands=(
                (
                    "/syft",
                    "scan",
                    f"dir:{SOURCE_MOUNT}",
                    "-o",
                    "cyclonedx-json=/hermes-out/sbom.json",
                    "-q",
                ),
            ),
            export=("/hermes-out/sbom.json", SBOM_FILE),
        ),
    }
)
"""Gates executados pelo engine nesta versão; os demais ficam pendentes com motivo."""


def repo_image_path(repo: str) -> str:
    """Parte do repositório no nome da imagem: o nome (sem o dono), em minúsculas (o GHCR só
    aceita minúsculas). Aceita ``dono/nome`` ou só ``nome``."""
    name = repo.strip().rsplit("/", 1)[-1].lower()
    if not name:
        msg = "nome do repositório vazio: a imagem é <registry>/<repositório>/<target>"
        raise ValueError(msg)
    return name


def image_name(registry: str, repo: str, target: Target) -> str:
    """Endereço da imagem do alvo: ``<registry>/<repositório>/<alvo>`` (ADR 0039).

    O ID do target é o do padrão de monorepo (diretório, imagem, recursos K8s, catálogo) e só
    precisa ser único no repositório: dois repositórios com o mesmo ID não disputam a imagem.
    Até a v0.43 era ``<registry>/<alvo>``; até a v0.19, ``<registry>/<produto>-<alvo>``."""
    return posixpath.join(registry, repo_image_path(repo), target.id)
