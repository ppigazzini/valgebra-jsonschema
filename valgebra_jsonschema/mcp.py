"""An MCP tool's contract: what it takes and what it returns, as sets.

A server lists each tool with an ``inputSchema``, the arguments object, and optionally an
``outputSchema``. Both are JSON Schema in the dialect their ``$schema`` names, 2020-12 where
it names none, and the protocol has an unsupported dialect fail, which `compile_schema` does.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping
from dataclasses import dataclass
from typing import Any

from valgebra_jsonschema._valgebra import Validator
from valgebra_jsonschema.errors import Unsupported
from valgebra_jsonschema.schema import compile_schema


@dataclass(frozen=True, slots=True)
class Tool:
    """A tool's two contracts. A tool with no ``outputSchema`` promises no structure."""

    name: str
    arguments: Validator[Any]
    result: Validator[Any] | None


def _names_an_object(schema: object) -> bool:
    """Return whether a root schema states ``type: "object"`` itself, as the protocol asks.

    The protocol's schema gives ``inputSchema`` the literal ``type: "object"`` (MCP 2026-07-28,
    ``Tool.inputSchema``), and the SDK client refuses a listing holding a root that is a bare
    ``$ref`` or ``type: ["object"]``, so no client's caller is shown such a tool. What stands
    beside the literal is read as the dialect reads it, a ``$ref`` among them, an applicator
    whose siblings apply beside it (draft 2020-12, section 8.2.3.1).
    """
    return isinstance(schema, dict) and schema.get("type") == "object"


def read_tool(spec: Mapping[str, Any], *, assert_format: bool | Collection[str] = False) -> Tool:
    """Read one entry of a server's tool list into its two contracts.

    Raises `Unsupported` for an ``inputSchema`` that is missing or whose root does not state
    ``type: "object"`` itself, and for anything `compile_schema` refuses, and
    `UnsupportedDialect` for a dialect it does not read. ``assert_format`` reads as it does
    there.
    """
    name = spec.get("name")
    if not isinstance(name, str):
        msg = f"a tool's name is a string, and this one is {name!r:.60}"
        raise Unsupported(msg)
    if "inputSchema" not in spec:
        msg = f"tool {name!r} has no inputSchema"
        raise Unsupported(msg)
    arguments = compile_schema(spec["inputSchema"], assert_format=assert_format)
    if not _names_an_object(spec["inputSchema"]):
        msg = f'tool {name!r} has an inputSchema whose root does not state type: "object"'
        raise Unsupported(msg)
    output = spec.get("outputSchema")
    result = None if output is None else compile_schema(output, assert_format=assert_format)
    return Tool(name, arguments, result)
