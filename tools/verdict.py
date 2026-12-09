"""Veredito do check agregado ``Hermes CI``.

Um job pulado conta como aprovado para um required check do GitHub. Por isso o agregador roda
sempre (``if: always()``) e falha a menos que TODOS os jobs exigidos tenham ``success``.

    NEEDS_JSON='${{ toJSON(needs) }}' python -m tools.verdict

No PR, o veredito verde também vira o commit status ``Hermes CI`` no head do PR
(``HERMES_CI_STATUS_SHA``). É o que a auditoria do quebra-vidro (ADR 0036) lê nos repositórios
de produto; sem ele, todo merge do engine pareceria ter entrado sem o Hermes CI.
"""

import json
import os
import sys
import urllib.request
from collections.abc import Mapping
from typing import Any

__all__ = ["main", "status_request", "verdict"]

CONTEXT = "Hermes CI"


def verdict(needs: Mapping[str, Any]) -> list[str]:
    """Lista os jobs que não terminaram com sucesso (vazio = aprovado)."""
    if not needs:
        return ["(nenhum job exigido: configuração inválida)"]
    return sorted(
        f"{name}: {job.get('result')}"
        for name, job in needs.items()
        if job.get("result") != "success"
    )


def status_request(env: Mapping[str, str]) -> urllib.request.Request | None:
    """Pedido do commit status ``Hermes CI`` verde no head do PR; ``None`` fora de PR."""
    sha, repo, token = (
        env.get(k, "") for k in ("HERMES_CI_STATUS_SHA", "GITHUB_REPOSITORY", "GITHUB_TOKEN")
    )
    if not (sha and repo and token):
        return None
    api = env.get("GITHUB_API_URL", "https://api.github.com")
    if not api.startswith("https://"):
        return None
    body = {"state": "success", "context": CONTEXT, "description": "todos os jobs passaram"}
    return urllib.request.Request(  # noqa: S310 (só https, conferido acima)
        f"{api}/repos/{repo}/statuses/{sha}",
        data=json.dumps(body).encode(),
        method="POST",
        headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"},
    )


def _publish(env: Mapping[str, str]) -> None:
    request = status_request(env)
    if request is None:
        return
    try:
        with urllib.request.urlopen(request, timeout=30):  # noqa: S310 (pedido só https)
            pass
    except OSError as error:  # aviso: o check run Hermes CI continua valendo para o ruleset
        sys.stdout.write(f"::warning::commit status Hermes CI não publicado: {error}\n")


def main() -> int:
    """Lê ``NEEDS_JSON`` e devolve 0 só se todos os jobs passaram."""
    failures = verdict(json.loads(os.environ.get("NEEDS_JSON", "{}")))
    for failure in failures:
        sys.stdout.write(f"ERRO {failure}\n")
    sys.stdout.write("Hermes CI: " + ("reprovado\n" if failures else "aprovado\n"))
    if failures:
        return 1
    _publish(os.environ)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
