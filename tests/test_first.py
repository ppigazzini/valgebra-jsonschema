"""The value read off a schema's text as no later in order than any it holds.

A list repeating it is left out of ``uniqueItems`` as a set (`_repeating`), so these hold the order
to be one in which every set of JSON values has a first, each reader to the first a search by hand
finds, and the relations the two decide.
"""

import itertools
import random
import re
from fractions import Fraction
from typing import Any

import pytest

from valgebra_jsonschema import patterns
from valgebra_jsonschema.formats import _GRAMMARS, FIRST, LANGUAGES, PREDICATES
from valgebra_jsonschema.patterns import first, in_order
from valgebra_jsonschema.schema import (
    _NO_VALUE,
    _VALUES,
    Compiler,
    _first_number,
    _of_key,
    _rank,
    compile_schema,
)

#: Every string of five characters or fewer of these, in order.
LETTERS = "01ad-"
TEXTS = sorted(
    ("".join(text) for size in range(6) for text in itertools.product(LETTERS, repeat=size)),
    key=in_order,
)


def test_a_shorter_string_is_first_and_a_letter_or_a_digit_before_the_rest():
    assert TEXTS[:9] == ["", "0", "1", "a", "d", "-", "00", "01", "0a"]
    assert sorted("é~Za9 ", key=in_order) == ["9", "Z", "a", " ", "~", "é"]


def test_a_string_first_among_some_is_first_with_one_text_put_beside_each():
    short = [text for text in TEXTS if len(text) < 3]
    for one, other in itertools.pairwise(short):
        for beside in ("", "a", "-0"):
            assert in_order(one + beside) < in_order(other + beside)
            assert in_order(beside + one) < in_order(beside + other)


def _drawn_pattern(rng: random.Random, depth: int) -> str:
    kind = rng.randrange(8 if depth else 3)
    if kind < 2:
        return rng.choice(LETTERS)
    if kind == 2:
        return rng.choice(["[ad]", "[^0a]", r"\w", r"\d", "[a-]", ".", "[^]"])
    one = _drawn_pattern(rng, depth - 1)
    if kind < 5:
        return one + _drawn_pattern(rng, depth - 1)
    if kind == 5:
        return f"(?:{one}|{_drawn_pattern(rng, depth - 1)})"
    return f"(?:{one})" + rng.choice(["*", "+", "?", "{2}", "{1,2}", "{2,}", "*?"])


def test_the_first_string_a_pattern_is_found_in_is_the_one_a_search_finds():
    rng = random.Random(76)
    found = 0
    for _ in range(600):
        pattern = rng.choice(["^", "^", ""]) + _drawn_pattern(rng, 4) + rng.choice(["$", "$", ""])
        if rng.randrange(5) == 0:
            pattern += "|^" + _drawn_pattern(rng, 2) + "$"
        least = rng.choice([0, 0, 1, 2, 3, 4])
        reader = re.compile(pattern.replace("$", r"\Z").replace("[^]", "[^\0]"))
        expected = next((t for t in TEXTS if len(t) >= least and reader.search(t)), None)
        if expected is None:
            assert in_order(first(pattern, least)) <= (5, "") or len(first(pattern, least)) > 5
            continue
        found += 1
        assert first(pattern, least) == expected, (pattern, least)
    assert found > 400


@pytest.mark.parametrize(
    ("pattern", "least", "expected"),
    [
        # An assertion is read as nothing, so the string is one it may refuse.
        (r"\bfoo\b", 0, "foo"),
        ("^(?!a)[a-c]+$", 0, "a"),
        ("^(?=b)?c$", 0, "c"),
        ("^(?=b)c$", 0, "c"),
        ("^(?<=b)c$", 0, "c"),
        ("^(?<!b)c$", 0, "c"),
        ("(^a|b$)", 3, "00a"),
        # A name is a group, and a property holds any character.
        ("^(?<year>[0-9]{4})-$", 0, "0000-"),
        (r"^\p{Lu}x$", 0, "0x"),
        (r"^[\P{L}_]$", 0, "0"),
        # No letter and no digit, the least code point of the class.
        ("^[^A-Za-z0-9]$", 0, "\0"),
        ("^[~é]$", 0, "~"),
        # Four longer strings are each of one count.
        ("^(ab)+$", 3, "abab"),
        ("^a{3,}$", 4, "aaaa"),
        ("^(a?){9}b$", 2, "ab"),
        # The greatest count, and a letter, which counts nothing.
        ("^a{1,3}$", 3, "aaa"),
        # A group fewer times than its greatest count, and as many.
        ("^(ab){1,3}$", 3, "abab"),
        ("^(ab){1,3}$", 5, "ababab"),
        ("^aX$", 0, "aX"),
        # Nothing matches, or nothing as long: the first string of the length.
        ("^[]$", 2, "00"),
        ("^a[]*$", 2, "00"),
        ("^a$", 2, "00"),
        # The longest string written, and the greatest length read.
        ("^a{256}$", 0, "a" * 256),
        ("^a+$", 48, "a" * 48),
        # A string past the bound, a count past it, and a length past what is read.
        ("^a{256}b$", 0, ""),
        ("^a{257}$|^b$", 0, "b"),
        ("^a{999}$", 0, ""),
        ("^a{200}b{200}$", 1, "0"),
        ("^a+$", 60, "0" * 60),
        ("^a+$", 999, ""),
        # A pattern the dialect refuses, which the compiler refuses by name.
        (r"^\q$", 1, "0"),
    ],
)
def test_the_first_string_of_a_pattern_past_what_is_read_is_no_later(pattern, least, expected):
    assert first(pattern, least) == expected


