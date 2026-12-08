"""Onde um repositório fixa a versão do engine e como trocá-la sem mexer no resto do arquivo.

Dois lugares (ADR 0036): ``engine.ref`` no ``hermes.yml`` e, nos callers, o ``@hermes/vX.Y.Z``
de cada ``uses: <engine>/.github/workflows/...`` mais o ``engine-ref:`` que o acompanha. A troca
é textual: comentários, ordem e aspas ficam como estão.
"""

import re

from hermes.domain.engine_ref import ENGINE_REF_BODY

__all__ = ["caller_refs", "calls_engine", "config_ref_replaced", "retarget_caller"]

_INDENTED_LINES = r"(?:(?:[ \t]+[^\n]*)?\n)*?"
_CONFIG_BLOCK = re.compile(
    rf"^(?P<head>engine:[ \t]*(?:#[^\n]*)?\n{_INDENTED_LINES}[ \t]+ref:[ \t]*['\"]?)"
    rf"(?P<ref>{ENGINE_REF_BODY})",
    re.MULTILINE,
)
_CONFIG_INLINE = re.compile(
    rf"^(?P<head>engine:[ \t]*\{{[^}}\n]*\bref:[ \t]*['\"]?)(?P<ref>{ENGINE_REF_BODY})",
    re.MULTILINE,
)
_ENGINE_REF_INPUT = re.compile(
    rf"^(?P<head>[ \t]*engine-ref:[ \t]*['\"]?)(?P<ref>{ENGINE_REF_BODY})", re.MULTILINE
)


def _uses(engine_repo: str) -> re.Pattern[str]:
    return re.compile(
        rf"(?P<head>uses:[ \t]*['\"]?{re.escape(engine_repo)}/\.github/workflows/[^@\s'\"]+@)"
        rf"(?P<ref>{ENGINE_REF_BODY})",
        re.IGNORECASE,
    )


def calls_engine(text: str, engine_repo: str) -> bool:
    """O workflow chama um workflow reutilizável do engine por uma tag ``hermes/v``?"""
    return _uses(engine_repo).search(text) is not None


def caller_refs(text: str, engine_repo: str) -> list[str]:
    """Versões do engine citadas no caller (``uses`` e ``engine-ref``), na ordem."""
    if not calls_engine(text, engine_repo):
        return []
    found = [m["ref"] for m in _uses(engine_repo).finditer(text)]
    return found + [m["ref"] for m in _ENGINE_REF_INPUT.finditer(text)]


def retarget_caller(text: str, engine_repo: str, ref: str) -> str:
    """O caller com ``ref`` no ``uses`` do engine e no ``engine-ref`` (outros ``uses`` ficam)."""
    if not calls_engine(text, engine_repo):
        return text
    swapped = _uses(engine_repo).sub(lambda m: m["head"] + ref, text)
    return _ENGINE_REF_INPUT.sub(lambda m: m["head"] + ref, swapped)


def config_ref_replaced(text: str, ref: str) -> str | None:
    """O ``hermes.yml`` com ``engine.ref`` trocado; ``None`` se o campo não foi achado."""
    for pattern in (_CONFIG_BLOCK, _CONFIG_INLINE):
        if pattern.search(text):
            return pattern.sub(lambda m: m["head"] + ref, text, count=1)
    return None
