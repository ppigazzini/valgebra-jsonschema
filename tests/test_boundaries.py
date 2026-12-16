"""The package's boundaries, held by tests rather than by convention."""

import ast
import json
import re
from pathlib import Path

import pytest

from valgebra_jsonschema.schema import (
    ANNOTATIONS,
    REFUSED,
    SUPPORTED,
    Compiler,
    compile_with_fallbacks,
)

PACKAGE = Path(__file__).parent.parent / "valgebra_jsonschema"

#: Every keyword of the draft 2020-12 vocabularies, from the meta-schemas.
DRAFT_2020_12 = {
    "core": [
        "$id",
        "$schema",
        "$ref",
        "$anchor",
        "$dynamicRef",
        "$dynamicAnchor",
        "$vocabulary",
        "$comment",
        "$defs",
    ],
    "applicator": [
        "prefixItems",
        "items",
        "contains",
        "additionalProperties",
        "properties",
        "patternProperties",
        "dependentSchemas",
        "propertyNames",
        "if",
        "then",
        "else",
        "allOf",
        "anyOf",
        "oneOf",
        "not",
    ],
    "unevaluated": ["unevaluatedItems", "unevaluatedProperties"],
    "validation": [
        "type",
        "const",
        "enum",
        "multipleOf",
        "maximum",
        "exclusiveMaximum",
        "minimum",
        "exclusiveMinimum",
        "maxLength",
        "minLength",
        "pattern",
        "maxItems",
        "minItems",
        "uniqueItems",
        "maxContains",
        "minContains",
        "maxProperties",
        "minProperties",
        "required",
        "dependentRequired",
    ],
    "meta-data": [
        "title",
        "description",
        "default",
        "deprecated",
        "readOnly",
        "writeOnly",
        "examples",
    ],
    "format-annotation": ["format"],
    "content": ["contentEncoding", "contentMediaType", "contentSchema"],
}


def test_only_the_boundary_module_imports_valgebra():
    for path in PACKAGE.glob("*.py"):
        if path.name == "_valgebra.py":
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        imported = {
            node.module.split(".")[0]
            for node in ast.walk(tree)
            if isinstance(node, ast.ImportFrom) and node.module
        } | {
            alias.name.split(".")[0]
            for node in ast.walk(tree)
            if isinstance(node, ast.Import)
            for alias in node.names
        }
        assert "valgebra" not in imported, path.name


def test_every_draft_2020_12_keyword_is_classified_once():
    every = [k for words in DRAFT_2020_12.values() for k in words]
    classes = {"supported": SUPPORTED, "annotation": ANNOTATIONS, "refused": REFUSED}
    for keyword in every:
        homes = [name for name, words in classes.items() if keyword in words]
        assert len(homes) == 1, (keyword, homes)


def test_the_inventory_names_no_keyword_outside_the_vocabularies():
    every = {k for words in DRAFT_2020_12.values() for k in words}
    extra = (
        (SUPPORTED | REFUSED)
        - every
        # Draft 2020-12's meta-schema defines `dependencies` beside its vocabularies.
        - {"dependencies", "$recursiveRef", "$recursiveAnchor", "definitions"}
    )
    assert extra == set()
    assert json.dumps(sorted(SUPPORTED))


def _inventory():
    """Read the page's table: each class, and the keywords its row names."""
    page = (Path(__file__).parent.parent / "docs" / "conformance.md").read_text(encoding="utf-8")
    table = page[page.index("| class | keywords |") :]
    rows = {}
    for line in table.splitlines()[2:]:
        if not line.startswith("|"):
            break
        name, words = line.strip("|").split("|", 1)
        rows[name.strip()] = set(re.findall(r"`([^`]+)`", words))
    return rows


def test_the_page_lists_each_class_as_the_code_does():
    rows = _inventory()
    exact, opaque = rows["translated exactly"], rows["translated as an opaque predicate"]
    assert exact | opaque == set(SUPPORTED)
    # A step is exact where it is whole or in halves, a name where it is words or listed, and a
    # pattern's key, a oneOf and a reference where the schema is inside valgebra's limit.
    assert exact & opaque == {"multipleOf", "patternProperties", "propertyNames", "oneOf", "$ref"}
    assert rows["annotations"] == set(ANNOTATIONS)
    assert rows["refused"] == set(REFUSED)


@pytest.mark.parametrize(
    "schema",
    [
        {"propertyNames": {"not": {"const": "a"}}},
        {"uniqueItems": True},
        {"contains": {"type": "integer"}, "minContains": 2},
        {"contains": {"type": "integer"}, "maxContains": 2},
        {"multipleOf": 0.1},
        {"multipleOf": 2**53 + 2},
    ],
)
def test_what_the_page_calls_opaque_is_opaque(schema):
    compiler = Compiler(schema)
    compiler.compile(schema)
    assert compiler.opaque, schema


def test_the_patterns_of_a_schema_past_the_limit_are_opaque():
    def level(depth: int, leaf: int = 0) -> dict[str, object]:
        if depth == 0:
            return {"maxLength": leaf}
        # One key may match any two, so the keys split into sixteen cells a level.
        patterns = {c: level(depth - 1, 4 * leaf + i) for i, c in enumerate("abcd")}
        return {"patternProperties": patterns, "additionalProperties": False}

    assert compile_with_fallbacks(level(1), level(1))[0].opaque == set()
    assert compile_with_fallbacks(level(3), level(3))[0].opaque == {"patternProperties"}


@pytest.mark.parametrize(
    "schema",
    [
        {"multipleOf": 2},
        {"multipleOf": 0.5},
        {"contains": {"type": "integer"}, "minContains": 1},
        {"contains": {"type": "integer"}, "minContains": 0},
        {"contains": {"type": "integer"}, "minContains": 0, "maxContains": 0},
        {"contains": {"type": "integer"}, "minContains": 3, "maxContains": 2},
        {"patternProperties": {letter: {"maxLength": ord(letter)} for letter in "abcdefgh"}},
        {"propertyNames": {"maxLength": 1}},
        {"propertyNames": {"enum": ["a", "b"]}},
        {"propertyNames": {"const": "a"}},
        {"propertyNames": True},
        {"propertyNames": False},
        {"type": "integer", "minimum": 1},
        {"pattern": "a"},
        {"properties": {"a": {"type": "string"}}, "required": ["a"]},
        {"dependencies": {"a": ["b"], "c": {"minProperties": 2}}},
        {"if": {"type": "string"}, "then": {"minLength": 1}},
    ],
)
def test_what_the_page_calls_exact_is_not_opaque(schema):
    compiler = Compiler(schema)
    compiler.compile(schema)
    assert not compiler.opaque, schema
