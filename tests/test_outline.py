"""What a schema's text tells of its values, checked against the sets valgebra builds.

`Compiler.outline` reads a schema with no set built, and `oneOf` and `patternProperties` take its
word for which of their schemas share a value. Each claim is held here to the compiled sets: a
pair told apart is proved empty, and a sample told of is a member.
"""

from __future__ import annotations

import itertools
import random
from typing import Any

import pytest
from valgebra import complement, intersection, nothing, union

from valgebra_jsonschema import _valgebra
from valgebra_jsonschema import schema as schema_module
from valgebra_jsonschema.errors import Unsupported
from valgebra_jsonschema.schema import Compiler, Keyword, _Outline, compile_schema, json_key

#: Each sample an outline tells of, by its bit.
_SAMPLES: dict[int, Any] = {
    schema_module._NO_KEY: {},
    schema_module._ONE_ITEM: [{}],
    schema_module._NO_ITEM: [],
    schema_module._NO_TEXT: "",
    schema_module._ZERO: 0,
    schema_module._NULL: None,
    schema_module._TRUE: True,
}
_DEFS: dict[str, Any] = {
    "cat": {"type": "object", "required": ["kind"], "properties": {"kind": {"const": "cat"}}},
    "dog": {"type": "object", "required": ["kind"], "properties": {"kind": {"const": "dog"}}},
    "word": {"type": "string"},
    "tree": {"type": "object", "properties": {"kids": {"items": {"$ref": "#/$defs/tree"}}}},
    "few": {"enum": [1, 2, 3, 5]},
    "ring": {"allOf": [{"$ref": "#/$defs/ring2"}]},
    "ring2": {"anyOf": [{"$ref": "#/$defs/word"}, {"$ref": "#/$defs/tree"}]},
}
#: A key required, and the same key refused.
_NEEDS_A = {"type": "object", "required": ["a"]}
_NO_A = {"type": "object", "additionalProperties": False, "properties": {"b": True}}

#: A key listed and not required.
_EMU = {"type": "object", "properties": {"kind": {"const": "emu"}}}


def _reading(*schemas: object, **options: Any) -> tuple[Compiler, list[_Outline]]:
    compiler = Compiler({"$defs": _DEFS}, **options)
    return compiler, [compiler.outline(schema, compiler.base) for schema in schemas]


def _compiled(schema: object) -> Any:
    return compile_schema({"$defs": _DEFS, "allOf": [schema]})


def _is_empty(*schemas: object) -> bool:
    return intersection(*map(_compiled, schemas)).is_empty()


@pytest.mark.parametrize(
    ("schema", "held"),
    [
        (True, [{}, [{}], [], "", 0, None, True]),
        (False, []),
        ({}, [{}, [{}], [], "", 0, None, True]),
        ({"type": "integer"}, [0]),
        ({"type": ["null", "boolean"]}, [None, True]),
        ({"title": "t", "type": ["string", "array"]}, [[{}], [], ""]),
        ({"pattern": "^a"}, [{}, [{}], [], 0, None, True]),
        ({"type": "string", "pattern": "^a"}, []),
        ({"minLength": 1}, [{}, [{}], [], 0, None, True]),
        ({"minimum": 1}, [{}, [{}], [], "", None, True]),
        ({"exclusiveMaximum": 0}, [{}, [{}], [], "", None, True]),
        ({"multipleOf": 3}, [{}, [{}], [], "", 0, None, True]),
        ({"type": "object", "required": ["a"]}, []),
        ({"type": "object", "required": []}, [{}]),
        ({"type": "object", "minProperties": 1}, []),
        ({"type": "object", "maxProperties": 0}, [{}]),
        ({"type": "array", "minItems": 1}, [[{}]]),
        ({"type": "array", "minItems": 2}, []),
        ({"type": "array", "maxItems": 1}, [[{}], []]),
        ({"type": "array", "maxItems": 0}, [[]]),
        ({"type": "array", "items": {"type": "object"}}, [[{}], []]),
        ({"type": "array", "items": _NEEDS_A}, [[]]),
        ({"type": "array", "items": False}, [[]]),
        ({"type": "array", "prefixItems": [{"type": "string"}]}, [[]]),
        ({"type": "array", "contains": {"type": "string"}}, []),
        ({"const": {}}, []),
        ({"not": {"type": "object"}}, []),
        ({"allOf": [{"type": ["object", "null"]}, {"type": ["null", "string"]}]}, [None]),
        ({"anyOf": [{"type": "null"}, _NEEDS_A]}, [None]),
        ({"oneOf": [{"type": "null"}, {"type": ["string", "null"]}]}, [""]),
        ({"$ref": "#/$defs/cat"}, []),
        ({"$ref": "#/$defs/tree"}, [{}]),
        ({"$ref": "#/$defs/tree", "minProperties": 1}, []),
        ({"$ref": "#/$defs/ring2"}, [{}, ""]),
        # A reference past the ones followed, through `ring` to `word` and `tree`.
        ({"$ref": "#/$defs/ring"}, []),
    ],
)
def test_the_samples_a_text_tells_of_are_the_ones_listed_and_members(schema, held):
    _, [told] = _reading(schema)
    samples = [value for bit, value in _SAMPLES.items() if told.samples & bit]
    assert [json_key(value) for value in samples] == [json_key(value) for value in held]
    assert all(_compiled(schema).is_valid(value) for value in samples)


