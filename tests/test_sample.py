"""The values drawn from a schema: each one the compiled set admits, and enough of them."""

import hashlib
import json
import random
from collections.abc import Collection
from typing import Any

import pytest

from valgebra_jsonschema import INTEGER_FORMATS, Unsupported, compile_schema
from valgebra_jsonschema import sample as sample_module
from valgebra_jsonschema.formats import DRAWN
from valgebra_jsonschema.sample import Sampler

TAG = {"enum": ["a", "b"]}


def _drawn(schema: object, tries: int = 40) -> list[Any]:
    return Sampler(schema, random.Random(0)).draw(schema, tries)


def _first_tries(schema: object, seeds: int = 20) -> list[Any]:
    # One try a seed: a seed adds its value only where the first proposal is admitted, so a
    # proposal outside the set shortens the list where a draw of many tries would not show it.
    return [v for n in range(seeds) for v in Sampler(schema, random.Random(n)).draw(schema, 1)]


def test_an_all_of_is_drawn_as_the_conjunction_of_its_members():
    # The member narrows the items of a property the outer schema declares, beside a required
    # one it does not mention: both survive the merge.
    schema = {
        "type": "object",
        "required": ["n", "rs"],
        "properties": {"n": {"enum": [1, 2]}, "rs": {"type": "array", "items": {"type": "string"}}},
        "allOf": [{"properties": {"rs": {"items": TAG}}}],
    }
    drawn = _drawn(schema, 200)
    assert len(drawn) >= 20
    assert all(set(value) == {"n", "rs"} for value in drawn)


def test_a_branch_is_drawn_with_the_keywords_beside_it():
    schema = {
        "type": "object",
        "properties": {"a": {"type": "integer"}, "b": {"type": "string"}},
        "anyOf": [{"required": ["a"]}, {"required": ["b"]}],
    }
    assert len(_drawn(schema)) >= 10


def test_a_reference_is_drawn_with_the_keywords_beside_it():
    schema = {"$defs": {"L": {"type": "array", "items": TAG}}, "$ref": "#/$defs/L", "minItems": 4}
    drawn = _drawn(schema)
    assert len(drawn) >= 5
    assert all(len(value) >= 4 for value in drawn)


def test_a_required_key_no_property_names_takes_the_additional_schema():
    schema = {"type": "object", "required": ["x"], "additionalProperties": {"type": "integer"}}
    assert len(_drawn(schema)) >= 10


@pytest.mark.parametrize(
    "pattern", [r"^([A-Z]{2}|\?)$", r"^(?:ab|cd)+x?$", r"^v[0-9]+(\.[0-9]+){2}$", r"^a.c$"]
)
def test_a_pattern_with_groups_and_alternatives_is_drawn_inside_it(pattern):
    drawn = _drawn({"type": "string", "pattern": pattern})
    assert len(drawn) >= 4
    assert all(compile_schema({"pattern": pattern}).is_valid(value) for value in drawn)


def test_a_pattern_the_generator_does_not_read_is_still_judged_by_membership():
    # A lookahead is left to the fallback text; whatever is drawn, the set admits it.
    schema = {"type": "string", "pattern": "^(?=a)a+$"}
    assert all(compile_schema(schema).is_valid(value) for value in _drawn(schema))


def test_types_and_bounds_two_members_both_write_meet():
    # The kinds both admit, an integer being a number, and the tighter of each bound.
    schema = {
        "allOf": [
            {"type": ["integer", "string"], "minimum": 100},
            {"type": "number", "minimum": 0, "maximum": 105},
        ]
    }
    drawn = _drawn(schema)
    assert len(drawn) >= 5
    assert all(isinstance(value, int) and 100 <= value <= 105 for value in drawn)


def test_a_schema_of_true_draws_a_value_of_each_kind():
    # An array's `items` defaults to `true`, so each element is any JSON value.
    drawn = _drawn({"type": "array", "minItems": 1, "maxItems": 1})
    assert sorted(type(value).__name__ for (value,) in drawn) == [
        "NoneType",
        "bool",
        "dict",
        "float",
        "int",
        "list",
        "str",
    ]


def test_a_constant_null_and_boolean_draw_their_values():
    assert _drawn({"const": {"a": [1]}}) == [{"a": [1]}]
    assert _drawn({"type": "null"}) == [None]
    assert sorted(_drawn({"type": "boolean"})) == [False, True]


