"""Expressões ``${{ }}`` do GitHub Actions: o bastante para os workflows do engine.

Operador ou função que os workflows passem a usar e não esteja aqui é erro, nunca vazio.
"""

import json
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

_EMBEDDED = re.compile(r"\$\{\{(.+?)\}\}", re.S)
_TOKEN = re.compile(
    r"\s*(?:(?P<text>'(?:[^']|'')*')|(?P<number>\d+)|(?P<op>==|!=|&&|\|\||[!(),])"
    r"|(?P<name>[A-Za-z_][\w-]*(?:\.(?:[\w-]+|\*))*))"
)


class ExpressionError(Exception):
    """Expressão que o laboratório não sabe avaliar."""


def _truthy(value: Any) -> bool:
    return value not in (None, "", False, 0)


def text_of(value: Any) -> str:
    """Valor como o Actions o escreve numa variável de ambiente."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return str(value).lower()
    return str(value) if not isinstance(value, dict | list) else json.dumps(value)


def _format(template: str, *values: Any) -> str:
    for index, value in enumerate(values):
        template = template.replace(f"{{{index}}}", text_of(value))
    return template


def _contains(haystack: Any, needle: Any) -> bool:
    """``contains()``: item de lista (sem caixa) ou trecho de texto."""
    if isinstance(haystack, list):
        return any(_equal(item, needle) for item in haystack)
    return text_of(needle).lower() in text_of(haystack).lower()


def _equal(left: Any, right: Any) -> bool:
    if isinstance(left, str) and isinstance(right, str):
        return left.lower() == right.lower()
    return text_of(left) == text_of(right) if type(left) is not type(right) else left == right


@dataclass
class _Parser:
    tokens: list[tuple[str, str]]
    context: Mapping[str, Any]
    functions: Mapping[str, Callable[..., Any]]
    at: int = 0

    def peek(self) -> str:
        return self.tokens[self.at][1] if self.at < len(self.tokens) else ""

    def take(self, wanted: str = "") -> tuple[str, str]:
        if self.at >= len(self.tokens) or (wanted and self.peek() != wanted):
            msg = f"esperava {wanted or 'um valor'} em {self.tokens}"
            raise ExpressionError(msg)
        self.at += 1
        return self.tokens[self.at - 1]

    def either(self) -> Any:
        value = self.both()
        while self.peek() == "||":
            self.take()
            other = self.both()
            value = value if _truthy(value) else other
        return value

    def both(self) -> Any:
        value = self.comparison()
        while self.peek() == "&&":
            self.take()
            other = self.comparison()
            value = other if _truthy(value) else value
        return value

    def comparison(self) -> Any:
        value = self.unary()
        while self.peek() in ("==", "!="):
            operator = self.take()[1]
            same = _equal(value, self.unary())
            value = same if operator == "==" else not same
        return value

    def unary(self) -> Any:
        if self.peek() == "!":
            self.take()
            return not _truthy(self.unary())
        if self.peek() == "(":
            self.take()
            value = self.either()
            self.take(")")
            return value
        kind, text = self.take()
        if kind == "text":
            return text[1:-1].replace("''", "'")
        if kind == "number":
            return int(text)
        if kind != "name":
            msg = f"inesperado: {text}"
            raise ExpressionError(msg)
        return self.call(text) if self.peek() == "(" else self.lookup(text)

    def call(self, name: str) -> Any:
        self.take("(")
        values = []
        while self.peek() != ")":
            values.append(self.either())
            if self.peek() == ",":
                self.take()
        self.take(")")
        if name not in self.functions:
            msg = f"função não imitada: {name}"
            raise ExpressionError(msg)
        return self.functions[name](*values)

    def lookup(self, path: str) -> Any:
        if path in ("true", "false"):
            return path == "true"
        head, *rest = path.split(".")
        if head not in self.context:
            msg = f"contexto não imitado: {path}"
            raise ExpressionError(msg)
        value: Any = self.context[head]
        for key in rest:
            if key == "*":  # filtro de objeto: needs.*.result
                value = list(value.values()) if isinstance(value, Mapping) else []
            elif isinstance(value, list):
                value = [v.get(key) if isinstance(v, Mapping) else None for v in value]
            else:
                value = value.get(key) if isinstance(value, Mapping) else None
        return value


@dataclass
class Scope:
    """Contextos (``github``, ``needs``, ``steps``...) e o estado para ``always()`` e afins."""

    context: dict[str, Any]
    failed: bool = False
    functions: dict[str, Callable[..., Any]] = field(default_factory=dict)

    def evaluate(self, expression: str) -> Any:
        tokens, at = [], 0
        text = expression.strip()
        while at < len(text):
            match = _TOKEN.match(text, at)
            if match is None or match.lastgroup is None:
                msg = f"expressão ilegível: {text}"
                raise ExpressionError(msg)
            tokens.append((match.lastgroup, match[match.lastgroup]))
            at = match.end()
        functions = {
            "always": lambda: True,
            "success": lambda: not self.failed,
            "failure": lambda: self.failed,
            "cancelled": lambda: False,
            "format": _format,
            "startsWith": lambda a, b: text_of(a).lower().startswith(text_of(b).lower()),
            "toJSON": json.dumps,
            "contains": _contains,
            **self.functions,
        }
        parser = _Parser(tokens, self.context, functions)
        value = parser.either()
        if parser.at != len(tokens):
            msg = f"sobrou texto em: {text}"
            raise ExpressionError(msg)
        return value

    def condition(self, expression: Any) -> bool:
        """``if:``; sem função de estado, só roda se nada falhou (como no Actions)."""
        if expression is None:
            return not self.failed
        text = str(expression).strip()
        wrapped = _EMBEDDED.fullmatch(text)
        text = wrapped[1] if wrapped else text
        value = _truthy(self.evaluate(text))
        status = re.search(r"\b(always|success|failure|cancelled)\(\)", text)
        return value if status else value and not self.failed

    def fill(self, value: Any) -> str:
        """Texto com as expressões resolvidas."""
        if not isinstance(value, str):
            return text_of(value)
        return _EMBEDDED.sub(lambda m: text_of(self.evaluate(m[1])), value)
