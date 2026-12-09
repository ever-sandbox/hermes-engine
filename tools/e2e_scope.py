"""Decide se o E2E roda neste evento (job ``escopo`` do ``e2e.yml``).

O E2E é o portão da tag, não do PR (ADR 0036): agendado e disparo manual na ``main`` (antes da
tag) rodam sempre. Num PR, só com a etiqueta ``e2e`` ou quando ele muda um workflow reutilizável
que os callers chamam ou uma imagem de ``images/``; mudança só em ``src/`` não dispara (o
``Hermes CI`` cobre e o E2E roda antes da tag). O resultado vai para o ``GITHUB_OUTPUT``
(``rodar=true|false``).
"""

import json
import os
import re
import subprocess  # noqa: TID251 - ferramenta do CI, fora do engine
import sys
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

__all__ = ["main", "should_run"]

LABEL = "e2e"
# Workflows reutilizáveis que os callers dos times chamam, e as imagens que a entrega usa.
_CRITICAL = re.compile(r"^(\.github/workflows/(ci|promote|rollback|quebra-vidro)\.yml$|images/)")


def should_run(event: str, payload: Mapping[str, Any], changed: Iterable[str]) -> bool:
    """O evento pede o E2E?"""
    if event != "pull_request":
        return True
    if payload.get("action") == "labeled":
        return (payload.get("label") or {}).get("name") == LABEL
    labels = {found.get("name") for found in payload["pull_request"].get("labels") or []}
    return LABEL in labels or any(_CRITICAL.match(path) for path in changed)


def _changed(payload: Mapping[str, Any]) -> list[str]:
    pr = payload["pull_request"]
    spec = f"{pr['base']['sha']}...{pr['head']['sha']}"
    command = ["git", "diff", "--name-only", "-z", "--no-renames", spec]
    done = subprocess.run(command, capture_output=True, text=True, check=True)  # noqa: S603
    return [name for name in done.stdout.split("\0") if name]


def main() -> int:
    """Escreve ``rodar`` na saída do job."""
    event = os.environ["GITHUB_EVENT_NAME"]
    payload = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text(encoding="utf-8"))
    changed = _changed(payload) if event == "pull_request" else []
    answer = f"rodar={str(should_run(event, payload, changed)).lower()}\n"
    with Path(os.environ["GITHUB_OUTPUT"]).open("a", encoding="utf-8") as output:
        output.write(answer)
    sys.stdout.write(answer)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