@pytest.mark.parametrize(
    ("a", "b", "told"),
    [
        # Of two kinds, and of one.
        ({"type": "string"}, {"type": "integer"}, False),
        ({"type": "integer"}, {"type": "number"}, True),
        ({"type": "string"}, {"$ref": "#/$defs/word"}, True),
        # Values listed, a one-word pattern listing its words.
        ({"const": 1}, {"enum": [2, 3]}, False),
        ({"const": 1}, {"enum": [1.0]}, None),
        ({"type": "string", "pattern": "^(left|right)$"}, {"const": "up"}, False),
        ({"type": "string", "pattern": "^left$"}, {"type": "string", "pattern": "^right$"}, False),
        ({"pattern": "^left$"}, {"const": "up"}, None),
        ({"allOf": [{"enum": [1, 2]}, {"enum": [2, 3]}]}, {"enum": [1, 3]}, False),
        ({"allOf": [{"enum": [1, 2]}, {"enum": [2, 3]}]}, {"const": 2}, None),
        ({"allOf": [{"type": "integer"}, {"enum": [2, 3]}]}, {"const": 1}, False),
        ({"anyOf": [{"const": "a"}, {"const": "b"}]}, {"enum": ["c", "d"]}, False),
        ({"enum": ["a", "c"], "oneOf": [{"const": "a"}]}, {"const": "c"}, None),
        ({"type": "string", "anyOf": [{"const": "a"}], "oneOf": [{"const": "b"}]}, True, False),
        ({"anyOf": [{"const": "a"}, {"const": "b"}]}, {"const": "a"}, None),
        ({"allOf": [{"enum": [2, 3]}, {"type": "integer"}]}, {"const": 1}, False),
        # The kinds of every part, and of the branches beside them.
        ({"allOf": [{"type": ["string", "null"]}, {"type": "string"}]}, {"type": "null"}, False),
        ({"type": "string", "anyOf": [{"type": ["string", "null"]}]}, {"type": "null"}, False),
        # A key required whose values are listed apart.
        ({"$ref": "#/$defs/cat"}, {"$ref": "#/$defs/dog"}, False),
        ({"$ref": "#/$defs/cat"}, {"$ref": "#/$defs/cat", "title": "same"}, True),
        # A key one requires and the other refuses.
        (_NEEDS_A, _NO_A, False),
        ({"required": ["a"]}, _NO_A, False),
        # A key that matches a pattern takes its schema, beside its own, and no other.
        (_NEEDS_A, {**_NO_A, "patternProperties": {"^a": True}}, True),
        (_NEEDS_A, {**_NO_A, "patternProperties": {"^b": True}}, False),
        (_NEEDS_A, {"type": "object", "patternProperties": {"^a": False, "^b": True}}, False),
        (
            {**_NEEDS_A, "properties": {"a": {"type": "string"}}},
            {"type": "object", "patternProperties": {"^b": True, "^a": {"type": "integer"}}},
            False,
        ),
        (
            {**_NEEDS_A, "properties": {"a": True}, "patternProperties": {"a$": {"const": 1}}},
            {"type": "object", "patternProperties": {"^a": {"type": "null"}}},
            False,
        ),
        (
            {
                **_NEEDS_A,
                "properties": {"a": {"type": "string"}},
                "patternProperties": {"^b": True},
            },
            {"type": "object", "properties": {"a": {"type": "integer"}}},
            False,
        ),
        # A pattern whose schema is every value leaves the key to the one schema constraining it.
        (
            {**_NEEDS_A, "patternProperties": {"^a": True}},
            {"type": "object", "properties": {"a": {"type": "string", "minLength": 2}}},
            True,
        ),
        # Two patterns the key matches, of two kinds, refuse it in one schema.
        (
            {
                **_NEEDS_A,
                "patternProperties": {"^a": {"type": "null"}, "a$": {"type": "string"}},
            },
            {"type": "object", "minProperties": 1},
            False,
        ),
        (
            {**_NEEDS_A, "patternProperties": {"^a": {"type": "string"}}},
            {"type": "object", "additionalProperties": {"type": "integer"}},
            False,
        ),
        (_NEEDS_A, {"type": "object", "properties": {"a": False}}, False),
        (_NEEDS_A, {**_NO_A, "type": ["object", "null"]}, False),
        ({"required": ["a"]}, {**_NO_A, "type": ["object", "null"]}, True),
        # A key whose two value schemas share none.
        (
            {**_NEEDS_A, "properties": {"a": {"type": "string"}}},
            {"type": "object", "properties": {"a": {"type": "integer"}}},
            False,
        ),
        (
            {**_NEEDS_A, "properties": {"a": {"type": "string"}}},
            {"type": "object", "additionalProperties": {"type": "integer"}},
            False,
        ),
        (
            {**_NEEDS_A, "properties": {"a": {"type": "string", "minLength": 2}}},
            {"type": "object", "properties": {"a": {"type": "string", "maxLength": 1}}},
            None,
        ),
        (
            {**_NEEDS_A, "properties": {"a": {"type": "string"}}},
            {"type": "object", "properties": {"a": {"type": "string", "title": "t"}}},
            True,
        ),
        (
            {**_NEEDS_A, "properties": {"a": {"type": "string", "minLength": 1}}},
            {"type": "object", "properties": {"a": True}},
            True,
        ),
        # One part says nothing of the key, and the two after it part on it.
        (
            {
                "allOf": [
                    {**_NEEDS_A, "patternProperties": {"^b": True}},
                    {"properties": {"a": {"type": "string"}}},
                ]
            },
            {"type": "object", "properties": {"a": {"type": "integer"}}},
            False,
        ),
        # The object of the keys required is in both.
        (_NEEDS_A, {"type": "object"}, True),
        (_NEEDS_A, {"type": "object", "required": ["b"]}, True),
        (_NEEDS_A, {"type": "object", "minProperties": 2}, None),
        ({**_NEEDS_A, "required": ["a", "b"]}, {"type": "object", "maxProperties": 1}, None),
        (_NEEDS_A, {"type": "object", "propertyNames": {"maxLength": 0}}, None),
        # `not` of keys an object of the ones required lacks, or has.
        (_NEEDS_A, {"type": "object", "not": {"required": ["b"]}}, True),
        (_NEEDS_A, {"type": "object", "not": {"required": ["a"]}}, None),
        (_NEEDS_A, {"type": "object", "not": {"type": "null"}}, None),
        (_NEEDS_A, {"type": "object", "not": True}, None),
        # Branches, each read beside the rest.
        (_NO_A, {"type": "object", "anyOf": [_NEEDS_A, {"required": ["c"]}]}, False),
        (_NO_A, {"type": "object", "anyOf": [_NEEDS_A, {"type": "null"}]}, False),
        (_NO_A, {"type": "object", "anyOf": [_NEEDS_A, {"required": ["b"]}]}, True),
        (_NO_A, {"type": "object", "oneOf": [_NEEDS_A, {"enum": [{"b": 1}]}]}, None),
        (
            {"type": "object", "anyOf": [{"$ref": "#/$defs/cat"}]},
            {"type": "object", "oneOf": [{"$ref": "#/$defs/dog"}]},
            False,
        ),
        (_NO_A, {"allOf": [{"type": "object", "anyOf": [_NEEDS_A]}]}, False),
        # Silent: neither samples nor kinds settle a list or a string.
        ({"type": "string", "minLength": 2}, {"type": "string", "maxLength": 1}, None),
        ({"type": "array", "minItems": 2}, {"type": "array", "maxItems": 1}, None),
    ],
)
def test_two_schemas_are_told_to_meet_or_apart_by_their_text(a, b, told):
    for first, second in ((a, b), (b, a)):
        compiler, [one, other] = _reading(first, second)
        assert compiler.meeting(one, other) is told
    if told is not None:
        assert _is_empty(a, b) is not told


