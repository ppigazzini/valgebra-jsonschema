"""An MCP tool's contract: what it takes and what it returns, as sets.

A server lists each tool with an ``inputSchema``, the arguments object, and optionally an
``outputSchema``. Both are JSON Schema in the dialect their ``$schema`` names, 2020-12 where
it names none, and the protocol has an unsupported dialect fail, which `compile_schema` does.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from valgebra_jsonschema._valgebra import Validator
from valgebra_jsonschema.schema import (
    REFUSED,
    SUPPORTED,
    Compiler,
    Unsupported,
    compile_schema,
    older,
    upgrade,
)


@dataclass(frozen=True, slots=True)
class Tool:
    """A tool's two contracts. A tool with no ``outputSchema`` promises no structure."""

    name: str
    arguments: Validator[Any]
    result: Validator[Any] | None


#: The keywords a schema asserts with or that refuse it, but those that only name a place or a
#: resource: beside one of them a root's `$ref` is not bare. A keyword the compiler does not read
#: is no assertion, as one it reads as an annotation is none.
_ASSERTING = (SUPPORTED | REFUSED) - {"$ref", "$id", "$anchor", "$dynamicAnchor"}


def _names_an_object(schema: object) -> bool:
    """Return whether a root schema is an object schema, following bare references.

    The protocol has ``inputSchema`` state ``type: "object"``. A schema naming it is an object
    schema whatever stands beside it, since a ``$ref`` is an applicator its siblings meet
    (draft 2020-12, section 8.2.3.1). A root that is a bare ``$ref`` names one where its target
    does, as a generated schema's named root does, however long the chain: bare, no keyword
    beside it asserts, though an anchor or an annotation, an ``x-`` key among them, may stand
    there. A chain that meets a reference twice names none: `compile_schema`, which runs first,
    refuses such a cycle as not contractive, and the walk ends on one whatever it was handed.
    """
    draft = older(schema)
    root = upgrade(schema, draft) if draft is not None else schema
    here = root
    followed: set[str] = set()
    while isinstance(here, dict) and "$ref" in here:
        if here.get("type") in ("object", ["object"]):
            return True
        if set(here) & _ASSERTING:
            return False
        reference = here["$ref"]
        if reference in followed:
            return False
        followed.add(reference)
        here = Compiler(root).resolve(reference, within=here)
    return isinstance(here, dict) and here.get("type") in ("object", ["object"])


def read_tool(spec: Mapping[str, Any], *, assert_format: bool = False) -> Tool:
    """Read one entry of a server's tool list into its two contracts.

    Raises `Unsupported` for an ``inputSchema`` that is missing or names no object, and for
    anything `compile_schema` refuses, and `UnsupportedDialect` for a dialect it does not read.
    ``assert_format`` reads as it does there.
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
        msg = f"tool {name!r} has an inputSchema that names no object"
        raise Unsupported(msg)
    output = spec.get("outputSchema")
    result = None if output is None else compile_schema(output, assert_format=assert_format)
    return Tool(name, arguments, result)
