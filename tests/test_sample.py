"""The values drawn from a schema: each one the compiled set admits, and enough of them."""

import json
import random
from typing import Any

import pytest

from valgebra_jsonschema import Unsupported, compile_schema
from valgebra_jsonschema import sample as sample_module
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