def _of(name: object, **beside: Any) -> dict[str, Any]:
    return {"type": "string", "format": name, **beside}


@pytest.mark.parametrize(
    ("a", "b", "asserted", "told"),
    [
        (_of("email"), _of("hostname"), True, False),
        (_of("email"), _of("hostname"), {"email", "hostname"}, False),
        (_of("email", maxLength=9), {"type": "string", "allOf": [_of("ipv6")]}, True, False),
        ({"type": "string", "allOf": [_of("uri"), _of("ipv4")]}, {"type": "string"}, True, False),
        # One that annotates, or is of the integers, confines no string.
        (_of("email", minLength=1), _of("hostname", minLength=1), False, None),
        (_of("email"), _of("hostname"), {"email"}, None),
        (_of("email"), _of({}), {"email"}, None),
        (_of("email"), _of("int64"), True, None),
        # valgebra is asked where two formats share a string, and of one format.
        (_of("uri"), _of("iri"), True, None),
        (_of("email"), _of("email"), True, None),
        (_of("email"), {"type": "string", "pattern": "a"}, True, None),
        # A value of another kind is of every format over strings.
        (
            {"type": ["string", "array"], "format": "email", "minItems": 2},
            {"type": ["string", "array"], "format": "hostname", "minItems": 2},
            True,
            None,
        ),
    ],
)
def test_two_formats_no_string_is_of_tell_their_schemas_apart(a, b, asserted, told):
    for first, second in ((a, b), (b, a)):
        compiler, pair = _reading(first, second, assert_format=asserted)
        assert compiler.meeting(*pair) is told


def test_two_formats_are_asked_of_once_a_process_and_not_by_a_compile():
    schema_module._apart.cache_clear()
    schema = {"oneOf": [_of("hostname"), _of("email")]}
    for _ in range(2):
        compiler = Compiler(schema, assert_format=True)
        held = compiler.compile(schema)
        assert compiler.asked == {}
        assert [held.is_valid(v) for v in ("a.b", "a@b.c", "a b", 1)] == [True, True, False, False]
    assert schema_module._apart.cache_info().misses == 1


