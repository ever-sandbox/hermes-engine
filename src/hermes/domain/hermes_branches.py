"""Família de branches do Hermes: ``<prefixo><sha7>`` (ou ``hermes/hotfix-<N>-<sha7>``).

Só o prefixo não basta: ``hermes/promover-dev-`` também é prefixo de
``hermes/promover-dev-eu-<sha7>``, que é de outro ambiente.
"""

import re

__all__ = ["in_family"]

_SHA7 = re.compile(r"^[0-9a-f]{7}$")
_HOTFIX = re.compile(r"^[1-9][0-9]*-[0-9a-f]{7}$")
_NUMBERED = "hermes/hotfix-"


def in_family(branch: str, prefix: str) -> bool:
    """A branch é exatamente ``prefix`` ou ``prefix`` seguido só do identificador do commit?"""
    if branch == prefix:
        return True
    if not branch.startswith(prefix):
        return False
    rest = branch.removeprefix(prefix)
    return bool((_HOTFIX if prefix == _NUMBERED else _SHA7).match(rest))
