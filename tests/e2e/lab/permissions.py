"""Permissão que cada chamada exige do token, como na documentação do GitHub.

O token do job só tem o que o workflow declara: chamada que o Hermes faz sem o ``permissions:``
correspondente responde 403, como num repositório privado de verdade.
"""

import re
from dataclasses import dataclass

from tests.e2e.lab.hub import REPO, RefusedError

_R, _W = "read", "write"
_RANK = {"none": 0, _R: 1, _W: 2}
_PULLS, _CONTENTS, _STATUSES, _ISSUES = "pull-requests", "contents", "statuses", "issues"
_DEPLOYMENTS = "deployments"

# (método, rota, permissões que servem, nível). Vale a primeira que casar.
_RULES: tuple[tuple[str, str, tuple[str, ...], str], ...] = (
    ("GET", r"/rules/branches/.+", ("metadata",), _R),
    ("GET", r"/pulls/\d+", (_PULLS, _CONTENTS), _R),
    ("GET", r"/pulls.*", (_PULLS,), _R),
    ("GET", r"/commits/[^/]+/pulls", (_PULLS,), _R),
    ("GET", r"/commits/[^/]+/status(es)?", (_STATUSES,), _R),
    ("GET", r"/issues/.*", (_ISSUES, _PULLS), _R),
    ("GET", r"/(contents|git|compare|activity|releases).*", (_CONTENTS,), _R),
    ("GET", r"/deployments(/\d+/statuses)?", (_DEPLOYMENTS,), _R),
    ("POST", r"/deployments(/\d+/statuses)?", (_DEPLOYMENTS,), _W),
    ("POST", r"/statuses/.+", (_STATUSES,), _W),
    ("POST", r"/pulls.*", (_PULLS,), _W),
    ("PATCH", r"/pulls/\d+", (_PULLS,), _W),
    ("(POST|PATCH)", r"/issues/.*", (_ISSUES, _PULLS), _W),
    ("(POST|PUT|PATCH|DELETE)", r"/(contents|git|releases).*", (_CONTENTS,), _W),
)


@dataclass(frozen=True)
class Token:
    """Um token emitido: de quem é e o que pode."""

    value: str
    login: str
    permissions: dict[str, str]
    actions: bool = False
    """``GITHUB_TOKEN``: o que ele cria não dispara workflows."""
    repos: frozenset[str] = frozenset({"loja"})
    """Repositórios que o token alcança (o da App Hermes Leitura: só o ``.github``)."""

    def has(self, name: str, level: str) -> bool:
        if name == "metadata":
            return True
        return _RANK[self.permissions.get(name, "none")] >= _RANK[level]


def check(token: Token, method: str, route: str) -> None:
    """Levanta 403 se o token não pode fazer a chamada no repositório."""
    for verbs, pattern, names, level in _RULES:
        if re.fullmatch(verbs, method) and re.fullmatch(pattern, route):
            if any(token.has(n, level) for n in names):
                return
            wanted = " ou ".join(names)
            raise RefusedError(403, f"Resource not accessible by integration ({wanted}: {level})")
    raise RefusedError(404, f"rota não imitada: {method} {REPO}{route}")
