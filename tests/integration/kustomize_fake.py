"""Kustomize mínimo para os testes: resources, images e patches de imagem, lendo só a pasta."""

import posixpath
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from hermes.adapters.containers import RunResult
from hermes.adapters.yaml_loader import dump_yaml, load_yaml


def _build(root: Path, directory: str) -> list[dict[str, Any]]:
    folder = root / directory
    names = [n for n in ("kustomization.yaml", "kustomization.yml") if (folder / n).is_file()]
    doc = load_yaml((folder / names[0]).read_text(), directory)
    docs: list[dict[str, Any]] = []
    for item in [*doc.get("resources", []), *doc.get("components", [])]:
        path = posixpath.normpath(posixpath.join(directory, item))
        if (root / path).is_dir():
            docs += _build(root, path)
        else:
            docs.append(load_yaml((root / path).read_text(), path))
    for patch in doc.get("patches", []):
        for found in docs:
            found.update(load_yaml((folder / patch["path"]).read_text(), "patch"))
    for image in doc.get("images", []):
        for found in docs:
            if found.get("image") == image["name"]:
                found["image"] = f"{image.get('newName', image['name'])}@{image['digest']}"
    return docs


class FakeKustomize:
    """Renderer que guarda o que foi pedido."""

    def __init__(self) -> None:
        self.asked: list[str] = []

    def __call__(self, root: Path, directories: Sequence[str]) -> dict[str, RunResult]:
        self.asked += directories
        return {d: self._one(root, d) for d in directories}

    def _one(self, root: Path, directory: str) -> RunResult:
        side, _, rest = directory.partition("/")
        try:
            docs = _build(root / side, rest)
        except Exception as exc:  # qualquer erro do build é falha do overlay
            return RunResult(False, 1, str(exc), 0)
        return RunResult(True, 0, "", 0, report="---\n".join(map(dump_yaml, docs)))
