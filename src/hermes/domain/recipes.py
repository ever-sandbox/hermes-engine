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
    "SOURCE_MOUNT",
    "Recipe",
    "image_name",
    "recipe_for_target",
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


_TRIVY = "aquasec/trivy:0.58.1"
_TRIVY_CACHE_PATH, _TRIVY_CACHE_KEY = "/root/.cache/trivy", "hermes-trivy"
_TRIVY_FS = ("trivy", "fs", "--quiet", "--exit-code", "1", "--severity", "HIGH,CRITICAL")
SBOM_FILE = "hermes-sbom.cdx.json"

GATE_RECIPES: Mapping[Gate, Recipe] = MappingProxyType(
    {
        Gate.SECRETS: Recipe(
            image="zricethezav/gitleaks:v8.21.2",
            commands=(("gitleaks", "dir", SOURCE_MOUNT, "--redact", "--no-banner"),),
        ),
        Gate.SAST: Recipe(
            image="semgrep/semgrep:1.95.0",
            commands=(
                (
                    "semgrep",
                    "scan",
                    "--config",
                    "p/default",
                    "--error",
                    "--metrics=off",
                    "--quiet",
                    SOURCE_MOUNT,
                ),
            ),
        ),
        # Dependências com CVE HIGH/CRITICAL que já têm correção.
        Gate.VULNERABILITY: Recipe(
            image=_TRIVY,
            commands=((*_TRIVY_FS, "--scanners", "vuln", "--ignore-unfixed", SOURCE_MOUNT),),
            cache_path=_TRIVY_CACHE_PATH,
            cache_key=_TRIVY_CACHE_KEY,
        ),
        # Licenças proibidas (CRITICAL) ou restritas (HIGH) nas dependências.
        Gate.SCA: Recipe(
            image=_TRIVY,
            commands=((*_TRIVY_FS, "--scanners", "license", SOURCE_MOUNT),),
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


def image_name(registry: str, target: Target) -> str:
    """Endereço da imagem do alvo: ``<registry>/<alvo>``, o mesmo ID do padrão de monorepo
    (diretório, imagem, recursos K8s, catálogo). Até a v0.19 era ``<registry>/<produto>-<alvo>``."""
    return posixpath.join(registry, target.id)