def test_members_naming_no_kind_in_common_draw_nothing():
    assert _drawn({"allOf": [{"type": "string"}, {"type": "integer"}]}) == []


def test_a_kind_no_schema_names_proposes_null():
    # The compiler refuses a `type` naming any kind but JSON's seven, so no schema it reads
    # reaches this arm, and the call names one directly.
    assert Sampler(True, random.Random(0))._value({"type": "any"}, 4) is None


def test_an_exclusive_bound_is_drawn_inside_it():
    first = _first_tries({"type": "integer", "exclusiveMinimum": 0, "exclusiveMaximum": 3})
    assert len(first) == 20
    assert set(first) == {1, 2}
    assert sorted(_drawn({"type": "number", "exclusiveMinimum": 0, "exclusiveMaximum": 2})) == [
        1,
        1.5,
    ]


def test_an_integral_step_draws_its_multiples():
    schema = {"type": "integer", "multipleOf": 7, "minimum": 0, "maximum": 30}
    first = _first_tries(schema)
    assert len(first) == 20
    assert set(first) <= {0, 7, 14, 21, 28}
    assert sorted(_drawn(schema)) == [0, 7, 14, 21, 28]


def test_a_number_is_drawn_integral_and_not():
    assert sorted(_drawn({"type": "number", "minimum": 2, "maximum": 2.5})) == [2, 2.5]
    # Past the float range an integer has no non-integral neighbor, and is drawn alone.
    assert _drawn({"type": "number", "minimum": 2**1100}) == [2**1100]


def test_an_infinite_bound_draws_from_the_default_range():
    # JSON's `-1e400` reads as an infinite float, which no integer is drawn from.
    schema = json.loads('{"type": "integer", "minimum": -1e400, "maximum": 3}')
    drawn = _drawn(schema)
    assert len(drawn) >= 20
    assert all(isinstance(value, int) and -1000 <= value <= 3 for value in drawn)


def test_a_value_longer_than_the_sampler_builds_is_not_drawn():
    # Deciding a cell needs no string of thousands of characters nor a list of dozens.
    assert _drawn({"type": "string", "minLength": 5000}) == []
    assert _drawn({"type": "array", "minItems": 17}) == []


def test_a_conjunction_with_false_draws_nothing():
    assert _drawn({"type": "null", "allOf": [False]}) == []


@pytest.mark.parametrize(
    "schema",
    [
        {"$defs": {"T": True}, "$ref": "#/$defs/T", "type": "null"},
        {"type": "null", "allOf": [True]},
    ],
    ids=["reference", "member"],
)
def test_a_conjunct_of_true_leaves_the_keywords_beside_it(schema):
    assert _first_tries(schema) == [None] * 20


def test_a_reference_the_root_does_not_resolve_proposes_null():
    # The sampler resolves a reference from the document's root, where `#/$defs/B` under the
    # nested `$id` names nothing: the draw proposes null rather than stopping.
    nested = {"$id": "http://example.com/a", "$defs": {"B": {"type": "null"}}, "$ref": "#/$defs/B"}
    schema = {"$defs": {"A": nested}, "$ref": "#/$defs/A"}
    assert _drawn(schema) == [None]


def test_a_keyword_two_members_write_keeps_the_first():
    schema = {"type": "string", "pattern": "^ab$", "allOf": [{"pattern": "^a"}]}
    assert _drawn(schema) == ["ab"]


def test_the_required_keys_of_two_members_unite():
    schema = {
        "type": "object",
        "additionalProperties": {"type": "null"},
        "allOf": [{"required": ["a"]}, {"required": ["b"]}],
    }
    assert _drawn(schema) == [{"a": None, "b": None}]


def test_two_members_enums_keep_the_values_both_list():
    # JSON's equality: `true` is not `1`, and `2.0` is `2`.
    schema = {"allOf": [{"enum": [1, True, "x", 2]}, {"enum": [True, 2.0, "y"]}]}
    first = _first_tries(schema)
    assert len(first) == 20
    assert set(first) == {True, 2}
    assert not any(value == 1 and value is not True for value in first)


def test_two_members_all_ofs_are_both_drawn_under():
    schema = {
        "type": "object",
        "additionalProperties": {"type": "null"},
        "allOf": [{"allOf": [{"required": ["a"]}]}, {"allOf": [{"required": ["b"]}]}],
    }
    assert _drawn(schema) == [{"a": None, "b": None}]


