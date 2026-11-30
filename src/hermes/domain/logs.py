"""Resumo de log para achados: as linhas que explicam a falha, não só o final."""

import re

__all__ = ["summarize_log"]

_ANSI = re.compile(r"\x1b\[[0-9;]*m")
# Erros do Dagger trazem o ID interno da chamada (base64 enorme) e a cadeia "load xxh3:…:
# inputs:" antes da causa real. Nada disso ajuda quem vai corrigir.
_ENGINE_NOISE = (
    re.compile(r"failed to load \w+ from converted ID: "),
    re.compile(r"load \w+@[A-Za-z0-9+/=_-]{40,}: "),
    re.compile(r"(load xxh3:[0-9a-f]+: (inputs: )?)+"),
)


def _clean(line: str) -> str:
    line = _ANSI.sub("", line)
    for noise in _ENGINE_NOISE:
        line = noise.sub("", line)
    return line.rstrip()


_ERROR = re.compile(r"\b(error|err!|fail(ed|ure)?|exception|fatal|invalid|missing)\b", re.I)


def summarize_log(log: str, max_errors: int = 10, tail: int = 5) -> str:
    """Primeiras linhas com cara de erro + as últimas linhas, sem repetir e sem cores."""
    lines = [_clean(line) for line in log.splitlines()]
    lines = [line for line in lines if line.strip()]
    errors = [line for line in lines if _ERROR.search(line)][:max_errors]
    picked = list(dict.fromkeys([*errors, *lines[-tail:]]))
    return "\n".join(picked)
