"""A schema read over another record's keys: the members of a schema, their keys renamed."""

from __future__ import annotations

import re
from typing import Any

import pytest

from valgebra_jsonschema import Unsupported, compile_schema, renamed
from valgebra_jsonschema.rename import _NAME_FREE, _SAME_INSTANCE, _SAME_INSTANCE_LISTS

#: The keywords a renaming reads the names of keys in.
_READ_BY_NAME = {
    *("properties", "required", "dependentRequired", "dependentSchemas", "dependencies", "const"),
    *("enum", "propertyNames", "patternProperties"),
}

#: J4's pair: a result whose two keys agree, and an input whose `if` reads that agreement.
OUT = {
    "type": "object",
    "required": ["a", "b"],
    "properties": {"a": {"type": "integer"}, "b": {"type": "integer"}},
    "allOf": [
        {
            "oneOf": [
                {"properties": {"a": {"const": 1}, "b": {"const": 1}}},
                {"properties": {"a": {"const": 2}, "b": {"const": 2}}},
            ]
        }
    ],
}
PAIR = {
    "type": "object",
    "required": ["x", "y"],
    "properties": {"x": {"type": "integer"}, "y": {"type": "integer"}},
    "if": {"properties": {"x": {"const": 1}}},
    "then": {"properties": {"y": {"const": 1}}},
    "else": {"properties": {"y": {"const": 2}}},
}


def test_a_result_is_below_an_input_read_over_its_keys() -> None:
    """J4: `OUT`'s records are below `PAIR` read over `OUT`'s keys, which is no proof as written."""
    over_out = renamed(PAIR, {"x": "a", "y": "b"})
    assert compile_schema(OUT).relation_to(compile_schema(over_out)) == "subset"
    assert compile_schema(OUT).relation_to(compile_schema(PAIR)) != "subset"


def test_a_name_the_schema_holds_is_given_the_old_one() -> None:
    """The renaming is a permutation: `x` taking `a` gives `a` to a key `x` the schema names."""
    schema = {"required": ["a", "x"], "properties": {"a": {"type": "string"}, "x": {}}}
    assert renamed(schema, {"a": "x"}) == {
        "required": ["x", "a"],
        "properties": {"x": {"type": "string"}, "a": {}},
    }
    chained = renamed({"required": ["a", "b", "c"]}, {"a": "b", "b": "c"})
    assert chained == {"required": ["b", "c", "a"]}


def test_the_keywords_of_the_same_instance_are_renamed_and_another_s_are_not() -> None:
    schema = {
        "properties": {"a": {"properties": {"a": {}}, "required": ["a"]}},
        "dependentRequired": {"a": ["b"]},
        "dependentSchemas": {"b": {"required": ["a"]}},
        "dependencies": {"a": ["b"], "b": {"required": ["a"]}},
        "const": {"a": {"a": 1}},
        "enum": [{"b": 2}, 3],
        "propertyNames": {"enum": ["a", "b"]},
        "anyOf": [{"required": ["a"]}],
        "not": {"required": ["b"]},
        "items": {"required": ["a"]},
        "$defs": {"d": {"required": ["a"]}},
    }
    assert renamed(schema, {"a": "x", "b": "y"}) == {
        "properties": {"x": {"properties": {"a": {}}, "required": ["a"]}},
        "dependentRequired": {"x": ["y"]},
        "dependentSchemas": {"y": {"required": ["x"]}},
        "dependencies": {"x": ["y"], "y": {"required": ["x"]}},
        "const": {"x": {"a": 1}},
        "enum": [{"y": 2}, 3],
        "propertyNames": {"enum": ["x", "y"]},
        "anyOf": [{"required": ["x"]}],
        "not": {"required": ["y"]},
        "items": {"required": ["a"]},
        "$defs": {"d": {"required": ["a"]}},
    }


#: What a reference a renaming cannot follow is refused for, after the reference.
_READS_RENAMED = (
    " may read the schema being renamed, whose keys a renaming changes; a reference into "
    "`$defs` or `definitions` is read as written"
)


