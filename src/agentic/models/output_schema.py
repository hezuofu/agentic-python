from __future__ import annotations

from copy import deepcopy
from typing import Any, Protocol, runtime_checkable

from ..agent import Model


@runtime_checkable
class StructuredOutputModel(Protocol):
    def with_output_schema(self, schema: dict[str, Any]) -> Model:
        """Return a request-local model with the schema, without modifying this model."""
        ...


def strict_output_schema(schema: dict[str, Any]) -> dict[str, Any]:
    """Prepare an object schema for strict Chat Completions output."""
    schema = deepcopy(schema)
    if schema.get("type") != "object":
        raise ValueError("Native JSON output requires an object at the root")

    def visit(node: dict[str, Any]) -> None:
        if {"default", "prefixItems", "patternProperties", "allOf", "oneOf"} & node.keys():
            raise ValueError("Native JSON output schema contains unsupported keywords")
        if node.get("type") == "object":
            properties = node.get("properties", {})
            if node.get("additionalProperties", False) is not False:
                raise ValueError("Native JSON output does not support open maps")
            if set(node.get("required", ())) != properties.keys():
                raise ValueError("Native JSON output requires every declared field")
            node["additionalProperties"] = False
            node["properties"] = properties
            node["required"] = list(properties)
            for child in properties.values():
                visit(child)
        for child in node.get("$defs", {}).values():
            visit(child)
        for child in node.get("anyOf", ()):
            visit(child)
        if isinstance(node.get("items"), dict):
            visit(node["items"])

    visit(schema)
    return schema