def test_a_property_only_a_member_declares_is_drawn_under_its_schema():
    schema = {
        "type": "object",
        "required": ["a", "b"],
        "properties": {"a": {"const": 1}},
        "allOf": [{"properties": {"b": {"const": 2}}}],
    }
    assert _drawn(schema) == [{"a": 1, "b": 2}]


def test_two_types_naming_no_number_meet_in_the_kinds_both_name():
    schema = {"allOf": [{"type": ["string", "null"]}, {"type": ["null", "boolean"]}]}
    assert _first_tries(schema) == [None] * 20


@pytest.mark.parametrize(
    ("first", "second", "met"),
    [
        (["integer", "number"], "string", []),
        (["integer", "number", "null"], ["string", "null"], ["null"]),
        ("integer", "number", ["integer"]),
        ("number", ["integer", "string"], ["integer"]),
        (["integer", "number"], ["number"], ["integer", "number"]),
    ],
)
def test_two_types_meet_on_an_integer_only_where_one_names_it_and_the_other_a_number(
    first, second, met
):
    # One side naming both an integer and a number gives the other no integer.
    assert sample_module._kinds(first, second) == met


def test_a_conjunction_of_types_sharing_only_null_draws_null_on_its_first_try():
    schema = {"allOf": [{"type": ["integer", "number", "null"]}, {"type": ["string", "null"]}]}
    assert _first_tries(schema) == [None] * 20


def test_a_bound_that_is_no_number_leaves_the_first():
    # The compiler refuses a bound that is no number, so no schema it reads reaches this arm,
    # and the call names one directly.
    assert sample_module._met("minimum", 1, "x") == 1


def test_a_flat_pattern_draws_its_literals_classes_and_escapes():
    pattern = r"^[a-c][\d_][^a-zA-Z0-9]\d{2}$"
    schema = {"type": "string", "pattern": pattern}
    first = _first_tries(schema)
    assert len(first) == 20
    assert all(len(value) == 5 for value in first)
    assert all(compile_schema({"pattern": pattern}).is_valid(value) for value in _drawn(schema))


def test_a_flat_pattern_with_an_unclosed_class_is_not_read():
    # ECMA-262 refuses an unclosed class, and the compiler with it, so no pattern a drawn
    # schema holds reaches this arm, and the call names one directly.
    assert sample_module._flat_pattern("a[b", random.Random(0)) is None


def test_a_lazy_count_draws_as_the_greedy_one():
    pattern = "^(?:ab)+?c$"
    drawn = _drawn({"type": "string", "pattern": pattern})
    assert sorted(drawn) == ["ababababc", "abababc", "ababc", "abc"]


@pytest.mark.parametrize("pattern", ["^x{0}$", "^(?:x{0}|x{0})$"])
def test_the_empty_string_a_pattern_draws_is_drawn_as_it_is(pattern):
    # Read flat, and by the group reader: "" matches, and a text drawn in its place would not.
    assert _drawn({"type": "string", "minLength": 0, "pattern": pattern}, tries=1) == [""]


def _of_formats(schema: object, *, asserted: bool | Collection[str] = True) -> list[Any]:
    # One try a seed, each the first the sampler proposes.
    samplers = [Sampler(schema, random.Random(n), assert_format=asserted) for n in range(20)]
    return [v for sampler in samplers for v in sampler.draw(schema, 1)]


@pytest.mark.parametrize("name", [*DRAWN, *INTEGER_FORMATS])
def test_a_format_that_asserts_is_drawn_on_the_first_try(name):
    # An integer format is drawn whole from a `number` too, and inside its own range.
    kind = "number" if name in INTEGER_FORMATS else "string"
    assert len(_of_formats({"type": kind, "format": name})) == 20


@pytest.mark.parametrize(
    "beside",
    [
        # Drawn from the pattern: no scheme a URI's own draw writes is this one.
        {"format": "uri", "pattern": "^mailto:"},
        # Drawn from the format: the pattern's own draw is "Z", no date and no time.
        {"format": "date-time", "pattern": "Z$"},
        {"format": "email", "minLength": 9, "maxLength": 14},
        {"format": "hostname", "pattern": "[.]", "maxLength": 8},
    ],
)
def test_a_format_is_drawn_with_the_pattern_or_the_length_beside_it(beside):
    schema = {"type": "string", **beside}
    drawn = Sampler(schema, random.Random(0), assert_format=True).draw(schema)
    assert drawn
    holds = compile_schema(schema, assert_format=True)
    assert all(holds.is_valid(value) for value in drawn)