def test_the_values_a_schema_lists_for_a_key_are_the_ones_each_part_of_it_lists():
    parts = [
        {**_NEEDS_A, "properties": {"a": {"enum": [1, 2, 3]}}},
        {"minProperties": 1},
        {"properties": {"a": {"enum": [2, 3, 4]}}},
        {"properties": {"a": {"type": "integer"}}},
        {"properties": {"a": {"$ref": "#/$defs/few"}, "b": True}},
    ]
    for order in (parts, parts[::-1]):
        compiler, [told] = _reading({"allOf": order})
        assert compiler.tag(told, "a") == ({"number"}, {json_key(2), json_key(3)})
        assert compiler.tag(told, "a") is compiler.tag(told, "a")
        assert compiler.tag(told, "b") == (schema_module._EVERY_KIND, None)
        assert compiler.tag(told, "c") == (schema_module._EVERY_KIND, None)


def test_many_branches_two_of_which_share_a_tag_are_each_told_by_it():
    # One count over all four finds a tag twice, and a pair of two tags is apart by them alone.
    same = {**_DEFS["cat"], "maxProperties": 1}
    one_of = [_DEFS["cat"], _DEFS["dog"], same, {"type": "object", "required": ["kind"]}]
    compiler, told = _reading(*one_of)
    assert not compiler.apart(told)
    meeting = {(i, j): compiler.meeting(told[i], told[j]) for i in range(4) for j in range(i)}
    assert meeting == {
        (1, 0): False,
        (2, 0): True,
        (2, 1): False,
        (3, 0): True,
        (3, 1): True,
        (3, 2): True,
    }
    s = compile_schema({"oneOf": one_of})
    values = [{"kind": "cat"}, {"kind": "cat", "a": 1}, {"kind": "dog"}, {"kind": "emu"}, {}]
    assert [s.is_valid(value) for value in values] == [False, False, False, True, False]


def test_a_key_every_branch_requires_tells_two_apart_by_the_kinds_of_its_value(monkeypatch):
    # One count over the branches finds no key they all list values for, and keeps the kinds of
    # each, which tell all pairs but the two of strings without reading the two objects.
    def holding(value: object) -> dict[str, Any]:
        return {"type": "object", "required": ["v"], "properties": {"v": value}}

    few, text = {"type": "string", "pattern": "^a"}, {"type": "string", "minLength": 1}
    branches = [holding(v) for v in ({"type": "integer"}, few, text, {"type": ["null", "array"]})]
    compiler, told = _reading(*branches)
    assert not compiler.apart(told)
    read = []
    monkeypatch.setattr(Compiler, "hold", lambda _, pair: read.append(pair))
    pairs = [(i, j) for i in range(4) for j in range(4) if i != j]
    answers = {(i, j): compiler.meeting(told[i], told[j]) for i, j in pairs}
    assert answers == {pair: None if set(pair) == {1, 2} else False for pair in pairs}
    assert read == [(told[1], told[2]), (told[2], told[1])]
    # One no count has read the key of is read whole.
    unread = compiler.outline(holding({"type": "string"}), compiler.base)
    assert compiler.meeting(told[0], unread) is None
    assert read[2:] == [(told[0], unread)]


def test_a_key_s_kinds_are_the_ones_each_part_of_a_schema_gives_it():
    parts = [
        {**_NEEDS_A, "properties": {"a": {"type": ["string", "null", "array"]}}},
        {"properties": {"a": {"type": ["null", "array", "object"]}}},
        {"properties": {"a": {"enum": [None, [], 1]}}},
    ]
    for order in (parts, parts[::-1]):
        compiler, [told] = _reading({"allOf": order})
        listed = {json_key(None), json_key([]), json_key(1)}
        assert compiler.tag(told, "a") == ({"null", "array"}, listed)


def test_a_key_one_schema_constrains_alone_is_guessed_to_have_a_value():
    # No string is shorter than one character and longer: the text reads the key as held, and the
    # `oneOf` keeps a complement it has no need of, which leaves the set as it is.
    empty = {"type": "string", "minLength": 2, "maxLength": 1}
    a = {**_NEEDS_A, "properties": {"a": empty}}
    b = {"type": "object", "required": ["b"]}
    compiler, told = _reading(a, b)
    assert compiler.meeting(*told) is True
    assert _is_empty(a, b)
    assert compile_schema({"oneOf": [a, b]}).is_equivalent(compile_schema(b))


def test_a_reference_is_followed_so_far_and_no_farther():
    # A chain longer than the references an outline follows tells nothing, and one that names
    # itself ends.
    chain = {f"d{i}": {"$ref": f"#/$defs/d{i + 1}"} for i in range(9)} | {"d9": {"type": "null"}}
    loop = {"a": {"$ref": "#/$defs/b"}, "b": {"$ref": "#/$defs/a"}}
    compiler = Compiler({"$defs": {**chain, **loop}})
    last = schema_module._HOPS
    for name, kinds in (
        (f"d{9 - last + 1}", {"null"}),
        (f"d{9 - last}", schema_module._EVERY_KIND),
        ("a", schema_module._EVERY_KIND),
    ):
        assert compiler.outline({"$ref": f"#/$defs/{name}"}, compiler.base).kinds == kinds, name


