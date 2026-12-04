"""O que um ``kustomization`` referencia, e o que a produção recusa (CFG015, ADR 0029).

Puro. O Kustomize só lê arquivos dentro da pasta do próprio ``kustomization`` (restrição padrão),
mas aceita **pastas** de qualquer lugar e endereços remotos. Conteúdo remoto muda sem PR: em
produção, toda referência precisa ser um caminho versionado deste repositório.
"""

import posixpath
import re
from collections.abc import Iterable, Iterator, Mapping
from typing import Any

from hermes.domain.findings import Finding, FindingClass, Severity
from hermes.domain.promotion import OVERLAY_ROOT

__all__ = [
    "KUSTOMIZATION_NAMES",
    "file_references",
    "is_remote",
    "kustomization_files",
    "load_references",
    "odd_fields",
    "overlay_names_findings",
    "structure_finding",
    "within_repo",
]

KUSTOMIZATION_NAMES = ("kustomization.yaml", "kustomization.yml", "Kustomization")
_LOADS = ("resources", "bases", "components", "generators", "transformers", "validators")
"""Listas que carregam pastas (outro ``kustomization``) ou arquivos."""
_PATH_LISTS = ("crds", "configurations", "patchesStrategicMerge")
_PATH_ITEMS = ("patches", "patchesJson6902", "replacements")
_GENERATORS = ("configMapGenerator", "secretGenerator")
_FIELDS = frozenset(
    {
        *("apiVersion", "kind", "metadata", "namespace", "namePrefix", "nameSuffix", "images"),
        *("commonLabels", "commonAnnotations", "labels", "replicas", "vars", "openapi"),
        *("generatorOptions", "sortOptions", "buildMetadata"),
        *_LOADS,
        *_PATH_LISTS,
        *_PATH_ITEMS,
        *_GENERATORS,
    }
)
"""Campos aceitos num ``kustomization`` de produção (sem Helm, que baixa charts)."""
_PATH_KEYS = frozenset({"path", "files", "envs", "env"})
_REMOTE = re.compile(
    r"://|::|\?|^[^/\s]+@|^[^/\s]+:|^github\.com(/|$)|\.git(/|$)|(^|/)_git/", re.IGNORECASE
)
_OVERLAY = re.compile(rf"^({re.escape(OVERLAY_ROOT)}/[^/]+/overlays/[^/]+)/([^/]+)$")


def _strings(value: Any) -> Iterator[str]:
    items = value if isinstance(value, list) else [value]
    yield from (i.strip() for i in items if isinstance(i, str) and "\n" not in i.strip())


def load_references(doc: Mapping[str, Any]) -> list[str]:
    """Entradas que o Kustomize carrega como pasta ou arquivo (as inline ficam de fora)."""
    return [s for key in _LOADS for s in _strings(doc.get(key)) if s]


def _items(doc: Mapping[str, Any], keys: Iterable[str]) -> Iterator[Mapping[str, Any]]:
    for key in keys:
        found = doc.get(key)
        items = found if isinstance(found, list) else [found]
        yield from (i for i in items if isinstance(i, Mapping))


def file_references(doc: Mapping[str, Any]) -> list[str]:
    """Caminhos de arquivo dos demais campos (patches, geradores, openapi...)."""
    found = [s for key in _PATH_LISTS for s in _strings(doc.get(key))]
    for item in _items(doc, _PATH_ITEMS):
        found += _strings(item.get("path"))
    for item in _items(doc, _GENERATORS):
        for key in ("files", "envs", "env"):
            found += [s.split("=", 1)[-1] for s in _strings(item.get(key))]
    for item in _items(doc, ("openapi",)):
        found += _strings(item.get("path"))
    return [s for s in found if s]


def odd_fields(doc: Mapping[str, Any]) -> list[str]:
    """Campos que o Kustomize pode ler e o Hermes não: fora da lista ou com outra caixa (o
    Kustomize não diferencia ``Resources`` de ``resources``)."""
    odd = [str(k) for k in doc if k not in _FIELDS]
    for item in _items(doc, (*_PATH_ITEMS, *_GENERATORS, "openapi")):
        odd += [str(k) for k in item if k not in _PATH_KEYS and str(k).lower() in _PATH_KEYS]
    return odd


def is_remote(reference: str) -> bool:
    """Endereço que o Kustomize baixaria (http, git, ssh, ``github.com/...``)."""
    return bool(_REMOTE.search(reference))


def within_repo(directory: str, reference: str) -> str | None:
    """Caminho da referência a partir da raiz do repositório; ``None`` se sai dele."""
    if reference.startswith("/"):
        return None
    path = posixpath.normpath(posixpath.join(directory, reference))
    return None if path == ".." or path.startswith("../") else path


def kustomization_files(directory: str, files: Iterable[str]) -> list[str]:
    """Arquivos ``kustomization`` (qualquer nome aceito) direto na pasta."""
    present = set(files)
    names = (posixpath.join(directory, n) for n in KUSTOMIZATION_NAMES)
    return [n for n in names if n in present]


def structure_finding(directory: str, problem: str) -> Finding:
    """CFG015: o overlay não pode ser conferido como está."""
    return Finding(
        "CFG015",
        Severity.BLOCK,
        FindingClass.VALIDATION,
        f"{directory}: {problem}.",
        "Use um só kustomization.yaml por pasta e só caminhos deste repositório (sem endereço "
        "remoto, link simbólico ou submódulo); copie para cá o que vem de fora.",
        directory,
        waivable=False,
    )


def overlay_names_findings(changed: Iterable[str], files: Iterable[str]) -> list[Finding]:
    """CFG015 dos overlays (de qualquer ambiente) que o PR altera e cujo ``kustomization`` não é
    um único ``kustomization.yaml``: é só ele que as outras regras leem."""
    present = tuple(files)
    touched = {m.group(1) for m in map(_OVERLAY.match, changed) if m}
    findings: list[Finding] = []
    for directory in sorted(touched):
        found = [posixpath.basename(f) for f in kustomization_files(directory, present)]
        if found and found != ["kustomization.yaml"]:
            names = ", ".join(found)
            findings.append(
                structure_finding(directory, f"o kustomization deve ser um só ({names})")
            )
    return findings