def test_an_integer_format_is_drawn_inside_the_bounds_beside_it():
    drawn = _of_formats({"type": "integer", "format": "uint8", "minimum": 250})
    assert len(drawn) == 20
    assert set(drawn) <= set(range(250, 256))
    assert set(_of_formats({"type": "integer", "format": "int8", "maximum": -127})) == {-128, -127}


def test_a_format_that_annotates_is_not_drawn_as_one():
    uuid, byte = {"type": "string", "format": "uuid"}, {"type": "integer", "format": "uint8"}
    is_uuid = compile_schema(uuid, assert_format=True).is_valid
    assert not any(is_uuid(value) for value in _of_formats(uuid, asserted=False))
    assert not any(is_uuid(value) for value in _drawn(uuid))
    # Given names, those assert and any other annotates.
    assert len(_of_formats(uuid, asserted={"uuid"})) == 20
    assert not any(is_uuid(value) for value in _of_formats(uuid, asserted=INTEGER_FORMATS))
    assert all(0 <= value < 256 for value in _of_formats(byte, asserted=INTEGER_FORMATS))
    assert not all(0 <= value < 256 for value in _of_formats(byte, asserted=False))


def test_a_format_of_another_kind_or_not_read_leaves_the_draw():
    # An integer format admits any string, and one this package reads nowhere annotates.
    assert _of_formats({"type": "string", "format": "int64"})
    for name in ("idn-email", ["uuid"]):
        assert _of_formats({"type": "string", "format": name}, asserted=False)
    assert _of_formats({"type": "integer", "format": "uuid"})


def test_a_format_asserts_wherever_the_schema_holds_it():
    link = {"$defs": {"L": {"format": "uri"}}, "$ref": "#/$defs/L", "type": "string"}
    schema = {
        "type": "object",
        "required": ["at", "links"],
        "properties": {
            "at": {"allOf": [{"type": "string"}, {"format": "date-time"}]},
            "links": {"type": "array", "items": {"$ref": "#/$defs/L"}, "minItems": 2},
        },
        "$defs": {"L": {"type": "string", "format": "uri"}},
    }
    assert len(_of_formats(link)) == len(_of_formats(schema)) == 20


def test_a_word_boundary_in_a_group_is_read_as_nothing():
    assert _drawn({"type": "string", "pattern": r"^(?:\bfoo\b)$"}) == ["foo"]


def test_a_pattern_s_string_is_no_longer_than_the_sampler_builds():
    # The optional run of `b` is cut at the 4096th character, which the pattern still admits.
    pattern = "^(?:a{3000})(?:b{3000})?"
    drawn = _drawn({"type": "string", "pattern": pattern})
    assert sorted({len(value) for value in drawn}) == [3000, 4096]
    assert all(compile_schema({"pattern": pattern}).is_valid(value) for value in drawn)


@pytest.mark.parametrize(
    "pattern",
    [r"^(.)\x41?$", r"^(?=.)\w$", r"^(.)\p{L}?$", r"^(.)\cA?$"],
    ids=["hex-escape", "lookahead", "property-escape", "control-escape"],
)
def test_a_pattern_the_group_reader_leaves_is_drawn_as_the_fallback_text(pattern):
    # Each pattern holds a construct the group reader does not read, so the text drawn under
    # the length bounds stands, and one character of it is what the pattern admits.
    schema = {"type": "string", "minLength": 1, "maxLength": 1, "pattern": pattern}
    drawn = _drawn(schema)
    assert len(drawn) >= 20
    assert all(compile_schema(schema).is_valid(value) for value in drawn)


@pytest.mark.parametrize(
    "pattern",
    ["a)(b", "(a|b", "(a|[b", "(*)"],
    ids=["unmatched-close", "unclosed-group", "unclosed-class", "count-alone"],
)
def test_a_pattern_no_regular_expression_spells_leaves_the_group_reader(pattern):
    # The compiler refuses each before a sampler is asked to draw under it, so no schema
    # reaches these guards, and the call names the reader directly.
    with pytest.raises(Unsupported):
        compile_schema({"pattern": pattern})
    assert sample_module._from_pattern(pattern, random.Random(0)) is None


