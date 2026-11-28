"""``config-validacao``: overlays de ambiente renderizam, são válidos e usam só digest.

Puro: decide quais overlays validar e confere as imagens. Quem roda o ``kustomize build`` e o
``kubeconform`` é o adapter de contêiner.
"""

import posixpath
import re
from collections.abc import Iterable, Mapping
from typing import Any

from hermes.domain.findings import Finding, FindingClass, Severity
from hermes.domain.promotion import OVERLAY_ROOT

__all__ = [
    "KUBECONFORM_IMAGE",
    "KUSTOMIZE_IMAGE",
    "base_file",
    "image_findings",
    "missing_base_finding",
    "overlays_to_validate",
    "targets_without_base",
]

KUSTOMIZE_IMAGE = "registry.k8s.io/kustomize/kustomize:v5.8.3"
KUBECONFORM_IMAGE = "ghcr.io/yannh/kubeconform:v0.7.0"
_DIGEST = re.compile(r"^sha256:[a-f0-9]{64}$")
_TARGET = re.compile(rf"^{re.escape(OVERLAY_ROOT)}/([^/]+)/")
_OVERLAY_DIR = re.compile(
    rf"^({re.escape(OVERLAY_ROOT)}/[^/]+/overlays/[^/]+)/kustomization\.yaml$"
)


def overlays_to_validate(changed: Iterable[str], files: Iterable[str]) -> tuple[str, ...]:
    """Diretórios de overlay a validar: todos os do target que teve algo alterado em ``infra``."""
    touched = {m.group(1) for m in map(_TARGET.match, changed) if m}
    dirs = {m.group(1) for m in map(_OVERLAY_DIR.match, files) if m}
    return tuple(sorted(d for d in dirs if d.split("/")[3] in touched))


def image_findings(path: str, doc: Mapping[str, Any] | None) -> list[Finding]:
    """CFG011: imagem de overlay sem digest válido ou com tag (ambiente só aceita digest)."""
    findings: list[Finding] = []
    for image in (doc or {}).get("images", []) or []:
        name = str(image.get("name", "?"))
        tagged = "newTag" in image or "tag" in image
        if tagged or not _DIGEST.match(str(image.get("digest", ""))):
            findings.append(
                Finding(
                    "CFG011",
                    Severity.BLOCK,
                    FindingClass.VALIDATION,
                    f"{posixpath.dirname(path)}: imagem {name} sem digest sha256 ou com tag.",
                    "Use só 'digest: sha256:...' (sem newTag); o Hermes grava isso na promoção.",
                    path,
                    waivable=False,
                )
            )
    return findings


def base_file(target_id: str) -> str:
    """Kustomization da base do target (os overlays apontam para ``../../base``)."""
    return posixpath.join(OVERLAY_ROOT, target_id, "base", "kustomization.yaml")


def targets_without_base(deployable: Iterable[str], files: Iterable[str]) -> list[str]:
    """Targets implantáveis (com Dockerfile) sem a base do Kustomize."""
    present = set(files)
    return sorted(t for t in deployable if base_file(t) not in present)


def missing_base_finding(target_id: str) -> Finding:
    """CFG012: target publica imagem mas não tem base; a promoção geraria overlay inválido."""
    return Finding(
        "CFG012",
        Severity.BLOCK,
        FindingClass.VALIDATION,
        f"{target_id}: publica imagem mas não tem {base_file(target_id)}; a promoção geraria "
        "um overlay que não renderiza.",
        "Rode `hermes init` (cria a base com Deployment) ou crie a base à mão.",
        base_file(target_id),
        waivable=False,
    )