@pytest.mark.parametrize(
    ("schema", "said"),
    [
        (
            {"patternProperties": {"^a": {}}},
            "`patternProperties` names keys by a pattern, which a renaming does not read",
        ),
        (
            {"propertyNames": {"pattern": "^a"}},
            "`propertyNames` other than a `const` or an `enum` of names is not renamed",
        ),
        ({"$ref": "#"}, "`$ref: '#'`" + _READS_RENAMED),
        ({"properties": {"child": {"$ref": "#"}}}, "`$ref: '#'`" + _READS_RENAMED),
        ({"allOf": [{"required": ["a"]}, {"$ref": "#"}]}, "`$ref: '#'`" + _READS_RENAMED),
        ({"$dynamicRef": "#node"}, "`$dynamicRef: '#node'`" + _READS_RENAMED),
        ({"$recursiveRef": "#"}, "`$recursiveRef: '#'`" + _READS_RENAMED),
        ({"unknownKeyword": 1}, "`unknownKeyword` is a keyword a renaming does not read"),
    ],
    ids=[
        "pattern",
        "names-schema",
        "root-ref",
        "inner-ref",
        "listed-ref",
        "dynamic-ref",
        "recursive-ref",
        "unknown",
    ],
)
def test_a_keyword_a_renaming_cannot_follow_is_refused(schema: dict[str, Any], said: str) -> None:
    with pytest.raises(Unsupported, match=f"^{re.escape(said)}$"):
        renamed(schema, {"a": "x"})


def test_a_key_the_renaming_does_not_name_keeps_its_name() -> None:
    # Every keyword naming keys holds one the renaming leaves, as a key and as a member.
    schema = {
        "properties": {"a": {}, "c": {}},
        "required": ["c"],
        "dependentRequired": {"c": ["a", "d"]},
        "dependentSchemas": {"c": {}},
        "dependencies": {"c": ["d"], "d": {}},
        "const": {"c": 1},
        "enum": [{"a": 1, "c": 2}],
        "anyOf": [{"propertyNames": {"const": "c"}}, {"propertyNames": {"enum": ["a", "c"]}}],
    }
    assert renamed(schema, {"a": "x"}) == {
        "properties": {"x": {}, "c": {}},
        "required": ["c"],
        "dependentRequired": {"c": ["x", "d"]},
        "dependentSchemas": {"c": {}},
        "dependencies": {"c": ["d"], "d": {}},
        "const": {"c": 1},
        "enum": [{"x": 1, "c": 2}],
        "anyOf": [{"propertyNames": {"const": "c"}}, {"propertyNames": {"enum": ["x", "c"]}}],
    }


def test_a_property_names_holding_every_keyword_it_may_is_renamed() -> None:
    # An `enum` member that is no name, an array among them, is kept as it is.
    names = {
        "const": "a",
        "enum": ["a", 5, [1]],
        "type": "string",
        "$comment": "c",
        "title": "t",
        "description": "d",
    }
    assert renamed({"propertyNames": names}, {"a": "x"}) == {
        "propertyNames": {**names, "const": "x", "enum": ["x", 5, [1]]}
    }


def test_two_keys_renamed_to_one_name_are_refused() -> None:
    message = "two keys are renamed to one name, so a member holding both has no renaming"
    with pytest.raises(ValueError, match=f"^{re.escape(message)}$"):
        renamed({"required": ["a", "b"]}, {"a": "x", "b": "x"})


def test_a_chain_closes_whatever_order_its_keys_are_listed_in() -> None:
    # `b -> c` is listed before `a -> b`, the chain's start: `c` still takes `a`, and the three
    # keys stay three.
    schema = {
        "required": ["a", "b", "c"],
        "properties": {"a": {"type": "integer"}, "b": {"type": "string"}, "c": {"type": "null"}},
    }
    result = renamed(schema, {"b": "c", "a": "b"})
    assert result == {
        "required": ["b", "c", "a"],
        "properties": {"b": {"type": "integer"}, "c": {"type": "string"}, "a": {"type": "null"}},
    }
    assert compile_schema(result).is_valid({"b": 1, "c": "s", "a": None})
    assert not compile_schema(result).is_valid({"b": 1, "c": None})


def test_a_boolean_schema_is_its_own_renaming() -> None:
    assert renamed(True, {"a": "x"}) is True
    assert renamed({"anyOf": [False, {"required": ["a"]}]}, {"a": "x"}) == {
        "anyOf": [False, {"required": ["x"]}]
    }


def test_an_empty_renaming_gives_the_schema_as_written() -> None:
    # No key moves, so a keyword a renaming cannot follow is kept as it is.
    schema = {"patternProperties": {"^a": {}}, "required": ["a"]}
    assert renamed(schema, {}) == schema


@pytest.mark.parametrize(("schema", "kind"), [({"not": 3}, "int"), ([{"required": []}], "list")])
def test_a_schema_neither_an_object_nor_a_boolean_is_refused(schema: object, kind: str) -> None:
    with pytest.raises(Unsupported, match=f"^a schema is an object or a boolean, not {kind}$"):
        renamed(schema, {"a": "x"})