def test_a_word_boundary_is_read_as_nothing_in_a_pattern_of_literals():
    # A flat pattern holding `\b` is the group reader's, which draws no character for it.
    assert _first_tries({"type": "string", "pattern": r"\bfoo\b"}) == ["foo"] * 20
    assert _first_tries({"type": "string", "pattern": r"^a\Bb$"}) == ["ab"] * 20


@pytest.mark.parametrize("pattern", [r"^[\]]$", r"^(x|[\]])$"], ids=["flat", "grouped"])
def test_a_class_closes_at_its_first_bracket_no_backslash_escapes(pattern):
    # `[\]]` holds one character, `]`: neither reader ends the class at the escaped bracket.
    drawn = _first_tries({"type": "string", "pattern": pattern})
    assert "]" in drawn
    assert set(drawn) <= {"]", "x"}


def test_a_class_s_end_is_read_past_its_escapes_and_an_empty_class_ends_at_once():
    assert sample_module._class_end(r"[\]a]b", 0) == 4
    assert sample_module._class_end("[]a]", 0) == 1
    assert sample_module._class_end(r"x[a\]", 1) == -1


# A pattern reader only proposes, and membership rejects a misread proposal, so a draw never
# shows a misreading: each reader is asked directly what it reads.


@pytest.mark.parametrize(
    ("pattern", "read"),
    [("^abc$", "abc"), ("^X-1$", "X-1"), (r"^a\.b$", "a.b"), (r"^\(\)$", "()")],
    ids=["letters", "capital", "escaped-dot", "escaped-parentheses"],
)
def test_a_flat_pattern_draws_each_literal_and_escaped_character_as_written(pattern, read):
    # A pattern the flat reader gives up on falls to the group reader, which draws the same
    # string, so only the flat reader's own result shows that it read the pattern.
    assert sample_module._flat_pattern(pattern, random.Random(0)) == read


def test_a_class_escape_ending_a_flat_pattern_draws_from_its_class():
    assert sample_module._flat_pattern(r"^\d$", random.Random(0)) in set("0123456789")


def test_a_backslash_ending_a_flat_pattern_is_drawn_as_itself():
    # ECMA-262 refuses a trailing backslash, and the compiler with it, so no pattern a drawn
    # schema holds reaches this arm, and the call names the reader directly: the backslash
    # escapes nothing past the pattern's end, which the reader does not read past.
    assert sample_module._flat_pattern("a\\", random.Random(0)) == "a\\"


def test_an_open_ended_count_in_a_flat_pattern_sometimes_runs_long():
    # A long run serves a cell a length bound elsewhere carves out; seeds 1 and 14 draw 130
    # characters and seed 18 draws 210.
    drawn = [sample_module._flat_pattern("^a+$", random.Random(n)) for n in range(20)]
    assert sorted({len(value) for value in drawn if value is not None}) == [1, 2, 3, 4, 130, 210]
    assert all(value is not None and set(value) == {"a"} for value in drawn)


@pytest.mark.parametrize(
    ("pattern", "i", "atom", "end"),
    [
        ("X", 0, "X", 1),
        (r"\d", 0, "0123456789", 2),
        (r"a\.", 1, ".", 3),
        ("[xy]", 0, "xy", 4),
        ("z[xy]", 1, "xy", 5),
        ("(?:a)(b)", 5, [[("b", 1, 1)]], 8),
    ],
    ids=["literal", "class-escape", "escaped-dot", "class", "class-after-a-literal", "group"],
)
def test_an_atom_is_the_characters_it_draws_one_of_and_ends_past_itself(pattern, i, atom, end):
    # The last case is a capturing group after a non-capturing one: only the group at `i`
    # decides whether it is a lookaround.
    assert sample_module._atom(pattern, i) == (atom, end)


@pytest.mark.parametrize(
    ("pattern", "i"),
    [("a\\", 1), (r"\P{L}", 0)],
    ids=["trailing-backslash", "negated-property-escape"],
)
def test_an_atom_the_group_reader_does_not_read_is_refused(pattern, i):
    # ECMA-262 refuses a trailing backslash, and the compiler with it, so no schema reaches
    # that case, and the call names the reader directly; the reader builds no property's
    # characters, negated or not.
    with pytest.raises(sample_module._UnreadError):
        sample_module._atom(pattern, i)


