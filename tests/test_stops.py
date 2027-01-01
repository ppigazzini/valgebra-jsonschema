"""A value no set answers for is admitted by no schema, under a count and a ``not`` alike.

valgebra's walk stops on a value nested past its bound and on one a predicate raises at, and
refuses it under a set and under the set's complement. A keyword read by a function asks sets of
the parts of a value, and tells the two refusals apart.
"""

from collections.abc import Callable
from typing import Any

import jsonschema
import pytest

from valgebra_jsonschema import Compiler, Keyword, compile_schema
from valgebra_jsonschema import schema as schema_module
from valgebra_jsonschema._valgebra import Validator

IN, OUT, STOPPED = 1, -1, 0


def _sign(number: float, _: object) -> bool:
    if number == STOPPED:
        raise ValueError(number)
    return number > 0


def _spelled(text: str, _: object) -> bool:
    if text.startswith("stop"):
        raise ValueError(text)
    return text.startswith("in")


KEYWORDS = {"x-sign": Keyword("number", _sign), "x-spelled": Keyword("string", _spelled)}
#: The numbers above zero, where a walk stops at zero, and the texts that start with "in", where
#: one stops at a text that starts with "stop".
SIGN = {"type": "number", "x-sign": True}
SPELLED = {"type": "string", "x-spelled": True}
NUMBER, TEXT = {"type": "number"}, {"type": "string"}


def _set(schema: object) -> Validator[Any]:
    return compile_schema(schema, keywords=KEYWORDS)


def _told(test: Callable[[Any], bool], value: object) -> bool | None:
    """Return what ``test`` says of ``value``, None where it stops."""
    try:
        return test(value)
    except schema_module._StoppedError:
        return None


@pytest.mark.parametrize(
    ("sets", "value", "told"),
    [
        ([SIGN, NUMBER], IN, False),
        ([SIGN, NUMBER], OUT, True),
        ([SIGN, NUMBER], STOPPED, None),
        ([NUMBER, SIGN], STOPPED, None),
        ([SIGN, SIGN], STOPPED, None),
        # Outside every other set, it is in no two whatever the one that stops says of it.
        ([SIGN, TEXT], STOPPED, True),
        ([SIGN, TEXT], "a", True),
        ([SIGN, TEXT], None, True),
        # In two already, it is in two whatever the third says.
        ([SIGN, NUMBER, True], STOPPED, False),
    ],
)
def test_a_value_is_in_no_two_sets_where_the_sets_that_answer_say_so(sets, value, told):
    assert _told(schema_module._in_one_at_most(lambda: [*map(_set, sets)]), value) is told


@pytest.mark.parametrize(
    ("items", "told"),
    [
        ([], False),
        ([IN, IN], True),
        ([IN, OUT, IN], True),
        ([IN, STOPPED, IN], True),
        ([IN, OUT], False),
        ([OUT, OUT, OUT], False),
        # One more that stops would make two.
        ([IN, STOPPED], None),
        ([IN, OUT, STOPPED], None),
        ([STOPPED, STOPPED], None),
        # And here it would not.
        ([OUT, STOPPED], False),
        ([STOPPED], False),
    ],
)
def test_a_count_is_told_where_the_elements_that_stop_do_not_move_it(items, told):
    assert _told(schema_module._counted(lambda: [_set(SIGN)], 2), items) is told


def test_a_count_of_nulls_a_set_stops_on_is_not_told():
    def raises(value: object) -> bool:
        raise ValueError(value)

    stops = schema_module.opaque(object, raises, "raises")
    assert _told(schema_module._counted(lambda: [stops], 1), [None]) is None
    assert _told(schema_module._counted(lambda: [stops], 2), [None]) is False


@pytest.mark.parametrize(
    ("keys", "told"),
    [
        ((), True),
        (("in", "in2"), True),
        (("in", "out"), False),
        (("in", "stop"), None),
        (("stop", "stop2"), None),
        # One name outside settles it, in either order.
        (("stop", "out"), False),
        (("out", "stop"), False),
    ],
)
def test_names_are_told_where_one_is_outside_or_none_stops(keys, told):
    assert _told(schema_module._named(lambda: [_set(SPELLED)]), dict.fromkeys(keys)) is told


