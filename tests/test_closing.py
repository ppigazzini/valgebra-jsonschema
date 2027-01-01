"""A schema read closed at its root: its members holding no key no keyword evaluates."""

import pytest
from valgebra import intersection, nothing

from valgebra_jsonschema import Unsupported, closed, compile_schema

DETECTION = {
    "type": "object",
    "properties": {
        "object_id": {"type": "string"},
        "confidence": {"type": "number", "minimum": 0, "maximum": 1},
    },
    "required": ["object_id", "confidence"],
}
#: An argument a detection meets only through a key it does not name.
DISTANCE = {
    "type": "object",
    "properties": {
        "unit": {"type": "string", "const": "m"},
        "value": {"type": "number", "minimum": 0.2, "maximum": 0.6},
    },
    "required": ["unit", "value"],
}
#: A result whose keys a definition and the root declare between them.
INHERITED = {
    "$defs": {
        "Base": {
            "type": "object",
            "properties": {"object_id": {"type": "string"}},
            "required": ["object_id"],
        }
    },
    "allOf": [{"$ref": "#/$defs/Base"}],
    "properties": {"confidence": {"type": "number"}},
    "required": ["confidence"],
}


def test_a_closed_result_meets_no_argument_through_a_key_it_does_not_name() -> None:
    argument = compile_schema(DISTANCE)
    assert intersection(compile_schema(DETECTION), argument).relation_to(nothing) == "not_subset"
    assert intersection(compile_schema(closed(DETECTION)), argument).relation_to(nothing) == (
        "subset"
    )


def test_a_key_a_reference_declares_is_evaluated_and_another_is_not() -> None:
    reading = compile_schema(closed(INHERITED))
    result = {"object_id": "obj_1", "confidence": 0.5}
    assert reading.is_valid(result)
    assert not reading.is_valid({**result, "unit": "m"})
    assert reading.relation_to(nothing) == "not_subset"
    assert reading.relation_to(compile_schema(INHERITED)) == "subset"
    # `additionalProperties` sees its sibling `properties` alone, so it empties the same result.
    sibling = compile_schema({**INHERITED, "additionalProperties": False})
    assert sibling.relation_to(nothing) == "subset"


def test_a_record_under_a_property_stays_as_written() -> None:
    pose = {"type": "object", "properties": {"x": {"type": "number"}}, "required": ["x"]}
    schema = {"type": "object", "properties": {"pose": pose}, "required": ["pose"]}
    reading = compile_schema(closed(schema))
    assert reading.is_valid({"pose": {"x": 1, "unit": "m"}})
    assert not reading.is_valid({"pose": {"x": 1}, "unit": "m"})


def test_a_value_of_another_kind_is_held_as_the_schema_holds_it() -> None:
    reading = compile_schema(closed({"type": ["object", "string"], "properties": {"a": {}}}))
    assert reading.is_valid("text")
    assert reading.is_valid({"a": 1})
    assert not reading.is_valid({"b": 1})
    assert closed(True) == {"unevaluatedProperties": False}
    assert closed(False) is False


def test_a_key_the_root_evaluates_by_unevaluated_properties_is_kept() -> None:
    limit = {"type": "number", "maximum": 3}
    for keyword in ("additionalProperties", "unevaluatedProperties"):
        schema = {"properties": {"a": {}}, keyword: limit}
        reading = compile_schema(closed(schema))
        assert reading.is_valid({"a": 1, "b": 2})
        assert not reading.is_valid({"a": 1, "b": 4})
        assert reading.relation_to(compile_schema(schema)) == "subset"
    shut = {"properties": {"a": {}}, "unevaluatedProperties": False}
    assert closed(shut) == shut


