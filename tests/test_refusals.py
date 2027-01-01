"""Where a refusal stands: `Unsupported.location` names the schema object it is of."""

import copy
import json
import pickle
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from valgebra_jsonschema import Compiler, Unsupported, compile_schema
from valgebra_jsonschema.schema import _LISTS, _MAP, _ONE

SUITE = Path(__file__).parent / "data" / "json-schema-test-suite"
DRAFT_7 = {"$schema": "http://json-schema.org/draft-07/schema#"}
#: A schema no draft admits, and one that names nothing.
BAD: dict[str, object] = {"minimum": "0"}
NONE: dict[str, object] = {"$ref": "#/$defs/none"}


def _refusal(schema: object, documents: dict[str, object] | None = None) -> Unsupported:
    with pytest.raises(Unsupported) as refused:
        compile_schema(schema, documents=documents or {})
    return refused.value


@pytest.mark.parametrize(
    ("schema", "documents", "location"),
    [
        (BAD, {}, ""),
        (7, {}, ""),
        ({"properties": {"a": {}, "b": BAD}}, {}, "/properties/b"),
        ({"properties": {"a/b~c": {"allOf": [{}, BAD]}}}, {}, "/properties/a~1b~0c/allOf/1"),
        # What a reference names, and the reference that names nothing, alone in its object or not.
        ({"items": {"$ref": "#/$defs/a"}, "$defs": {"a": BAD}}, {}, "/$defs/a"),
        ({"items": NONE}, {}, "/items"),
        ({"items": {**NONE, "type": "object"}}, {}, "/items"),
        ({"items": {"type": "object", "properties": {"k": NONE}}}, {}, "/items/properties/k"),
        # An embedded resource stands in the document, whatever its URI.
        ({"allOf": [{"$id": "https://a.test/x", "items": BAD}]}, {}, "/allOf/0/items"),
        # A supplied document is named by the URI it is supplied by.
        ({"items": {"$ref": "p#/$defs/q"}}, {"p": {"$defs": {"q": BAD}}}, "p#/$defs/q"),
        ({"items": {"$ref": "p"}}, {"o": {"items": {**BAD}}, "p#": {"not": BAD}}, "p#/not"),
        ({"items": {"$ref": "https://a.test/p"}}, {"https://a.test/p": BAD}, "https://a.test/p#"),
        ({"items": {"$ref": "p"}}, {"p": {"$schema": "https://a.test/d"}}, "/items"),
        # An older draft's schema is read as `upgrade` writes it.
        ({**DRAFT_7, "items": [{}, BAD]}, {}, "/prefixItems/1"),
        (
            {"items": {**DRAFT_7, "$id": "https://a.test/x", "items": [BAD]}},
            {},
            "/items/prefixItems/0",
        ),
        # So is one under a keyword that holds no schema, where a reference names it.
        (
            {**DRAFT_7, "default": {"items": [{}], **BAD}, "not": {"$ref": "#/default"}},
            {},
            "/default",
        ),
        # One read from a copy that compiles, and the refused one a level below another keyword.
        (
            {
                **DRAFT_7,
                "default": {"items": [{}]},
                "allOf": [{"$ref": "#/default"}],
                "not": {"not": BAD},
            },
            {},
            "/not/not",
        ),
        # Read before it is compiled: a name's words, and what an `unevaluated*` looks past.
        ({"propertyNames": {"minLength": "1"}}, {}, "/propertyNames"),
        ({"propertyNames": {"pattern": "("}}, {}, "/propertyNames"),
        (
            {"unevaluatedItems": False, "$ref": "#/$defs/a", "$defs": {"a": {**NONE, "items": {}}}},
            {},
            "/$defs/a",
        ),
        ({"unevaluatedItems": False, "allOf": [{"allOf": [{"allOf": 1}]}]}, {}, "/allOf/0/allOf/0"),
        # A key no JSON object has is refused where the map of it stands.
        ({"items": {"properties": {1: {}}}}, {}, "/items"),
        ({1: {2: {}}, "items": BAD}, {}, "/items"),
        # A set valgebra refuses, and a base no URI is.
        ({"items": {"allOf": [{"$ref": "#/items"}]}}, {}, "/items/allOf/0"),
        ({"$id": "https://a.test", "items": {"$id": "http://[x", "minimum": 1}}, {}, "/items"),
        ({"$id": "https://a.test", "not": {"$id": "http://[x", "minimum": 1}}, {}, "/not"),
        (
            {
                "$id": "https://a.test",
                "oneOf": [
                    {"$id": "http://[x", "minimum": 1},
                    {"type": "array", "items": {"minimum": 1}},
                ],
            },
            {},
            "/oneOf/0",
        ),
        ({"$id": "https://a.test", "anyOf": [{"$id": "http://[x", "minimum": 1}]}, {}, "/anyOf/0"),
    ],
)
def test_a_refusal_names_where_the_schema_it_is_of_stands(schema, documents, location) -> None:
    refused = _refusal(schema, documents)
    assert refused.location == location
    assert refused.__cause__ is not refused
    told = pickle.loads(pickle.dumps(refused))  # noqa: S301 - pickled here
    assert (str(told), told.location) == (str(refused), location)