@pytest.mark.parametrize(
    ("obj", "told"),
    [
        ({}, True),
        ({"a": IN, "b": "x", "c": None}, True),
        ({"a": OUT}, False),
        ({"a": STOPPED}, None),
        ({"ab": STOPPED}, None),
        ({"c": 1}, False),
        # One value outside settles it, in either order, and under either set of one key.
        ({"a": STOPPED, "b": 1}, False),
        ({"b": 1, "a": STOPPED}, False),
        ({"ab": "x"}, False),
    ],
)
def test_an_object_read_by_its_patterns_is_told_where_a_value_is_outside(obj, told):
    # "a" holds a sign, a key with a "b" in it a text, and any other key a null.
    ending = {"anyOf": [TEXT, {"const": STOPPED}]}
    sets = [_set(one) for one in ({"type": "null"}, SIGN, SIGN, ending)]
    patterns = tuple(map(schema_module.search, ("^ab", "b")))
    admits = schema_module._by_pattern(lambda: sets, ("a",), patterns)
    assert _told(admits, obj) is told


def test_one_set_read_by_a_function_stops_where_its_walk_does():
    inside = schema_module._in_it(lambda: [_set(SIGN)])
    assert [_told(inside, value) for value in (IN, OUT, STOPPED, "a")] == [True, False, None, False]


@pytest.mark.parametrize(
    ("test", "beside", "value"),
    [
        (schema_module._in_it, (), OUT),
        (schema_module._in_one_at_most, (), OUT),
        (schema_module._counted, (2,), [OUT, OUT]),
        (schema_module._named, (), {"out": 1}),
        (schema_module._by_pattern, ((), ()), {"a": OUT}),
    ],
)
def test_the_sets_of_a_test_and_their_complements_are_made_once(test, beside, value, monkeypatch):
    made: list[object] = []
    inverse = schema_module.complement

    def noted(schema: object) -> Validator[Any]:
        made.append(schema)
        return inverse(schema)

    def parts() -> list[Validator[Any]]:
        made.append("sets")
        return [_set(SPELLED if test is schema_module._named else SIGN)]

    monkeypatch.setattr(schema_module, "complement", noted)
    asked = test(parts, *beside)
    for _ in range(3):
        asked(value)
    assert made.count("sets") == 1
    # A count asks the elements together, and each alone where one stops.
    assert 1 <= len(made) - 1 <= 2


#: Schemas a function reads, each with values it holds, values it does not, and values no set
#: around it may take for either.
STOPPING = {
    "contains": (
        {"type": "array", "contains": SIGN, "minContains": 2},
        ([IN, IN], [IN, OUT, IN]),
        ([IN, OUT], [OUT, OUT, OUT]),
        ([IN, STOPPED], [STOPPED, STOPPED, OUT]),
    ),
    "maxContains": (
        {"type": "array", "contains": SIGN, "maxContains": 1},
        ([IN, OUT],),
        ([IN, IN],),
        ([IN, STOPPED, OUT],),
    ),
    "oneOf": (
        {"oneOf": [SIGN, {"type": "number", "maximum": 5}]},
        (OUT, 7),
        (IN, "a"),
        (STOPPED,),
    ),
    "propertyNames": (
        {"type": "object", "propertyNames": SPELLED},
        ({}, {"in": 1}),
        ({"out": 1},),
        ({"stop": 1}, {"in": 1, "stop": 1}),
    ),
    "patternProperties": (
        {"type": "object", "patternProperties": {"^a": SIGN}, "additionalProperties": False},
        ({}, {"a": IN}),
        ({"a": OUT}, {"b": IN}),
        ({"a": STOPPED}, {"a": IN, "ab": STOPPED}),
    ),
    "$ref": ({"$ref": "#/$defs/s"}, (IN,), (OUT, "a"), (STOPPED,)),
}