#: Schemas a reference leads back to the root of, each way one is named, and the same with none.
RECURSIVE = {
    "pointer": {"properties": {"next": {"$ref": "#"}}},
    "empty": {"properties": {"next": {"$ref": ""}}},
    "identifier": {"$id": "https://a.test/t", "properties": {"next": {"$ref": "https://a.test/t"}}},
    "relative": {"$id": "t.json", "properties": {"next": {"$ref": "t.json"}}},
    "empty fragment": {"$id": "t.json#", "properties": {"next": {"$ref": "t.json#"}}},
    "anchor": {"$anchor": "root", "properties": {"next": {"$ref": "#root"}}},
    "dynamic": {"$dynamicAnchor": "root", "properties": {"next": {"$dynamicRef": "#root"}}},
    "definition": {
        "$defs": {"Node": {"properties": {"next": {"$ref": "#"}}}},
        "properties": {"next": {"$ref": "#/$defs/Node"}},
    },
    "2019-09": {
        "$schema": "https://json-schema.org/draft/2019-09/schema",
        "$recursiveAnchor": True,
        "properties": {"next": {"$recursiveRef": "#"}},
    },
    # Draft-06 knows no `if`, and a pointer finds what it holds all the same.
    "left out": {
        "$schema": "http://json-schema.org/draft-06/schema#",
        "if": {"allOf": [{"$ref": "#"}]},
        "properties": {"next": {"$ref": "#/if"}},
    },
    "none": {"properties": {"next": {"properties": {"next": {}}}}},
}


@pytest.mark.parametrize("name", RECURSIVE)
def test_the_root_alone_is_closed_however_a_reference_names_it(name: str) -> None:
    schema = RECURSIVE[name]
    reading = compile_schema(closed(schema))
    assert reading.is_valid({"next": {"next": {}, "other": 1}})
    assert reading.is_valid({"next": 1})
    assert not reading.is_valid({"next": {}, "other": 1})
    assert reading.relation_to(compile_schema(schema)) == "subset"


@pytest.mark.parametrize(
    "outer",
    [
        lambda inner: {"not": inner},
        lambda inner: {"oneOf": [inner, {"properties": {"end": True}, "required": ["end"]}]},
        lambda inner: {"if": inner, "then": True, "else": False},
    ],
    ids=["not", "oneOf", "if"],
)
def test_a_closing_is_no_wider_where_a_record_is_told_by_being_outside_the_root(outer) -> None:
    """Closed too, the root an object is told apart from holds less, and its complement more."""
    root = {"type": "object", "properties": {"next": outer({"$ref": "#"})}}
    published, reading = compile_schema(root), compile_schema(closed(root))
    assert reading.relation_to(published) == "subset"
    for value in ({"next": {"other": 1}}, {"next": {"end": True}}, {"next": {}}, {"next": 1}):
        assert reading.is_valid(value) == published.is_valid(value)


def test_a_schema_no_reference_leads_back_in_is_closed_as_it_stands() -> None:
    for schema in (DETECTION, INHERITED, {"properties": {"$ref": {"type": "string"}}}):
        assert closed(schema) == {**schema, "unevaluatedProperties": False}


def test_a_value_json_has_no_kind_for_is_left_to_the_compile() -> None:
    schema: dict[str, object] = {"const": (1, "$ref")}
    assert closed(schema) == {**schema, "unevaluatedProperties": False}
    reading = closed({**schema, "items": {"$ref": "#"}})
    assert isinstance(reading, dict)
    assert reading["$ref"] == "published.invalid"


def test_a_document_nested_past_the_bound_is_closed_and_refused_when_it_compiles() -> None:
    holds_itself: dict[str, object] = {"type": "object"}
    holds_itself["not"] = holds_itself
    reading = closed(holds_itself)
    assert isinstance(reading, dict)
    assert "$ref" in reading
    with pytest.raises(Unsupported, match="nests past 256"):
        compile_schema(reading)