def test_a_refusal_of_no_schema_object_stands_nowhere() -> None:
    holds_itself: dict[str, object] = {"type": "object"}
    holds_itself["not"] = holds_itself
    assert _refusal(holds_itself).location is None
    with pytest.raises(Unsupported) as refused:
        Compiler({}).resolve("#/none")
    assert refused.value.location is None
    with pytest.raises(Unsupported) as refused:
        Compiler({"items": {}}).compile({"minimum": "0"})
    assert refused.value.location is None


@pytest.mark.parametrize("keyword", ["oneOf", "anyOf", "allOf"])
def test_a_branch_past_valgebras_limit_is_told_in_the_first_reading_of_it(keyword: str) -> None:
    """`compile_schema` reads a schema again where valgebra refuses the first set of it."""
    branches = [{"type": "string"}, {"$id": "http://[x", "minimum": 1}]
    schema = {"$id": "https://a.test", keyword: branches}
    with pytest.raises(Unsupported, match="valgebra refuses the schema") as refused:
        Compiler(schema).compile(schema)
    assert refused.value.location == f"/{keyword}/1"
    assert _refusal(schema).location == f"/{keyword}/1"


def test_an_object_held_at_several_places_stands_at_the_shallowest() -> None:
    assert _refusal({"items": {"items": BAD}, "not": BAD}).location == "/not"


def _places(node: object, place: str = "") -> Iterator[tuple[dict[str, Any], str]]:
    """Yield each schema object of a document with its JSON Pointer."""
    if not isinstance(node, dict):
        return
    yield node, place
    for key, value in node.items():
        if key in _ONE:
            yield from _places(value, f"{place}/{key}")
        elif key in _MAP and isinstance(value, dict):
            for name, one in value.items():
                step = name.replace("~", "~0").replace("/", "~1")
                yield from _places(one, f"{place}/{key}/{step}")
        elif key in _LISTS and isinstance(value, list):
            for index, one in enumerate(value):
                yield from _places(one, f"{place}/{key}/{index}")


def _location(schema: object) -> str | None:
    """Return where the refusal of ``schema`` stands, or None for a schema that compiles."""
    try:
        compile_schema(schema)
    except Unsupported as refused:
        return refused.location or ""
    return None


@pytest.mark.parametrize("path", sorted(SUITE.glob("*.json")), ids=lambda path: path.stem)
def test_a_keyword_refused_anywhere_in_a_document_is_told_where_it_stands(path: Path) -> None:
    """Whatever keywords are around it, and whichever reads the object it is in first."""
    for group in json.loads(path.read_text(encoding="utf-8")):
        schema = group["schema"]
        if _location(schema) is not None:
            continue
        for number, (_, place) in enumerate([*_places(schema)]):
            for keyword, held in (("minLength", "1"), ("pattern", "("), ("$ref", "#/$defs/none")):
                planted = copy.deepcopy(schema)
                [*_places(planted)][number][0][keyword] = held
                assert _location(planted) in (None, place), planted
