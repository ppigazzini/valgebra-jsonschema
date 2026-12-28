"""A schema read closed at its root.

`closed(schema)` is the schema whose members are the members of `schema` holding no key that no
keyword of the root evaluates: every value that is not an object, as `schema` holds it, and
every object of `schema` each key of which a `properties`, `patternProperties`,
`additionalProperties` or `unevaluatedProperties` of the root, or of an in-place applicator
reaching the root's instance, evaluates. It asserts `unevaluatedProperties: false` of the root,
whose validation "applies only to the child values of instance names that do not appear in"
those keywords' annotation results (draft 2020-12, section 11.3), so a property an `allOf` or a
`$ref` declares is evaluated, where `additionalProperties`, which sees its own sibling
`properties` alone, would refuse it.

A published schema is open: a key it does not name may hold any value. Closing it is a reading
of the keywords that evaluate keys, so it is this package's rather than valgebra's, and what it
gives is a JSON Schema that `compile_schema` reads like any other. It is narrower than
`schema`, never wider: every member of `closed(schema)` is a member of `schema`. A record nested
under a property stays as written, open where it was, one a reference reads as the root among
them.
"""

from __future__ import annotations

from typing import Any

from valgebra_jsonschema.errors import Unsupported
from valgebra_jsonschema.schema import _LEAVES, MAX_NESTING, older, upgrade

#: The URI a schema with no `$id` is embedded under. `.invalid` is no document's (RFC 2606,
#: section 2).
_PUBLISHED = "https://published.invalid/schema"
#: The keywords of a reference, draft 2019-09's among them.
_REFERENCES = ("$ref", "$dynamicRef", "$recursiveRef")


def closed(schema: object) -> dict[str, object] | bool:
    """Give `schema` read closed at its root: its members holding no key no keyword evaluates.

    The root gains `unevaluatedProperties: false`. Where a reference may lead back to the root, or
    the root holds an `unevaluatedProperties` of its own, the keyword is written around it: the
    result applies `schema`, embedded whole under `$defs`, by a `$ref`, and an object under a
    property that reads the root is as open as `schema` leaves it. An older draft's document, which
    knows no `unevaluatedProperties`, is first rewritten into draft 2020-12 by `upgrade`, as
    `compile_schema` rewrites it. `compile_schema` refuses the result where it refuses the
    keyword beside the root's others: an `anyOf` of more than four branches, more than 64
    cases, or a `$ref` reaching itself at one instance. `Unsupported` is raised for a schema
    that is neither an object nor a boolean.
    """
    document, draft = schema, older(schema)
    if draft is not None:
        schema = upgrade(schema, draft)
    if schema is False:
        return False
    if schema is True:
        return {"unevaluatedProperties": False}
    if not isinstance(schema, dict):
        message = f"a schema is an object or a boolean, not {type(schema).__name__}"
        raise Unsupported(message)
    # `upgrade`'s object keeps what a pointer finds by a keyword it left out.
    read = schema.copy()
    # Read the references of the document itself, those of a part `upgrade` left out among them.
    if schema.get("unevaluatedProperties", False) is not False or not _names_parts(document):
        identifier = schema.get("$id")
        uri = identifier.partition("#")[0] if isinstance(identifier, str) else ""
        read["$id"] = uri or _PUBLISHED
        dialect = {"$schema": schema["$schema"]} if "$schema" in schema else {}
        read = {**dialect, "$ref": read["$id"], "$defs": {"published": read}}
    read["unevaluatedProperties"] = False
    return read


def _names_parts(document: object) -> bool:
    """Return whether each reference in ``document`` is a pointer to a part of its resource.

    A pointer of one step or more names no root, so the root applies to its own instance alone.
    False for a document nested past `MAX_NESTING`, which the compiler refuses. A ``$ref`` that is
    data of a `const` counts too, and costs the reading written around the root.
    """
    level: list[Any] = [document]
    for _ in range(MAX_NESTING):
        below: list[Any] = []
        for held in level:
            inside = held
            if isinstance(held, dict):
                if "$ref" in held or "$dynamicRef" in held or "$recursiveRef" in held:
                    for keyword in _REFERENCES:
                        uri = held.get(keyword)
                        if isinstance(uri, str) and not uri.startswith("#/"):
                            return False
                inside = held.values()
            elif not isinstance(held, list):
                continue
            for value in inside:
                if type(value) in _LEAVES:
                    continue
                below.append(value)
        if not below:
            return True
        level = below
    return False