def test_a_closing_written_around_the_root_keeps_its_identity_and_its_dialect() -> None:
    dialect = "https://json-schema.org/draft/2020-12/schema"
    schema = {"$schema": dialect, "$id": "https://a.test/t#", "items": {"$ref": "#"}}
    assert closed(schema) == {
        "$schema": dialect,
        "$ref": "https://a.test/t",
        "$defs": {"published": {**schema, "$id": "https://a.test/t"}},
        "unevaluatedProperties": False,
    }
    assert schema["$id"] == "https://a.test/t#"
    # An `$id` that is no text names nothing, and neither does one that is a fragment alone.
    for identifier in (7, "", "#t"):
        unnamed = closed({"$id": identifier, "items": {"$ref": "#"}})
        assert isinstance(unnamed, dict)
        assert unnamed["$ref"] == "published.invalid"
    other = closed({"$schema": "https://a.test/dialect", "items": {"$ref": "#"}})
    with pytest.raises(Unsupported, match="this dialect is not supported"):
        compile_schema(other)


#: A reference to a document beside the schema, in each form RFC 3986 gives a relative one.
BESIDE = [
    *("pose.json", "./pose.json", "../pose.json", "defs/pose.json", "a/../pose.json"),
    *("/pose.json", "//a.test/pose.json", "?v=1", "pose.json#/$defs/Pose", "https://a.test/pose"),
]


@pytest.mark.parametrize("uri", BESIDE)
def test_a_reference_to_another_document_names_it_in_the_schema_closed(uri: str) -> None:
    pose = {"properties": {"x": {"type": "number"}}, "required": ["x"]}
    documents = {uri.partition("#")[0]: {**pose, "$defs": {"Pose": pose}}}
    schema = {"type": "object", "properties": {"pose": {"$ref": uri}}}
    # A root with no URI is no target of another document's: nothing is written around it.
    assert closed(schema) == {**schema, "unevaluatedProperties": False}
    reading = compile_schema(closed(schema), documents=documents)
    assert reading.is_valid({"pose": {"x": 1, "other": 1}})
    assert not reading.is_valid({"pose": {"x": "s"}})
    assert not reading.is_valid({"pose": {"x": 1}, "other": 1})
    assert reading.relation_to(compile_schema(schema, documents=documents)) == "subset"


@pytest.mark.parametrize("uri", ["pose.json", "defs/pose.json", "/pose.json", "//a.test/pose"])
def test_a_tree_closed_names_the_documents_its_schema_does(uri: str) -> None:
    documents = {uri: {"properties": {"x": {"type": "number"}}}}
    schema = {"properties": {"next": {"$ref": "#"}, "pose": {"$ref": uri}}}
    reading = compile_schema(closed(schema), documents=documents)
    assert reading.is_valid({"next": {"pose": {"x": 1}, "other": 1}})
    assert not reading.is_valid({"next": {"pose": {"x": "s"}}})
    assert not reading.is_valid({"pose": {"x": 1}, "other": 1})


DRAFT_2019 = {"$schema": "https://json-schema.org/draft/2019-09/schema", "$recursiveAnchor": True}


@pytest.mark.parametrize(
    ("root", "node", "up"),
    [
        ({"$id": "https://a.test/tree"}, {}, {"$ref": "https://a.test/tree"}),
        ({"$dynamicAnchor": "node"}, {"$dynamicAnchor": "node"}, {"$dynamicRef": "#node"}),
        (DRAFT_2019, DRAFT_2019, {"$recursiveRef": "#"}),
    ],
    ids=["its URI", "a dynamic anchor", "a recursive anchor"],
)
def test_a_root_another_document_leads_back_to_is_closed_at_the_top_alone(root, node, up) -> None:
    """A root with a URI, or an anchor in the dynamic scope, is read from another document."""
    documents = {"https://a.test/node": {**node, "properties": {"up": up}}}
    schema = {**root, "properties": {"next": {"$ref": "https://a.test/node"}, "a": False}}
    reading = compile_schema(closed(schema), documents=documents)
    assert reading.is_valid({"next": {"up": {"other": 1}}})
    assert not reading.is_valid({"next": {"up": {"a": 1}}})
    assert not reading.is_valid({"next": {}, "other": 1})


