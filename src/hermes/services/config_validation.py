"""``config-validacao``: os overlays alterados renderizam, são válidos e usam só digest.

- CFG011 (puro, sempre): imagem de overlay sem digest ou com tag.
- CFG010 (com ``--execute``): ``kustomize build`` + ``kubeconform -strict`` falhou.
"""

import asyncio
import posixpath
from collections.abc import Sequence

from hermes.adapters.containers import ContainerRunner
from hermes.adapters.worktree import Worktree
from hermes.adapters.yaml_loader import load_yaml
from hermes.domain.config_check import image_findings
from hermes.domain.findings import Finding, FindingClass, Severity
from hermes.domain.logs import summarize_log
from hermes.services.infra import infra_finding

__all__ = ["overlay_image_findings", "validate_overlays"]


def overlay_image_findings(tree: Worktree, overlays: Sequence[str]) -> list[Finding]:
    """CFG011 de cada overlay a validar."""
    findings: list[Finding] = []
    for directory in overlays:
        path = posixpath.join(directory, "kustomization.yaml")
        findings += image_findings(path, load_yaml(tree.read(path) or "", path))
    return findings


async def validate_overlays(runner: ContainerRunner, overlays: Sequence[str]) -> list[Finding]:
    """CFG010 de cada overlay que não renderiza ou não passa no kubeconform."""
    results = await asyncio.gather(*(runner.validate_overlay(d) for d in overlays))
    infra = [
        infra_finding(f"validação do overlay {d}", r.log)
        for d, r in zip(overlays, results, strict=True)
        if r.infra
    ]
    return infra + [
        Finding(
            "CFG010",
            Severity.BLOCK,
            FindingClass.VALIDATION,
            f"{directory}: overlay inválido (`kustomize build` ou kubeconform recusou):\n"
            + summarize_log(result.log),
            f"Rode `kustomize build {directory}` localmente; o trecho do log diz o recurso "
            "inválido. Overlay gerado pelo Hermes? Não edite à mão: rode a promoção de novo.",
            directory,
            waivable=False,
        )
        for directory, result in zip(overlays, results, strict=True)
        if not result.ok and not result.infra
    ]
