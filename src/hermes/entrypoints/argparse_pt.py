"""Parser de argumentos em português: ajuda (``-h``/``--ajuda``), títulos e erros.

O ``argparse`` fala inglês ("usage:", "options:", "the following arguments are required").
Este parser troca os títulos, oferece ``-h``/``--ajuda`` (``--help`` continua valendo) e
traduz as mensagens de erro mais comuns. Os subcomandos herdam a mesma classe.
"""

import argparse
import re
import sys
from collections.abc import Iterable
from typing import Any, NoReturn

__all__ = ["HermesParser", "translate_error"]

_ERRORS = (
    (r"the following arguments are required: ", "faltam os argumentos: "),
    (r"unrecognized arguments: ", "argumentos desconhecidos: "),
    (r"^argument ", "argumento "),
    (r"invalid choice: ", "opção inválida: "),
    (r"\(choose from ", "(escolha entre "),
    (r"expected one argument", "espera um valor"),
    (r"expected at least one argument", "espera pelo menos um valor"),
    (r"not allowed with argument ", "não pode ser usado junto com "),
    (r"invalid (\w+) value: ", r"valor inválido (\1): "),
    (r"ambiguous option: (\S+) could match ", r"opção ambígua: \1 pode ser "),
)


def translate_error(message: str) -> str:
    """Mensagem de erro do argparse em português (o que não conhece fica como está)."""
    for pattern, text in _ERRORS:
        message = re.sub(pattern, text, message)
    return message


class _Formatter(argparse.HelpFormatter):
    def add_usage(
        self,
        usage: str | None,
        actions: Iterable[argparse.Action],
        groups: Iterable[argparse._MutuallyExclusiveGroup],
        prefix: str | None = None,
    ) -> None:
        super().add_usage(usage, actions, groups, "uso: " if prefix is None else prefix)


class HermesParser(argparse.ArgumentParser):
    """``ArgumentParser`` com ajuda e erros em português."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        own_help = kwargs.pop("add_help", True)
        kwargs.setdefault("formatter_class", _Formatter)
        kwargs["add_help"] = False
        super().__init__(*args, **kwargs)
        self._positionals.title = "argumentos"
        self._optionals.title = "opções"
        if own_help:
            self.add_argument(
                "-h", "--ajuda", "--help", action="help", help="mostra esta ajuda e sai"
            )

    def error(self, message: str) -> NoReturn:
        """Uso + erro em português; sai com 2 (config inválida), como o argparse."""
        self.print_usage(sys.stderr)
        self.exit(2, f"✗ {self.prog}: {translate_error(message)}\n")
