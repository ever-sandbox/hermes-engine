"""Veredito do check agregado ``Hermes CI``.

Um job pulado conta como aprovado para um required check do GitHub. Por isso o agregador roda
sempre (``if: always()``) e falha a menos que TODOS os jobs exigidos tenham ``success``.

    NEEDS_JSON='${{ toJSON(needs) }}' python -m tools.verdict
"""

import json
import os
import sys
from collections.abc import Mapping
from typing import Any

__all__ = ["main", "verdict"]


def verdict(needs: Mapping[str, Any]) -> list[str]:
    """Lista os jobs que não terminaram com sucesso (vazio = aprovado)."""
    if not needs:
        return ["(nenhum job exigido: configuração inválida)"]
    return sorted(
        f"{name}: {job.get('result')}"
        for name, job in needs.items()
        if job.get("result") != "success"
    )


def main() -> int:
    """Lê ``NEEDS_JSON`` e devolve 0 só se todos os jobs passaram."""
    failures = verdict(json.loads(os.environ.get("NEEDS_JSON", "{}")))
    for failure in failures:
        sys.stdout.write(f"ERRO {failure}\n")
    sys.stdout.write("Hermes CI: " + ("reprovado\n" if failures else "aprovado\n"))
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