@pytest.mark.parametrize(
    ("schema", "kinds", "samples"),
    [
        ({"allOf": [{"type": "object"}]}, schema_module._EVERY_KIND, 0),
        ({"anyOf": [{"type": "object"}]}, schema_module._EVERY_KIND, 0),
        ({"oneOf": [{"type": "object"}]}, schema_module._EVERY_KIND, 0),
        ({"title": "t", "$ref": "#/$defs/word"}, schema_module._EVERY_KIND, 0),
        ({"type": "array", "items": {"type": "object"}}, {"array"}, schema_module._NO_ITEM),
    ],
)
def test_a_schema_below_the_references_followed_tells_nothing(schema, kinds, samples):
    compiler = Compiler({"$defs": _DEFS})
    told = compiler.outline(schema, compiler.base, 0)
    assert (told.kinds, told.samples) == (kinds, samples)


@pytest.mark.parametrize(
    ("schema", "kinds", "samples"),
    [
        ({"allOf": [{"allOf": [{"type": "null"}]}]}, {"null"}, None),
        ({"title": "t", "$ref": "#/$defs/hop"}, {"string"}, None),
        (
            {"type": "array", "minItems": 1, "items": {"allOf": [{"type": "object"}]}},
            {"array"},
            schema_module._ONE_ITEM,
        ),
    ],
    ids=["allOf", "$ref", "items"],
)
def test_each_schema_entered_is_one_of_the_references_followed(schema, kinds, samples):
    defs = {**_DEFS, "hop": {"title": "t", "$ref": "#/$defs/word"}}
    read = [Compiler({"$defs": defs}).outline(schema, "", hops) for hops in (1, 2, 3)]
    if samples is None:
        assert [one.kinds for one in read] == [schema_module._EVERY_KIND, kinds, kinds]
    else:
        assert [one.samples for one in read] == [0, samples, samples]


def test_two_schemas_are_read_through_so_many_keys_and_branches_and_no_more():
    def nested(depth: int, leaf: str) -> dict[str, Any]:
        inner = nested(depth - 1, leaf) if depth else {"type": leaf}
        return {**_NEEDS_A, "properties": {"a": inner}}

    for depth, told in ((0, False), (1, False), (2, False), (3, None)):
        compiler, pair = _reading(nested(depth, "string"), nested(depth, "null"))
        assert compiler.hold(pair, 3) is told, depth
    twice = {"type": "object", "anyOf": [{"type": "object", "anyOf": [_NEEDS_A]}]}
    compiler, pair = _reading(_NO_A, twice)
    assert [compiler.hold(pair, hops) for hops in (0, 1, 2)] == [None, None, False]


def test_an_object_of_no_key_is_guessed_where_a_reference_past_the_last_is_left_unread():
    compiler = Compiler({"$defs": _DEFS})
    told = compiler.outline({"type": "object", "$ref": "#/$defs/tree"}, "", 0)
    assert told.samples == 0
    assert compiler.hold([told, told]) is True


def test_the_kinds_of_listed_values_are_every_one_past_a_document_s_types():
    assert schema_module._kinds_of([1, "a", 1.5]) == {"number", "string"}
    assert schema_module._kinds_of([1, (1,)]) == schema_module._EVERY_KIND
    assert _Outline(frozenset()).samples == 0


def test_a_schema_is_refused_before_its_text_is_read():
    compiler = Compiler({})
    with pytest.raises(Unsupported, match="keyword 'required' holds 5"):
        compiler.outline({"type": "object", "required": 5}, "")
    # A type of no name is left for `compile` to refuse.
    assert compiler.outline({"type": "text"}, "") is schema_module._UNREAD
    beside = dict.fromkeys(schema_module._KIND_AND_FORMAT, "s") | {"type": "string"}
    assert compiler.outline(beside, "") is schema_module._OF_KIND["string"]


def test_an_outline_is_kept_for_the_schema_and_its_base():
    schema = {"required": ["a"], "type": "object"}
    compiler = Compiler({"$defs": {"x": schema}})
    assert compiler.outline(schema, "") is compiler.outline(schema, "")
    assert compiler.outline(schema, "") is not compiler.outline(schema, "https://example.test/")


def test_a_branch_s_reference_is_read_under_the_base_the_branch_sets():
    # The branch's `$id` starts a resource, whose own `$defs` its reference names.
    needs = {"o": {"type": "object", "required": ["a"]}}
    branch = {"$id": "https://example.test/in", "$ref": "#/$defs/o", "$defs": needs}
    root = {"$defs": {"o": {"type": "object"}}, "oneOf": [branch, {"type": "null"}]}
    compiler = Compiler(root)
    assert compiler.outline(branch, compiler.base).samples == 0
    relative = {**branch, "$id": "in"}
    compiler = Compiler({"$id": "https://example.test/", "oneOf": [relative, {"type": "null"}]})
    assert compiler.outline(relative, "https://example.test/").samples == 0


def test_a_registered_keyword_tells_of_no_sample_and_admits_no_key_for_certain():
    keyword = Keyword("object", lambda _, __: True)
    a, b = {"type": "object", "x-size": 1}, _NEEDS_A
    compiler, told = _reading(a, b, keywords={"x-size": keyword})
    assert told[0].samples == 0
    assert compiler.meeting(*told) is None