@pytest.mark.parametrize("by_clauses", [True, False])
@pytest.mark.parametrize("by_predicate", [True, False])
@pytest.mark.parametrize("keyword", STOPPING)
def test_a_value_a_keyword_raises_at_is_admitted_under_no_applicator(
    keyword, by_predicate, by_clauses
):
    """The schema, its ``not``, and each keyword that applies one to the value or to a part."""
    held, inside, outside, stopped = STOPPING[keyword]

    def admits(schema: dict[str, Any], value: object) -> bool:
        root = {**schema, "$defs": {"s": SIGN}}
        compiler = Compiler(
            root, by_predicate=by_predicate, by_clauses=by_clauses, keywords=KEYWORDS
        )
        return compiler.compile(root).is_valid(value)

    negated = {"not": held}
    for value in inside:
        assert admits(held, value)
        assert not admits(negated, value)
    for value in outside:
        assert not admits(held, value)
        assert admits(negated, value)
    for value in stopped:
        for one in (held, negated, {"not": negated}):
            assert not admits(one, value)
            assert not admits({"type": "array", "items": one}, [value])
            assert not admits({"type": "array", "contains": one}, [value])
            assert not admits({"properties": {"k": one}, "required": ["k"]}, {"k": value})
            assert not admits({"if": one, "then": False, "else": False}, value)
        assert not admits({"type": "array", "contains": held, "maxContains": 0}, [value])
        assert not admits({"type": "array", "contains": negated, "maxContains": 0}, [value])


#: An object named, whose `kid` is another.
NAMED = {
    "allOf": [{"type": "object", "properties": {"name": TEXT}, "required": ["name"]}],
    "properties": {"kid": {"$ref": "#/$defs/named"}},
}


def _named_to(depth: int) -> dict[str, Any]:
    value: dict[str, Any] = {"name": "a"}
    for _ in range(depth):
        value = {"name": "a", "kid": value}
    return value


def test_a_count_of_deep_values_admits_none_the_schema_refuses():
    """Two objects at each depth across the walk's bound, where one at most may be held."""
    counts = {"contains": {"$ref": "#/$defs/named"}, "minContains": 0, "maxContains": 1}
    schema = {"type": "array", **counts, "$defs": {"named": NAMED}}
    compiled = compile_schema(schema)
    negated = compile_schema({"not": {**schema, "maxContains": 2}, "$defs": schema["$defs"]})
    assert compiled.is_valid([1, _named_to(3)])
    for depth in range(3, 131):
        named = _named_to(depth)
        assert not compiled.is_valid([1, named, named]), depth
        assert not negated.is_valid([1, named, named]), depth
    package = jsonschema.Draft202012Validator(schema)
    assert not any(package.is_valid([1, _named_to(depth), _named_to(depth)]) for depth in (3, 40))


def test_a_part_that_stops_is_asked_once():
    """A set and its complement both ask of it, and so does each test around them."""
    asked: list[object] = []

    def stops(value: object) -> bool:
        asked.append(value)
        raise schema_module._StoppedError

    once = schema_module._asked_once(stops)
    around = schema_module._asked_once(lambda _: _told(once, 1) is None is _told(once, 1))
    assert around(None)
    assert asked == [1]
    assert schema_module._ANSWERS == {}
    assert _told(once, 1) is None


def test_a_stop_below_many_levels_costs_no_factor_a_level():
    """Each level is asked of by a set and by its complement, which asked again would triple."""
    asked = 0

    def counting(number: float, _: object) -> bool:
        nonlocal asked
        asked += 1
        return _sign(number, _)

    node = {"$ref": "#/$defs/n"}
    counts = {"type": "array", "contains": node, "minContains": 0, "maxContains": 1}
    of = {"n": {"type": "object", "properties": {"v": SIGN, "k": counts}}}
    compiled = compile_schema(
        {**node, "$defs": of}, keywords={"x-sign": Keyword("number", counting)}
    )
    value: dict[str, Any] = {"v": STOPPED}
    for _ in range(12):
        value = {"v": IN, "k": [value, 1]}
    # At most one element is a node, whatever the one that stops is.
    assert compiled.is_valid(value)
    assert asked < 20_000 < 3**12
