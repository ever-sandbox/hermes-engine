"""Campos de um YAML que o JSON Schema de outra versão do engine recusaria (contrato estrito).

Puro: segue ``$ref`` e ``anyOf`` (campo opcional) e só aponta o campo desconhecido onde o objeto
é fechado (``additionalProperties: false``), como o pydantic do engine faria.
"""

from collections.abc import Iterator, Mapping
from typing import Any

__all__ = ["unknown_keys"]


def _node(root: Mapping[str, Any], node: Any) -> Mapping[str, Any] | None:
    """O ramo de objeto de um nó do JSON Schema (segue ``$ref`` e ``anyOf``)."""
    for _ in range(20):
        if not isinstance(node, Mapping):
            return None
        if "$ref" in node:
            node = root.get("$defs", {}).get(str(node["$ref"]).rsplit("/", 1)[-1])
            continue
        options = [o for o in node.get("anyOf", ()) if isinstance(o, Mapping)]
        objects = [o for o in options if o.get("type") != "null"]
        if not options or len(objects) != 1:
            return node
        node = objects[0]
    return None


def _unknown(root: Mapping[str, Any], node: Any, data: Any, path: str) -> Iterator[str]:
    found = _node(root, node)
    if found is None or not isinstance(data, Mapping):
        return
    props, extra = found.get("properties", {}), found.get("additionalProperties", True)
    for key, value in data.items():
        where = f"{path}.{key}" if path else str(key)
        if str(key) in props:
            yield from _unknown(root, props[str(key)], value, where)
        elif extra is False:
            yield where
        elif isinstance(extra, Mapping):
            yield from _unknown(root, extra, value, where)


def unknown_keys(schema: Mapping[str, Any], data: Any) -> list[str]:
    """Campos de ``data`` que o schema (de uma versão do engine) recusaria: contrato estrito."""
    return list(_unknown(schema, schema, data, ""))