#: The document the recorded stream's references resolve in.
STREAM_ROOT = {
    "$defs": {
        "digit": {"type": "integer", "minimum": 0, "maximum": 9},
        "deep": {"type": "array", "items": {"$ref": "#/$defs/deep"}},
    }
}
#: A schema for each reading a draw makes: a reference beside a keyword and one that recurses,
#: a constant, an enum, a branch, a conjunction, each kind and its bounds, a pattern of each
#: shape the generator reads, and the containers at their defaults and their depth.
STREAM: list[object] = [
    True,
    {"$ref": "#/$defs/digit", "maximum": 5},
    {"$ref": "#/$defs/deep"},
    {"const": {"a": 1}},
    {"enum": ["x", 2, None]},
    {
        "anyOf": [
            {"type": "integer", "minimum": 0, "maximum": 3},
            {"type": "string", "maxLength": 2},
        ],
        "minimum": 1,
    },
    {"oneOf": [{"const": 1}, {"const": "b"}]},
    {"allOf": [{"type": "integer", "minimum": 0}, {"maximum": 4}, {"minimum": 2}]},
    {},
    {
        "properties": {"p": {"type": "integer", "minimum": 0, "maximum": 3}},
        "items": {"type": "null"},
    },
    {"items": {"type": "null"}, "maxItems": 2},
    {"type": ["null", "boolean"]},
    {"type": "boolean"},
    {"type": "integer", "exclusiveMinimum": 10, "exclusiveMaximum": 20, "multipleOf": 3},
    {"type": "number", "minimum": 5000, "maximum": 5003},
    {"type": "number", "minimum": 2**1023, "maximum": 2**1023},
    {"type": "number"},
    {"type": "string"},
    {"type": "string", "minLength": 2, "maxLength": 4},
    {"type": "string", "minLength": 3},
    {"type": "string", "pattern": "^[a-c]{2}x\\d+$"},
    {"type": "string", "pattern": "^(ab|c)+(?:d|e)?$"},
    {"type": "string", "pattern": "[^a-y]\\w*z"},
    {"type": "string", "pattern": "a{2,}b{1,3}c{2}"},
    {"type": "string", "pattern": "^[\\]\\-x]+$"},
    {"type": "string", "pattern": "^x*y?z+$"},
    {"type": "string", "pattern": "^(x{2,}|y{1,2})z{3}$"},
    {
        "type": "array",
        "prefixItems": [{"const": 1}, {"type": "string", "maxLength": 1}],
        "items": {"type": "boolean"},
        "maxItems": 4,
    },
    {"type": "array"},
    {
        "type": "array",
        "items": {"type": "array", "items": {"type": "array", "items": {"type": "array"}}},
    },
    {
        "type": "object",
        "properties": {
            "a": {"type": "integer", "minimum": 0, "maximum": 9},
            "b": {"type": "string", "maxLength": 2},
        },
    },
    {
        "type": "object",
        "required": ["a", "z"],
        "properties": {"a": {"type": "boolean"}},
        "additionalProperties": {"type": "integer", "minimum": 0, "maximum": 2},
    },
    {
        "type": "object",
        "required": ["k"],
        "additionalProperties": {
            "type": "object",
            "required": ["k"],
            "additionalProperties": {"type": "array", "maxItems": 2},
        },
    },
    {
        "allOf": [
            {
                "type": "object",
                "required": ["a"],
                "properties": {"a": {"type": "integer", "minimum": 0}},
            },
            {"properties": {"a": {"maximum": 3}, "b": {"const": 1}}, "required": ["b"]},
        ]
    },
    {
        "allOf": [
            {"type": ["integer", "string"], "maxLength": 3, "minimum": 1},
            {"type": "number", "maximum": 6},
        ]
    },
    {"allOf": [{"enum": [1, 2, 3, "a"]}, {"enum": [3, "a", 4]}]},
    {"allOf": [{"allOf": [{"minimum": 1}]}, {"allOf": [{"maximum": 2}]}, {"type": "integer"}]},
    {
        "type": "array",
        "items": {"type": "array", "items": {"type": "array", "items": {"$ref": "#/$defs/digit"}}},
    },
    {
        "type": "array",
        "items": {
            "type": "array",
            "items": {"type": "array", "items": {"type": "array", "items": {"type": "array"}}},
        },
    },
    {
        "type": "object",
        "properties": {
            "a": {
                "type": "object",
                "properties": {
                    "a": {
                        "type": "object",
                        "properties": {
                            "a": {
                                "type": "object",
                                "properties": {
                                    "a": {
                                        "type": "object",
                                        "properties": {"a": {"type": "integer"}},
                                    }
                                },
                            }
                        },
                    }
                },
            }
        },
    },
    {
        "type": "object",
        "required": ["k"],
        "additionalProperties": {
            "type": "object",
            "required": ["k"],
            "additionalProperties": {
                "type": "object",
                "required": ["k"],
                "additionalProperties": {
                    "type": "object",
                    "required": ["k"],
                    "additionalProperties": {"type": "array"},
                },
            },
        },
    },
    {"allOf": [{"type": "integer"}, False]},
    {
        "allOf": [
            {"type": "array", "items": {"type": "integer", "minimum": 0}, "maxItems": 3},
            {"items": {"maximum": 3}},
        ]
    },
    {"allOf": [{"const": {"a": 1}}, {"const": {"a": 1}}]},
    {
        "allOf": [
            {"type": "array", "prefixItems": [{"const": 1}], "maxItems": 2},
            {"prefixItems": [{"const": 2}]},
        ]
    },
    {"type": "string", "pattern": "^(aX|b)+$"},
    {"type": "string", "pattern": "^[^-a]x$"},
    {"type": "string", "pattern": "^a[]?b$"},
    {"type": "string", "pattern": "^[^a-zA-Z0-9_.@!~+-]?x$"},
    {"type": "string", "pattern": "^aXb$"},
]
#: The first twelve hexadecimal digits of the SHA-256 of each schema's draws, `repr` written.
RECORDED = [
    "6fff4a1955b1",
    "0f9af7ee7905",
    "4f53cda18c2b",
    "335f3dfe5fc4",
    "7febc8b7d749",
    "cb622113e149",
    "669b845de718",
    "c2e059e6e8eb",
    "f4bba066f11b",
    "eb47d8e4f458",
    "60daa319e7da",
    "6df1a7d4cea0",
    "b8d09808ff0f",
    "c3ceed8cf8c2",
    "38db653d2760",
    "04467f47c77d",
    "17d0ea494ac0",
    "aa688fee4c7e",
    "bb1aa49d8c24",
    "ab7bfd40af9d",
    "137497376df0",
    "a8167f0f9308",
    "8db537d8c69b",
    "9776cc7db090",
    "0515a3c8572e",
    "4d2cd8102df4",
    "7d614004561a",
    "6c7653e3ca01",
    "30e313fc2566",
    "540490fcfd06",
    "ab6aa6c9ce54",
    "7b5f8b33af1e",
    "665c59abe55e",
    "3f29b2bba774",
    "f5fece50808b",
    "0fe398d76a1f",
    "22e7e927f660",
    "11bc06caa1fa",
    "30df1d38821a",
    "9dd9a7bb9144",
    "f7d0f519c938",
    "4f53cda18c2b",
    "494da5f29eff",
    "335f3dfe5fc4",
    "cf1cbb66a638",
    "146fda60d2cf",
    "2bdd7488443a",
    "2d523fb329a5",
    "2fe4f815b61d",
    "e2af7aad17b4",
]


