"""Impacto conservador: quais alvos um conjunto de mudanças afeta, e por quê.

Regras, nesta ordem, para cada arquivo alterado:

1. entrada global (``hermes.yml``, ``.github/``, ``global.json`` …) → todos os alvos;
2. dentro de um alvo → esse alvo (o mais profundo); migração em
   ``infra/database/liquibase/<alvo>/`` → esse alvo (ADR 0037: a imagem de migração é dele);
3. raiz de bounded context (pasta em ``apps/`` que agrupa targets) → todos os subtargets;
4. caminho inerte (``docs/``, ``*.md``, ``infra/``, ``observability/`` …) → nenhum alvo;
5. qualquer outro caminho (não mapeado) → todos os alvos. Na dúvida, roda mais.

Depois, os dependentes transitivos de cada alvo selecionado também entram. O grafo usado é a
união dos grafos base e head: remover uma aresta no PR ainda seleciona o consumidor antigo.
"""

import posixpath
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from fnmatch import fnmatch

from hermes.domain.database import folder_owner
from hermes.domain.targets import Target, owner_of

__all__ = [
    "ALWAYS_INERT",
    "BUILD_INPUTS",
    "DEFAULT_GLOBAL_INPUTS",
    "DEFAULT_INERT",
    "Selection",
    "context_group",
    "select_targets",
]

BUILD_INPUTS: tuple[str, ...] = (
    "global.json",
    "Directory.Build.props",
    "Directory.Build.targets",
    "Directory.Packages.props",
    "nuget.config",
    "package-lock.json",
)
"""Arquivos compartilhados que mudam o resultado do build: entram também no hash de conteúdo."""

DEFAULT_GLOBAL_INPUTS: tuple[str, ...] = ("hermes.yml", ".hermes/*", ".github/*", *BUILD_INPUTS)
# Nunca reconstroem target, nem um target na raiz do repo (que "possui" todos os arquivos):
# overlays de promoção em infra/ não podem disparar build, senão cada promoção gera outra.
ALWAYS_INERT: tuple[str, ...] = ("infra/*", "observability/*", "docs/*")

DEFAULT_INERT: tuple[str, ...] = (
    "docs/*",
    "*.md",
    "LICENSE",
    ".gitignore",
    ".editorconfig",
    "infra/*",  # overlays/manifests: validados à parte, não reconstroem alvos
    "observability/*",
)


@dataclass(frozen=True)
class Selection:
    """Alvos selecionados e os motivos de cada um (``--why``)."""

    reasons: Mapping[str, tuple[str, ...]] = field(default_factory=dict)

    @property
    def selected(self) -> frozenset[str]:
        """IDs dos alvos selecionados."""
        return frozenset(self.reasons)


def _matches(path: str, patterns: Sequence[str]) -> bool:
    return any(fnmatch(path, p) for p in patterns)


def context_group(path: str, targets: Sequence[Target]) -> tuple[str, list[str]] | None:
    """Bounded context mais profundo em ``apps/`` que contém o arquivo e agrupa targets."""
    directory = posixpath.dirname(path)
    while directory.count("/") >= 2 and directory.startswith("apps/"):
        group = [t.id for t in targets if t.path.startswith(directory + "/")]
        if group:
            return directory, group
        directory = posixpath.dirname(directory)
    return None


def _direct(
    changed: Iterable[str],
    targets: Sequence[Target],
    global_inputs: Sequence[str],
    inert: Sequence[str],
) -> dict[str, list[str]]:
    reasons: dict[str, list[str]] = {}
    everyone = [t.id for t in targets]
    ids = {t.id for t in targets}
    for path in sorted(changed):
        owner = owner_of(path, targets)
        migrated = folder_owner(path)
        if migrated in ids:
            reasons.setdefault(str(migrated), []).append(f"migração de banco alterada: {path}")
            continue
        if _matches(path, ALWAYS_INERT):
            continue
        if _matches(path, global_inputs):
            hits, why = everyone, f"mudou um arquivo comum a todos os targets: {path}"
        elif owner is not None:
            hits, why = [owner.id], f"arquivo alterado: {path}"
        elif (group := context_group(path, targets)) is not None:
            hits, why = group[1], f"mudou um arquivo comum ao contexto {group[0]}: {path}"
        elif _matches(path, inert):
            continue
        else:
            hits, why = (
                everyone,
                f"mudou um arquivo fora de qualquer target (por segurança, entram todos): {path}",
            )
        for target_id in hits:
            reasons.setdefault(target_id, []).append(why)
    return reasons


def _dependents(graph: Mapping[str, frozenset[str]]) -> dict[str, set[str]]:
    reverse: dict[str, set[str]] = {}
    for target_id, deps in graph.items():
        for dep in deps:
            reverse.setdefault(dep, set()).add(target_id)
    return reverse


def select_targets(
    changed: Iterable[str],
    targets: Sequence[Target],
    graph: Mapping[str, frozenset[str]],
    global_inputs: Sequence[str] = DEFAULT_GLOBAL_INPUTS,
    inert: Sequence[str] = DEFAULT_INERT,
) -> Selection:
    """Seleciona alvos afetados; ``graph`` mapeia alvo → dependências (união base + head)."""
    reasons = _direct(changed, targets, global_inputs, inert)
    reverse = _dependents(graph)
    queue = sorted(reasons)
    while queue:
        current = queue.pop(0)
        for consumer in sorted(reverse.get(current, ())):
            if consumer not in reasons:
                queue.append(consumer)
            reasons.setdefault(consumer, []).append(f"depende de {current}")
    return Selection({k: tuple(dict.fromkeys(v)) for k, v in sorted(reasons.items())})
