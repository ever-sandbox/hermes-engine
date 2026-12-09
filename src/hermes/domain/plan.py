"""Plano determinístico: ondas (waves) em ordem de dependência e hash canônico.

O mesmo conjunto de entradas gera sempre o mesmo plano e o mesmo hash, em qualquer máquina.
"""

import hashlib
import json
from collections.abc import Mapping, Set

__all__ = ["build_waves", "plan_hash"]


def build_waves(
    selected: Set[str], graph: Mapping[str, frozenset[str]]
) -> tuple[tuple[str, ...], ...]:
    """Kahn sobre o subgrafo selecionado. Ciclo de dependência é erro explícito."""
    pending = {t: set(graph.get(t, frozenset())) & selected for t in selected}
    waves: list[tuple[str, ...]] = []
    while pending:
        ready = tuple(sorted(t for t, deps in pending.items() if not deps))
        if not ready:
            msg = f"ciclo de dependência entre targets: {sorted(pending)}"
            raise ValueError(msg)
        waves.append(ready)
        for target in ready:
            del pending[target]
        for deps in pending.values():
            deps.difference_update(ready)
    return tuple(waves)


def plan_hash(payload: Mapping[str, object]) -> str:
    """SHA-256 do JSON canônico (chaves ordenadas, sem espaços)."""
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return "sha256:" + hashlib.sha256(canonical.encode()).hexdigest()