def test_one_seed_draws_one_stream():
    # A draw is a function of the seed and of the schemas asked before it: one sampler draws
    # every schema above from one stream, so a reading that moves draws other values, or reads
    # the stream a different number of times, at its schema and at each one after it.
    sampler = Sampler(STREAM_ROOT, random.Random(2024))
    drawn = [sampler.draw(schema, tries=5) for schema in STREAM]
    assert [hashlib.sha256(repr(values).encode()).hexdigest()[:12] for values in drawn] == RECORDED


def test_a_value_at_the_longest_the_sampler_builds_is_drawn():
    (text,) = _drawn({"type": "string", "minLength": 4096}, tries=1)
    assert len(text) >= 4096
    (items,) = _drawn({"type": "array", "minItems": 16}, tries=1)
    assert len(items) >= 16


def test_two_numeric_bounds_meet_in_the_tighter_and_one_that_is_no_number_is_kept():
    assert sample_module._met("minimum", 1, 3) == 3
    assert sample_module._met("maximum", 9, 5) == 5
    assert sample_module._met("minimum", True, 3) is True
    assert sample_module._met("maximum", 5, True) == 5


class _Ends(random.Random):
    """A stream drawing the upper end of every range, and one half for a uniform draw."""

    def randint(self, a: int, b: int) -> int:  # noqa: ARG002 - the lower end is not drawn
        return b

    def random(self) -> float:
        return 0.5


