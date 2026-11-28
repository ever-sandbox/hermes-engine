"""Resumo de log para achados: as linhas que explicam a falha, não só o final."""

import re

__all__ = ["summarize_log"]

_ANSI = re.compile(r"\x1b\[[0-9;]*m")
_ERROR = re.compile(r"\b(error|err!|fail(ed|ure)?|exception|fatal|invalid|missing)\b", re.I)


def summarize_log(log: str, max_errors: int = 10, tail: int = 5) -> str:
    """Primeiras linhas com cara de erro + as últimas linhas, sem repetir e sem cores."""
    lines = [_ANSI.sub("", line).rstrip() for line in log.splitlines()]
    lines = [line for line in lines if line.strip()]
    errors = [line for line in lines if _ERROR.search(line)][:max_errors]
    picked = list(dict.fromkeys([*errors, *lines[-tail:]]))
    return "\n".join(picked)