def test_an_asserted_format_tells_of_no_sample():
    _, [annotating] = _reading({"type": "string", "format": "date"})
    _, [asserting] = _reading({"type": "string", "format": "date"}, assert_format=True)
    assert annotating.samples == schema_module._NO_TEXT
    assert asserting.samples == 0


def _text(pattern: str) -> dict[str, Any]:
    return {"type": "string", "pattern": pattern}


@pytest.mark.parametrize(
    ("schemas", "apart"),
    [
        ([{"type": "null"}, {"type": "string"}, {"type": "array"}], True),
        ([{"const": 1}, {"const": 2}, {"enum": [3, 4]}], True),
        ([{"const": 1}, {"const": 2}, {"enum": [3, 1.0]}], False),
        ([{"const": 1}, {"const": 2}, {"type": "integer"}], False),
        ([{"$ref": "#/$defs/cat"}, {"$ref": "#/$defs/dog"}], True),
        ([{"$ref": "#/$defs/cat"}, {"$ref": "#/$defs/cat", "title": "t"}], False),
        ([{"$ref": "#/$defs/cat"}, {**_NEEDS_A, "properties": {"a": {"const": 1}}}], False),
        ([{"$ref": "#/$defs/cat"}, {"type": "object", "required": ["kind"]}], False),
        # A key one of them does not require tells none apart: `{}` may be in that one.
        ([_EMU, {"$ref": "#/$defs/cat"}, {"$ref": "#/$defs/dog"}], False),
        ([{"$ref": "#/$defs/cat"}, _EMU, {"$ref": "#/$defs/dog"}], False),
        ([{"$ref": "#/$defs/cat"}, {"$ref": "#/$defs/dog"}, _EMU], False),
        # Strings are told by the texts their patterns open with.
        ([_text("^a-"), _text("^b-"), _text("^c")], True),
        ([_text("^a-"), _text("^b-"), _text("^a-b")], False),
        ([_text("^a"), _text("^b"), _text("^ab")], False),
        ([_text("^a"), _text("^b"), _text("^c$")], False),
        ([_text("^a"), _text("^b"), _text("c")], False),
        ([_text("^a"), _text("^b"), {"type": "string"}], False),
        # The longest text of several patterns one string matches.
        ([{"allOf": [_text("^a"), _text("^ab")]}, _text("^ac"), _text("^b")], True),
        # A pattern asserts nothing of a number.
        ([{"pattern": "^a"}, {"pattern": "^b"}, {"pattern": "^c"}], False),
    ],
)
def test_schemas_no_two_of_which_meet_are_told_by_one_count(schemas, apart):
    compiler, told = _reading(*schemas)
    assert compiler.apart(told) is apart
    if apart:
        assert all(_is_empty(a, b) for i, a in enumerate(schemas) for b in schemas[:i])


def test_a_one_of_of_many_patterns_asks_valgebra_of_no_pair():
    schema = {"oneOf": [_text(f"^w{at:02}-") for at in range(12)]}
    compiler = Compiler(schema)
    compiled = compiler.compile(schema)
    assert compiler.asked == {}
    assert compiled.is_valid("w07-a")
    assert not compiled.is_valid("w12-a")


def _closed(*names: str, patterns: tuple[str, ...] = (), **beside: Any) -> dict[str, Any]:
    """Return a closed object of the optional keys ``names`` and the ones ``patterns`` match."""
    return {
        "type": "object",
        "additionalProperties": False,
        "properties": {name: {"type": "integer"} for name in names},
        "patternProperties": {pattern: {"type": "string"} for pattern in patterns},
        **beside,
    }


@pytest.mark.parametrize(
    ("branches", "alone"),
    [
        ([_closed("a"), _closed("b")], True),
        ([_closed("a"), _closed("b"), _closed("c", "ab")], True),
        ([_closed(patterns=("^a",)), _closed("b", patterns=("^c$",))], True),
        # One kind beside the objects is each one schema's.
        ([_closed("a"), _closed("b"), {"type": ["string", "null"]}, {"type": "array"}], True),
        ([_closed("a", type=["object", "null"]), _closed("b")], True),
        ([_closed("a"), _closed("b"), {"type": "null"}, {"type": ["null", "string"]}], False),
        ([_closed("a", type=["object", "null"]), _closed("b", type=["object", "null"])], False),
        # Closed by one of the objects a value satisfies, whatever the others say.
        ([{"allOf": [{"properties": {"b": True}}, _closed("a")]}, _closed("b")], True),
        # A key of both, by name, by pattern or by either.
        ([_closed("a", "b"), _closed("b")], False),
        ([_closed("ab"), _closed(patterns=("^a",))], False),
        ([_closed(patterns=("^ab",)), _closed(patterns=("^a",))], False),
        ([_closed(patterns=("a",)), _closed("b")], False),
        # An open object holds any key, and one requiring a key is not `{}`.
        ([{"type": "object"}, _closed("b")], False),
        ([_closed("a", required=["a"]), _closed("b"), _closed("c")], False),
        ([_closed("a"), {"type": "string"}], False),
        ([_closed(), _closed("a")], False),
    ],
)
def test_closed_objects_of_keys_of_their_own_share_the_empty_object_alone(branches, alone):
    compiler, told = _reading(*branches)
    assert compiler.share_no_key(told) is alone
    s = _compiled({"oneOf": branches})
    sets = [_compiled(branch) for branch in branches]
    values = [{}, {"a": 1}, {"b": 1}, {"ab": 1}, {"c": "x"}, {"ab": "x"}, None, "a", [], 1]
    assert [s.is_valid(v) for v in values] == [
        sum(one.is_valid(v) for one in sets) == 1 for v in values
    ]
    if alone:
        empty = compile_schema({"const": {}})
        for i, a in enumerate(sets):
            assert all(intersection(a, b).relation_to(empty) == "subset" for b in sets[:i])