@pytest.mark.parametrize(
    ("keyword", "held"),
    [
        ("required", "ab"),
        ("required", {"a": 1}),
        ("enum", "ab"),
        ("enum", {"a": 1}),
        ("dependentRequired", {"a": "bc"}),
        ("properties", 3),
        ("dependentSchemas", None),
        ("allOf", 3),
        ("required", [["a"]]),
    ],
)
def test_a_keyword_holding_what_no_schema_may_is_refused_by_it(keyword: str, held: object) -> None:
    # A text is no list of its characters, and an object no list of its keys.
    said = f"keyword {keyword!r} holds {held!r}, as no schema may"
    with pytest.raises(Unsupported, match=f"^{re.escape(said)}$"):
        renamed({keyword: held}, {"a": "x"})


def _compiles(schema: object) -> bool:
    try:
        compile_schema(schema)
    except Unsupported:
        return False
    return True


#: Values of every kind, among them ones no schema holds at some keyword.
_HELD = (
    *(None, True, 0, 1, 2.5, "", "ab", [], {}, [1], ["a"], ["a", "a"], ["a", 1], [["a"]], [{}]),
    *([{"a": 1}], [None], {"a": 1}, {"a": []}, {"a": ["b"]}, {"a": [1]}, {"a": "b"}, {"a": {}}),
    *({"a": True}, {"a": None}, {1: {}}, ("a",), {"a": ("b",)}, b"a", {"a": {"required": "ab"}}),
    *([{"required": "ab"}], {"a": {"b": 3}}, {"a": {"not": 3}}, {"b"}),
)


def test_a_renaming_changes_no_schema_s_refusal() -> None:
    renamed_at_all = 0
    for keyword in sorted(_NAME_FREE | _SAME_INSTANCE | _SAME_INSTANCE_LISTS | _READ_BY_NAME):
        for held in _HELD:
            schema = {keyword: held, "maxProperties": 9}
            try:
                result = renamed(schema, {"a": "x"})
            except Unsupported:
                continue
            renamed_at_all += 1
            assert _compiles(result) is _compiles(schema), schema
    assert renamed_at_all > 400


def test_an_empty_pattern_properties_names_no_key_and_is_kept() -> None:
    assert renamed({"patternProperties": {}, "required": ["a"]}, {"a": "x"}) == {
        "patternProperties": {},
        "required": ["x"],
    }


def test_a_property_names_of_a_boolean_or_a_constant_name_is_renamed() -> None:
    assert renamed({"propertyNames": False}, {"a": "x"}) == {"propertyNames": False}
    only_a = renamed({"propertyNames": {"const": "a"}}, {"a": "x"})
    assert only_a == {"propertyNames": {"const": "x"}}
    assert compile_schema(only_a).is_valid({"x": 1})
    assert not compile_schema(only_a).is_valid({"a": 1})


def test_a_reference_into_the_definitions_is_kept() -> None:
    schema = {"properties": {"a": {"$ref": "#/$defs/n"}}, "$defs": {"n": {"type": "integer"}}}
    assert renamed(schema, {"a": "x"}) == {
        "properties": {"x": {"$ref": "#/$defs/n"}},
        "$defs": {"n": {"type": "integer"}},
    }


#: Objects over the renamed keys and the names they take, and a value of each other kind.
_VALUES = [
    {"a": 1},
    {"a": 1, "b": None, "x": "a"},
    {"a": 1, "b": True},
    {"a": 1, "b": True, "x": "a"},
    {"a": 2, "y": None},
    {"a": "1"},
    {"x": "a"},
    {"a": 1, "x": "b"},
    {"a": 0, "y": {"a": 1}},
    {},
    [],
    None,
    "a",
]


@pytest.mark.parametrize("value", _VALUES)
def test_a_renamed_member_is_a_member_of_the_renamed_schema(value: object) -> None:
    """`renamed(S, n)` holds a value with its keys renamed exactly where `S` holds the value."""
    names = {"a": "x", "b": "y"}
    to = {"a": "x", "b": "y", "x": "a", "y": "b"}
    schema = {
        "type": "object",
        "required": ["a"],
        "properties": {"a": {"type": "integer"}, "x": {"const": "a"}},
        "dependentRequired": {"b": ["x"]},
        "if": {"properties": {"a": {"const": 1}}},
        "then": {"required": ["b"]},
        "additionalProperties": {"type": ["null", "boolean"]},
    }
    moved = {to.get(k, k): v for k, v in value.items()} if isinstance(value, dict) else value
    assert compile_schema(renamed(schema, names)).is_valid(moved) == compile_schema(
        schema
    ).is_valid(value)


def test_an_error_of_a_caller_s_own_object_is_raised_as_it_is():
    class Fields(dict):
        def items(self):
            message = "read once"
            raise TypeError(message)

    # A schema that holds nothing wrong leaves the error to the object that raised it.
    with pytest.raises(TypeError, match="read once"):
        renamed({"properties": Fields(a=True)}, {"a": "b"})