def test_each_format_s_first_string_is_the_one_its_grammar_puts_first():
    assert FIRST.keys() == LANGUAGES.keys() | PREDICATES.keys()
    for name, text in FIRST.items():
        assert compile_schema({"type": "string", "format": name}, assert_format=True).is_valid(text)
        grammar = {**LANGUAGES, **_GRAMMARS}[name]
        if r"\x{" not in grammar:
            assert first(f"^(?:{grammar})$") == text, name


BOUNDS = [-7, -3, -1.5, -1, -0.25, 0, 0.0, 0.25, 0.375, 1, 2, 2.5, 3, 9]
#: Every sixteenth from -12 to 12, in order.
NUMBERS = sorted({n // 16 if n % 16 == 0 else n / 16 for n in range(-192, 193)}, key=_rank)


def _holds(schema: dict[str, Any], number: float) -> bool:
    return (
        schema.get("minimum", number) <= number <= schema.get("maximum", number)
        and ("exclusiveMinimum" not in schema or number > schema["exclusiveMinimum"])
        and ("exclusiveMaximum" not in schema or number < schema["exclusiveMaximum"])
        and Fraction(number) % Fraction(schema.get("multipleOf", Fraction(1, 16))) == 0
    )


def test_the_first_number_of_some_bounds_is_the_one_a_search_finds():
    assert NUMBERS[:8] == [0, -1, 1, -2, 2, -3, 3, -4]
    rng = random.Random(76)
    keywords = ["minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum"]
    found = 0
    for _ in range(4000):
        schemas = [
            {keyword: rng.choice(BOUNDS) for keyword in keywords if rng.randrange(3) == 0}
            for _ in range(rng.randrange(1, 3))
        ]
        if rng.randrange(3) == 0:
            schemas[0]["multipleOf"] = rng.choice([1, 2, 3, 4.0])
        held = (n for n in NUMBERS if all(_holds(schema, n) for schema in schemas))
        expected = next(held, _NO_VALUE)
        found += expected is not _NO_VALUE
        assert _first_number(schemas) == expected, schemas
    assert found > 2000


@pytest.mark.parametrize(
    ("schema", "expected"),
    [
        # A fractional step is not read, so the number is one it may refuse.
        ({"minimum": 0.5, "multipleOf": 0.75}, 1),
        ({"exclusiveMinimum": 2, "maximum": 2.0001}, 2.0000610351562500),
        # A range narrower than the last unit read, and an infinite bound.
        ({"minimum": 1e-30, "maximum": 2e-30}, 0),
        ({"minimum": 1e400}, 0),
        ({"maximum": -1e400}, 0),
        ({"exclusiveMinimum": 2**53, "multipleOf": 10}, 2**53 + 8),
        # An integer no float is.
        ({"minimum": 2.0**53, "multipleOf": 3}, 2**53 + 1),
    ],
)
def test_the_first_number_past_what_is_read_is_no_later(schema, expected):
    assert _first_number([schema]) == expected


def _first(schema: dict[str, Any], kind: str, **options: Any) -> Any:
    compiler = Compiler(schema, **options)
    key = compiler.first(compiler.outline(compiler.root, compiler.base), kind)
    return key if key is _NO_VALUE else _of_key(key)


TEXT, WHOLE = {"type": "string"}, {"type": "integer"}
#: Bounds no number is in.
_EMPTY = {"minimum": 3, "maximum": 2}


@pytest.mark.parametrize(
    ("schema", "kind", "expected"),
    [
        ({"minLength": 2}, "string", "00"),
        ({"minLength": 2, "pattern": "a$"}, "string", "0a"),
        # Of two patterns, the string neither holds one before.
        ({"allOf": [{"pattern": "^b"}, {"pattern": "^c?b$"}]}, "string", "b"),
        # The later of two is the longer, whatever each opens with.
        ({"allOf": [{"pattern": "^[b-z]"}, {"pattern": "^.a"}]}, "string", "0a"),
        ({"format": "uuid"}, "string", ""),
        ({"required": ["b", "a"]}, "object", {"a": [], "b": []}),
        ({"required": ["a"], "properties": {"a": {**WHOLE, "minimum": 3}}}, "object", {"a": 3}),
        ({"required": ["a"], "additionalProperties": TEXT}, "object", {"a": ""}),
        # A pattern may govern the key, and says what else its value is.
        (
            {"required": ["a"], "patternProperties": {"a": TEXT}, "additionalProperties": False},
            "object",
            {"a": []},
        ),
        # A key two schemas ask for holds what both say of it.
        (
            {
                "required": ["a"],
                "properties": {"a": {"type": ["string", "null"]}},
                "allOf": [{"properties": {"a": {**TEXT, "minLength": 1}}}],
            },
            "object",
            {"a": "0"},
        ),
        # A kind the bounds empty is passed over for the next.
        (
            {"required": ["a"], "additionalProperties": {**_EMPTY, "type": ["number", "string"]}},
            "object",
            {"a": ""},
        ),
        # One schema at two keys.
        (
            {
                "$defs": {"id": {**TEXT, "minLength": 1}},
                "required": ["a", "b"],
                "additionalProperties": {"$ref": "#/$defs/id"},
            },
            "object",
            {"a": "0", "b": "0"},
        ),
        # Of two objects of two keys, the one with the first key: "b" is before "c" and "aa".
        (
            {"enum": [{"c": 0, "zz": 0}, {"aa": 0, "b": 0}]},
            "object",
            {"aa": 0, "b": 0},
        ),
        ({"enum": [1e400, -1e400, 7, 0.5]}, "number", 7),
        ({"enum": [1e400, -1e400]}, "number", -1e400),
        ({"minItems": 2, "items": {"const": "x"}}, "array", ["x", "x"]),
        ({"minItems": 2, "prefixItems": [WHOLE], "items": TEXT}, "array", [0, ""]),
        # A kind of one value or two has its own first, whatever a keyword not read here refuses.
        ({"if": {}}, "null", None),
        ({"if": {}}, "boolean", False),
        # The branches' firsts, one a keyword beside them empties left aside.
        ({"anyOf": [{"minLength": 3}, {"pattern": "^zz"}]}, "string", "zz"),
        ({"anyOf": [{"maximum": -1}, {"minimum": 4}], "minimum": 1}, "number", 4),
        ({"anyOf": [{"enum": ["", 0, "xy", "xx"]}, {"minimum": 4}], "minLength": 1}, "string", "0"),
        (
            {"anyOf": [{"enum": ["", 0, "xy", "b"]}, {"type": "null"}], "minLength": 2},
            "string",
            "xy",
        ),
        # The multiples of two steps are those of the least common one.
        ({"minimum": 1, "multipleOf": 4, "allOf": [{"multipleOf": 6}]}, "number", 12),
        # No value of the kind.
        (_EMPTY, "number", _NO_VALUE),
        ({"required": ["a"], "additionalProperties": False}, "object", _NO_VALUE),
        ({"minItems": 1, "items": False}, "array", _NO_VALUE),
        ({"anyOf": [{"const": 1}, {"minLength": 1}], "allOf": [{"const": 1}]}, "string", _NO_VALUE),
        ({"anyOf": [{"const": "a"}, {"type": "null"}], "minLength": 2}, "string", _NO_VALUE),
        # As many keys, items and branches as are read.
        ({"required": [f"k{n}" for n in range(64)]}, "object", {f"k{n}": [] for n in range(64)}),
        ({"minItems": 64}, "array", [[]] * 64),
        ({"anyOf": [{"minLength": 1}] * 64}, "string", "0"),
        # Past the bounds, the kind's own first.
        ({"required": [f"k{n}" for n in range(65)]}, "object", {}),
        ({"minItems": 65}, "array", []),
        ({"anyOf": [{"minLength": 1}] * 65}, "string", ""),
    ],
)
def test_the_first_value_of_a_kind_a_schema_holds(schema, kind, expected):
    assert _first(schema, kind) == expected


def test_the_first_string_of_a_format_is_read_where_it_asserts():
    schema = {"format": "uuid", "pattern": "^0"}
    assert _first(schema, "string") == "0"
    assert _first(schema, "string", assert_format=True) == FIRST["uuid"]
    assert _first(schema, "string", assert_format=["uuid"]) == FIRST["uuid"]
    assert _first(schema, "string", assert_format=["date"]) == "0"
    # A format of integers says nothing of a string.
    assert _first({"format": "int32"}, "string", assert_format=True) == ""
    assert _first({"format": "uri", "minLength": 4}, "string", assert_format=True) == "0000"


def test_a_schema_inside_itself_is_read_to_a_depth():
    tree = {"$ref": "#/$defs/t"}
    node = {"type": "object", "required": ["t"], "properties": {"t": tree}}
    value = _first({"$defs": {"t": node}, **tree}, "object")
    assert value == {"t": {"t": {"t": {"t": {}}}}}


def test_branches_beside_branches_are_read_to_a_depth():
    either = {"anyOf": [{"minLength": 3}, {"minLength": 4}]}
    assert _first({"allOf": [either] * 3}, "string") == "000"
    assert _first({"allOf": [either] * 4}, "string") == ""


@pytest.mark.parametrize(
    ("holding", "kind", "expected"),
    [
        ({"required": ["a"], "properties": {"a": {"$ref": "word"}}}, "object", {"a": "x"}),
        ({"required": ["a"], "additionalProperties": {"$ref": "word"}}, "object", {"a": "x"}),
        ({"minItems": 1, "items": {"$ref": "word"}}, "array", ["x"]),
        ({"minItems": 1, "prefixItems": [{"$ref": "word"}]}, "array", ["x"]),
    ],
)
def test_a_value_inside_another_is_read_under_the_base_around_it(holding, kind, expected):
    # `word` is the resource beside this one, found by this one's URI.
    word = {"$id": "word", "const": "x"}
    schema = {"$id": "https://example.test/list", "$defs": {"w": word}, **holding}
    assert _first(schema, kind) == expected


ROW = {
    "type": "object",
    "properties": {"id": {**TEXT, "pattern": "^[a-z]{2,8}$"}, "n": {**WHOLE, "minimum": 1}},
    "required": ["id", "n"],
}


@pytest.mark.parametrize(
    "items",
    [
        {**TEXT, "minLength": 1},
        {**TEXT, "pattern": "^[A-Z]{3}-[0-9]+$"},
        {**TEXT, "pattern": "^[a-z]*$", "minLength": 4, "maxLength": 9},
        {**WHOLE, "exclusiveMinimum": 0},
        {**WHOLE, "maximum": -5, "multipleOf": 4},
        {"type": "number", "exclusiveMinimum": 0, "exclusiveMaximum": 1},
        ROW,
        {**ROW, "additionalProperties": False},
        {"anyOf": [{**TEXT, "minLength": 1}, ROW]},
        {"type": "array", "items": ROW, "minItems": 1},
        {"allOf": [{"minimum": 2}, {**WHOLE, "maximum": 8}]},
    ],
)
def test_an_array_that_may_repeat_an_item_is_outside_unique_items(items):
    for count in ({}, {"minItems": 3}, {"minItems": 3, "maxItems": 3}):
        array = {"type": "array", "items": items, **count}
        plain, unique = compile_schema(array), compile_schema({**array, "uniqueItems": True})
        assert unique.relation_to(plain) == "subset"
        assert plain.relation_to(unique) == "not_subset"
        assert unique.relation_to(unique) == "subset"


@pytest.mark.parametrize(
    ("least", "read"),
    [(10, [10, 20, 48]), (30, [30, 48]), (48, [48]), (49, []), (100, [])],
)
def test_the_first_text_of_a_pattern_reads_no_length_twice(monkeypatch, least, read):
    """No string of 48 characters or fewer is of 49, so none is read for one."""
    bounds = []

    def by_length(_branches: object, most: int) -> dict[int, str]:
        bounds.append(most)
        return {}

    monkeypatch.setattr(patterns, "_by_length", by_length)
    assert first.__wrapped__("^[a-z]+$", least) == "0" * least
    assert bounds == read


def _grid(*sides: int, **leaf: Any) -> dict[str, Any]:
    """Return an array of ``sides[0]`` items, each of ``sides[1]``, and so on to ``leaf``."""
    schema = leaf or {"type": "number"}
    for side in reversed(sides):
        schema = {"type": "array", "items": schema, "minItems": side, "maxItems": side}
    return schema


def test_a_first_value_holds_so_many_values_at_most():
    """An array of ``n`` of ``m`` is ``n * (m + 1)`` values; past the bound it is the empty one."""
    compiler = Compiler({})

    def first_of(schema):
        return compiler.first(compiler.outline(schema, ""), "array")

    empty = ("array", ())
    row = ("array", (0, 0, 0))
    assert first_of(_grid(64, 3)) == ("array", (row,) * 64)
    assert _VALUES == 64 * 4
    # One value more, and one object of a key in the place of a number.
    assert (
        first_of({"type": "array", "prefixItems": [_grid(4)], "items": _grid(3), "minItems": 64})
        == empty
    )
    keyed = {"type": "object", "required": ["a"], "properties": {"a": {"const": 0}}}
    assert first_of(_grid(64, 1, **keyed)) == (
        "array",
        (("array", (("object", frozenset({("a", 0)})),)),) * 64,
    )
    assert first_of(_grid(64, 2, **keyed)) == empty
    # An inner array past the bound is the empty one, and the outer is written of those.
    assert first_of(_grid(5, 64, 64)) == ("array", (empty,) * 5)


def test_an_array_of_large_grids_compiles_and_tells_two_apart():
    images = compile_schema({"type": "array", "uniqueItems": True, "items": _grid(64, 64, 32)})
    dark = [[[0] * 32 for _ in range(64)] for _ in range(64)]
    lit = [*dark[:-1], [*dark[-1][:-1], [0] * 31 + [1]]]
    assert images.is_valid([dark, lit])
    assert not images.is_valid([dark, lit, dark])


def test_an_array_of_one_item_is_inside_unique_items():
    array = {"type": "array", "items": ROW, "maxItems": 1}
    unique = compile_schema({**array, "uniqueItems": True})
    assert compile_schema(array).relation_to(unique) == "subset"


def _drawn_items(rng: random.Random, depth: int) -> dict[str, Any]:
    kind = rng.randrange(10 if depth else 6)
    if kind == 0:
        return {"enum": rng.sample([0, 1, -1, 0.5, 3, "", "a", "b", "ab", None, True, [0]], 3)}
    if kind == 1:
        return {**TEXT, "minLength": rng.randrange(4)}
    if kind == 2:
        pattern = rng.choice(["^a", "b$", "^[a-c]+$", "^(a|bb)*$", "[0-9]{2}", "^x-"])
        return {**TEXT, "pattern": pattern, "minLength": rng.randrange(3)}
    if kind == 3:
        bound = rng.choice(["minimum", "exclusiveMinimum", "maximum", "exclusiveMaximum"])
        return {"type": rng.choice(["integer", "number"]), bound: rng.choice([-3, 0, 0.5, 1, 2.25])}
    if kind == 4:
        return {"type": rng.sample(["null", "boolean", "string", "integer", "object"], 2)}
    if kind == 5:
        return {**TEXT, "format": rng.choice(["uuid", "date", "ipv4"])}
    if kind == 6:
        fields = {name: _drawn_items(rng, depth - 1) for name in rng.sample("abc", 2)}
        return {"type": "object", "properties": fields, "required": rng.sample([*fields], 1)}
    keyword = ("allOf", "anyOf", "oneOf")[kind - 7]
    return {keyword: [_drawn_items(rng, depth - 1) for _ in range(rng.randrange(1, 4))]}


def test_unique_items_of_a_schema_lie_inside_those_of_one_around_it():
    """A value first among more is first among fewer, whichever keywords say so."""
    rng = random.Random(76)
    inside = 0
    for _ in range(400):
        smaller = larger = _drawn_items(rng, 2)
        if rng.randrange(2):
            larger = {"anyOf": rng.sample([smaller, _drawn_items(rng, 1)], 2)}
        else:
            smaller = {"allOf": rng.sample([larger, _drawn_items(rng, 1)], 2)}
        pair = [compile_schema(items, assert_format=True) for items in (smaller, larger)]
        if pair[0].relation_to(pair[1]) != "subset":
            continue
        inside += 1
        array = {"type": "array", "uniqueItems": True}
        within, around = (
            compile_schema({**array, "items": items}, assert_format=True)
            for items in (smaller, larger)
        )
        assert within.relation_to(around) == "subset", (smaller, larger)
    assert inside > 390