def test_a_one_of_of_closed_objects_writes_each_branch_once():
    branches = [_closed(f"k{i}", patterns=(f"^p{i}-",)) for i in range(6)]
    written = intersection(
        union(*map(compile_schema, branches)), complement(compile_schema({"const": {}}))
    )
    compiler = Compiler({"oneOf": branches})
    assert compiler.compile(compiler.root) == written
    assert compiler.asked == {}


@pytest.mark.parametrize(
    ("branches", "apart"),
    [
        ([{"type": "string"}, {"type": "integer"}], True),
        ([{"type": "number"}, {"type": "integer"}], False),
        ([{"const": 1}, {"enum": [2]}], True),
        ([{"const": 1}, {"enum": [2, 1]}], False),
        ([{"const": 1}, {"type": "string"}], False),
        ([{"const": 1, "type": "integer"}, {"type": "string"}], True),
        ([{"type": ["null"]}, {"type": "string"}], False),
        ([True, {"type": "string"}], False),
    ],
)
def test_branches_of_one_kind_each_or_of_listed_values_are_plainly_apart(branches, apart):
    assert schema_module._plainly_apart(branches) is apart
    if apart:
        assert _is_empty(*branches)


def test_the_text_settles_a_one_of_and_valgebra_is_asked_where_it_is_silent():
    tagged = [
        {
            "type": "object",
            "required": ["t"],
            "properties": {"t": {"const": i}, "v": {"type": "string"}},
        }
        for i in range(6)
    ]
    compiler = Compiler({"oneOf": tagged})
    s = compiler.compile(compiler.root)
    assert compiler.asked == {}
    assert s.is_valid({"t": 3, "v": "x"})
    assert not s.is_valid({"t": 6})
    # Two branches the text alone tells apart, and two it tells meet.
    for other in (_NO_A, {"type": "object", "required": ["b"]}):
        compiler = Compiler({"oneOf": [_NEEDS_A, other]})
        compiler.compile(compiler.root)
        assert compiler.asked == {}
    short, long = {"type": "string", "maxLength": 1}, {"type": "string", "minLength": 2}
    compiler = Compiler({"oneOf": [short, long]})
    assert compiler.compile(compiler.root).is_equivalent(compile_schema({"type": "string"}))
    assert list(compiler.asked.values()) == [False]


def test_a_predicate_is_run_on_no_value_while_a_schema_compiles():
    # The predicate reads the definition the `oneOf` stands in: run, it compiles it again.
    branch = {"type": "array", "contains": {"$ref": "#/$defs/t"}, "maxContains": 1}
    defs = {"t": {"oneOf": [branch, {"type": ["array", "object"]}]}}
    s = compile_schema({"$defs": defs, "$ref": "#/$defs/t"})
    assert [s.is_valid(v) for v in ({}, [], [{}], [[], []], None)] == [
        True,
        True,
        False,
        True,
        False,
    ]


_KEYS = ("a", "b", "kind")
_ANY_LEAF: list[Any] = [
    True,
    False,
    {"type": "string"},
    {"type": "integer"},
    {"type": ["null", "object"]},
    {"const": "cat"},
    {"enum": ["dog", 1]},
    {"type": "string", "pattern": "^(cat|dog)$"},
    {"type": "string", "minLength": 1},
    {"minimum": 1},
    {"$ref": "#/$defs/cat"},
    {"$ref": "#/$defs/tree"},
    {"type": "object", "additionalProperties": False, "properties": {"a": True}},
    {"type": "object", "additionalProperties": False, "patternProperties": {"^k": True}},
]


def _drawn(rng: random.Random, depth: int) -> Any:
    """Return a schema of the keywords an outline reads, ``depth`` levels deep at most."""
    if not depth or rng.random() < 0.2:
        return rng.choice(_ANY_LEAF)

    def below() -> Any:
        return _drawn(rng, depth - 1)

    def keys() -> list[str]:
        return rng.sample(_KEYS, rng.randint(1, 2))

    out: dict[str, Any] = {}
    if rng.random() < 0.7:
        out["type"] = rng.choice(["object", "object", "array", ["object", "null"]])
    for keyword, value in (
        ("properties", lambda: {key: below() for key in keys()}),
        ("required", keys),
        ("additionalProperties", below),
        ("patternProperties", lambda: {"^a": below()}),
        ("minProperties", lambda: rng.randint(0, 2)),
        ("maxProperties", lambda: rng.randint(0, 2)),
        ("propertyNames", lambda: {"enum": keys()}),
        ("not", lambda: rng.choice([{"required": keys()}, below()])),
        ("items", below),
        ("minItems", lambda: rng.randint(0, 2)),
        ("maxItems", lambda: rng.randint(0, 2)),
        ("contains", below),
        ("allOf", lambda: [below()]),
        ("anyOf", lambda: [below(), below()]),
        ("oneOf", lambda: [below(), below()]),
        ("$ref", lambda: rng.choice(["#/$defs/cat", "#/$defs/ring"])),
    ):
        if rng.random() < (0.45 if keyword in ("properties", "required") else 0.12):
            out[keyword] = value()
    return out