def test_a_tree_that_declares_no_id_is_held_under_one_uri() -> None:
    """Two such trees claim it in one document, and a dot segment is resolved against it."""
    tree = {"properties": {"next": {"$ref": "#"}}}
    named = {**tree, "$id": "https://a.test/tree"}
    reading = compile_schema({"properties": {"a": closed(tree), "b": closed(named)}})
    assert reading.is_valid({"a": {"next": {"c": 1}}, "b": {"next": {"c": 1}}})
    assert not reading.is_valid({"a": {"c": 1}})
    assert not reading.is_valid({"b": {"c": 1}})
    with pytest.raises(Unsupported, match="which two schema objects of one document claim"):
        compile_schema({"properties": {"a": closed(tree), "b": closed(tree)}})
    beside = {"properties": {"next": {"$ref": "#"}, "pose": {"$ref": "../pose.json"}}}
    with pytest.raises(Unsupported, match="names a document this one does not hold"):
        compile_schema(closed(beside), documents={"../pose.json": {}})
    beside["$id"] = "https://a.test/tree/all.json"
    reading = compile_schema(closed(beside), documents={"https://a.test/pose.json": {}})
    assert not reading.is_valid({"c": 1})


def test_a_schema_closed_twice_is_closed_once() -> None:
    for schema in (DETECTION, INHERITED, *RECURSIVE.values()):
        once = closed(schema)
        assert closed(once) == once
        assert closed(once) is not once
    # The keyword written by hand closes the root its references read, as its author states it.
    by_hand = {"properties": {"next": {"$ref": "#"}}, "unevaluatedProperties": False}
    assert closed(by_hand) == by_hand


def test_an_older_draft_is_upgraded_before_it_is_closed() -> None:
    draft7 = {"$schema": "http://json-schema.org/draft-07/schema#", "properties": {"a": {}}}
    reading = compile_schema(closed(draft7))
    assert reading.is_valid({"a": 1})
    assert not reading.is_valid({"b": 1})
    # Draft-04 writes an exclusive bound as a flag beside `minimum`, read under its own draft.
    draft4 = {
        "$schema": "http://json-schema.org/draft-04/schema#",
        "properties": {"a": {"minimum": 5, "exclusiveMinimum": True}},
    }
    reading = compile_schema(closed(draft4))
    assert reading.is_valid({"a": 6})
    assert not reading.is_valid({"a": 5})


def test_a_closing_keeps_what_a_pointer_finds_by_a_keyword_left_out() -> None:
    schema = {
        "$schema": "http://json-schema.org/draft-06/schema#",
        "if": {"type": "integer"},
        "x-a": {"items": [{"type": "integer"}]},
        "properties": {"a": {"$ref": "#/if"}, "b": {"$ref": "#/x-a"}},
    }
    for reading in (compile_schema(schema), compile_schema(closed(schema))):
        assert reading.is_valid({"a": 1, "b": [1, "s"]})
        assert not reading.is_valid({"a": "s"})
        assert not reading.is_valid({"b": ["s"]})
    assert not reading.is_valid({"c": 1})
    # Around the root, which a reference leads back to, a pointer finds the same.
    recursive = {**schema, "properties": {**schema["properties"], "next": {"$ref": "#"}}}
    reading = compile_schema(closed(recursive))
    assert reading.is_valid({"a": 1, "next": {"b": [1, "s"], "c": 1}})
    assert not reading.is_valid({"next": {"b": ["s"]}})
    assert not reading.is_valid({"c": 1})


def test_a_closing_the_compiler_cannot_read_is_refused_when_it_compiles() -> None:
    wide = {"anyOf": [{"properties": {f"k{i}": {"type": "integer"}}} for i in range(7)]}
    with pytest.raises(Unsupported, match="more than 64 cases"):
        compile_schema(closed(wide))
    with pytest.raises(Unsupported, match="an object or a boolean, not list"):
        closed(["not", "a", "schema"])