def test_a_draw_of_one_half_falls_on_the_upper_side():
    # A uniform draw is below one half half the time: one half itself is not.
    sampler = Sampler(True, _Ends())
    assert sampler._value({"type": "boolean"}, 4) is False
    assert sampler._object({"properties": {"a": {}}}, 4) == {}
    # The default range ends at 1000, and a number drawn not integral is one half past it.
    assert sampler._number({}, integer=False) == 1000.5
    assert sampler._number({}, integer=True) == 1000


def test_a_step_that_is_no_positive_integer_steps_nothing():
    # The compiler refuses a `multipleOf` of 0, so no schema it reads reaches this arm, and the
    # call names one directly.
    assert Sampler(True, _Ends())._number({"multipleOf": 0}, integer=True) == 1000


def test_a_string_past_the_longest_the_sampler_builds_is_drawn_empty():
    assert Sampler(True, _Ends())._string({"minLength": 4097}) == ""


@pytest.mark.parametrize(
    ("body", "counted"),
    [
        ("*", (0, 4, 1)),
        ("+", (1, 4, 1)),
        ("?", (0, 1, 1)),
        ("{2}", (2, 2, 3)),
        ("{2,}", (2, 5, 4)),
        ("{2,3}", (2, 3, 5)),
        ("x", (1, 1, 0)),
    ],
)
def test_a_count_is_read_as_its_range_and_where_it_ends(body: str, counted: tuple[int, int, int]):
    assert sample_module._count(body, 0) == counted


def test_an_escaped_letter_is_itself_and_a_word_boundary_is_nothing():
    # The compiler refuses `\X` under `u`, so no pattern a draw reads holds it, and the call
    # names one directly.
    assert sample_module._atom("\\X", 0) == ("X", 2)
    assert sample_module._atom("\\b", 0) == ("", 2)


def test_a_schema_naming_no_type_is_drawn_as_each_scalar_and_the_container_it_reads():
    scalars = ["null", "boolean", "integer", "number", "string"]
    assert sample_module._kind_of({}) == scalars
    assert sample_module._kind_of({"items": {}}) == [*scalars, "array"]
    assert sample_module._kind_of({"properties": {}, "items": {}}) == [*scalars, "object"]


def test_an_empty_enum_draws_nothing():
    assert _drawn({"enum": []}) == []


def test_a_draw_tries_forty_candidates_unless_told_otherwise():
    wide = {"type": "integer", "minimum": 0, "maximum": 10**9}
    assert len(Sampler(wide, random.Random(0)).draw(wide)) == 40
    assert len(Sampler(wide, random.Random(0)).draw(wide, tries=3)) == 3


def test_a_draw_reads_a_remote_document_the_sampler_is_given():
    odd = {"type": "integer", "multipleOf": 2}
    schema = {
        "type": "integer",
        "minimum": 0,
        "maximum": 5,
        "not": {"$ref": "https://example.com/even"},
    }
    sampler = Sampler(schema, random.Random(0), documents={"https://example.com/even": odd})
    assert sorted(set(sampler.draw(schema))) == [1, 3, 5]


class _Low(_Ends):
    """A stream drawing the upper end of every range, and zero for a uniform draw."""

    def random(self) -> float:
        return 0.0


def test_an_optional_key_is_drawn_above_the_last_depth_one_deeper():
    # At the last depth no optional key is drawn; above it the key's value is drawn one deeper,
    # where an array takes its least length.
    sampler = Sampler(True, _Low())
    assert sampler._object({"properties": {"a": {}}}, 0) == {}
    assert sampler._object({"properties": {"a": {"type": "array"}}}, 1) == {"a": []}


def test_a_conjunction_with_false_is_false_on_either_side():
    assert sample_module._conjoin({"type": "integer"}, False) is False
    assert sample_module._conjoin(False, {"type": "integer"}) is False


def test_a_class_s_negation_reads_past_its_caret_and_an_empty_class_draws_a():
    # `[^-x]` is neither `-` nor `x`: read with its caret, `^-x` would be a range.
    negated = sample_module._expand_class("^-x")
    assert "-" not in negated
    assert "x" not in negated
    assert "_" in negated
    assert sample_module._expand_class("") == "a"
    # Every printable character, its `-` last, where it is no range.
    every = sample_module._PRINTABLE.replace("-", "") + "-"
    assert sample_module._expand_class("^" + every) == "a"