_VALUES: list[Any] = [
    *_SAMPLES.values(),
    *("cat", "dog", "a", 1, 2, -1, 1.5, False),
    *({"a": 1}, {"b": "cat"}, {"kind": "cat"}, {"kind": "dog"}, {"kind": "cat", "a": {}}),
    *({"a": None, "b": 1}, {"kids": []}, ["cat"], [1, {}], [None, None]),
]


@pytest.mark.parametrize("seed", range(8))
def test_what_a_text_tells_of_schemas_drawn_at_random_holds_of_their_sets(seed):
    rng = random.Random(seed)
    apart = 0
    for _ in range(60):
        a, b = _drawn(rng, 2), _drawn(rng, 2)
        compiler, told = _reading(a, b)
        sets = [_compiled(a), _compiled(b)]
        for schema, one, s in zip((a, b), told, sets, strict=True):
            for bit, value in _SAMPLES.items():
                assert not one.samples & bit or s.is_valid(value), (schema, value)
            for value in filter(s.is_valid, _VALUES):
                assert schema_module._KIND_OF[type(value)] in one.kinds, (schema, value)
                assert one.listed is None or json_key(value) in one.listed, (schema, value)
        if compiler.meeting(*told) is False:
            # valgebra proves nearly every one, and is left undecided on a few.
            met = intersection(*sets)
            assert met.relation_to(nothing) != "not_subset", (a, b)
            assert not any(map(met.is_valid, _VALUES)), (a, b)
            apart += met.is_empty()
    assert apart > 10


@pytest.mark.parametrize("seed", range(4))
def test_a_one_of_is_one_set_whether_or_not_its_text_is_read(monkeypatch, seed):
    rng = random.Random(100 + seed)
    roots = [
        {"$defs": _DEFS, "oneOf": [_drawn(rng, 2) for _ in range(rng.randint(1, 5))]}
        for _ in range(60)
    ]
    read = [compile_schema(root) for root in roots]
    monkeypatch.setattr(Compiler, "meeting", lambda *_: None)
    monkeypatch.setattr(Compiler, "apart", lambda *_: False)
    monkeypatch.setattr(Compiler, "share_no_key", lambda *_: False)
    monkeypatch.setattr(schema_module, "_plainly_apart", lambda _: False)
    for root, one in zip(roots, read, strict=True):
        asked = compile_schema(root)
        assert [one.is_valid(v) for v in _VALUES] == [asked.is_valid(v) for v in _VALUES], root
        assert "not_subset" not in (one.relation_to(asked), asked.relation_to(one)), root


def _drawn_list(rng: random.Random) -> dict[str, Any]:
    """Return a schema of lists, by keywords a question is left undecided on and lists of values."""
    asks: dict[str, Any] = {
        "type": "array",
        "uniqueItems": True,
        "minItems": rng.randint(0, 3),
        "maxItems": rng.randint(0, 3),
        "contains": rng.choice([{"type": "integer"}, {"const": "a"}]),
        "items": rng.choice([{"type": "integer"}, {"enum": [1, "a"]}]),
        "enum": rng.sample([[1, 1], [1, "a"], [], [1], "a"], rng.randint(1, 3)),
    }
    return {keyword: asks[keyword] for keyword in rng.sample([*asks], rng.randint(1, 3))}


@pytest.mark.parametrize("seed", range(4))
def test_a_one_of_is_one_set_however_many_questions_it_may_ask(monkeypatch, seed):
    """A complement that is kept changes no verdict, nor does a listed value that answers."""
    rng = random.Random(200 + seed)
    unique = {"type": "array", "uniqueItems": True}
    roots = [
        {
            "properties": {
                f"p{at}": {"oneOf": [{**_drawn_list(rng), **unique}, _drawn_list(rng)]}
                for at in range(60)
            }
        }
        for _ in range(6)
    ]
    values = [[*items] for size in range(4) for items in itertools.product((1, "a"), repeat=size)]
    sets, undecided = [], []
    for most in (0, 4, 1000):
        monkeypatch.setattr(_valgebra, "_UNDECIDED", most)
        compilers = [Compiler(root) for root in roots]
        sets.append([one.compile(root) for one, root in zip(compilers, roots, strict=True)])
        undecided.append(max(one.asked.undecided for one in compilers))
    assert undecided[0] == 0
    assert undecided[1] == 4 < undecided[2]
    for root, *read in zip(roots, *sets, strict=True):
        for key, one_of in root["properties"].items():
            branches = [compile_schema(branch) for branch in one_of["oneOf"]]
            for value in (*values, "a", 1):
                once = sum(branch.is_valid(value) for branch in branches) == 1
                assert [one.is_valid({key: value}) for one in read] == [once] * 3, (one_of, value)
