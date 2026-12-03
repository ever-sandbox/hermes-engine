"""Versão do engine: padrão estrito do ``engine-ref`` e identidade do workflow que roda.

O código do engine que o job executa vem do commit do próprio workflow
(``job.workflow_repository`` e ``job.workflow_sha``), nunca do ``engine-ref`` do caller. O
``engine-ref`` só identifica a versão no relatório e tem de ser a tag do workflow chamado.
"""

import re

__all__ = ["ENGINE_REF_BODY", "ENGINE_REF_PATTERN", "identity_problem"]

ENGINE_REF_BODY = r"hermes/v[0-9]+\.[0-9]+\.[0-9]+(-rc\.[0-9]+)?"
ENGINE_REF_PATTERN = f"^{ENGINE_REF_BODY}$"


def identity_problem(engine_ref: str, workflow_ref: str) -> str | None:
    """Motivo de recusar a execução, ou ``None``.

    ``workflow_ref`` é ``job.workflow_ref``: ``<repo>/<arquivo>@refs/tags/hermes/vX.Y.Z``."""
    if re.fullmatch(ENGINE_REF_BODY, engine_ref) is None:
        return "engine-ref fora do padrão hermes/vX.Y.Z[-rc.N]"
    used = workflow_ref.rpartition("@")[2].removeprefix("refs/tags/")
    if used != engine_ref:
        return f"engine-ref {engine_ref} difere da versão do workflow chamado ({used or 'vazia'})"
    return None
