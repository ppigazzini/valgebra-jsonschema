import contextlib
import enum
import functools
import gc
import itertools
import json
import math
import operator
import random
import re
import subprocess
import sys
import threading
import time
import unittest.mock
import weakref
from collections.abc import Callable, Iterable, Sequence
from dataclasses import replace
from fractions import Fraction
from types import MappingProxyType
from typing import Annotated, Any, ClassVar

import jsonschema
import pytest
from annotated_types import MaxLen, MinLen
from valgebra import (
    ErrorItem,
    Regex,
    ValidationError,
    Validator,
    anything,
    complement,
    intersection,
    nothing,
    union,
)

from valgebra_jsonschema import (
    Interval,
    Length,
    UnsupportedDialect,
    admitted,
    closed,
    finite,
    ignored_keywords,
    interval,
    length,
    older,
    patterns,
    read_tool,
    renamed,
    spellings,
)
from valgebra_jsonschema import schema as schema_module
from valgebra_jsonschema._valgebra import Asked, _meets, each, has
from valgebra_jsonschema.errors import Unsupported
from valgebra_jsonschema.patterns import ecma
from valgebra_jsonschema.schema import (
    ANNOTATIONS,
    ARRAY,
    ITEM,
    JSON,
    OBJECT,
    REFUSED,
    STRING,
    SUPPORTED,
    Compiler,
    Keyword,
    _of_key,
    _rank,
    _repeating,
    _repeats,
    compile_schema,
    compile_with_fallbacks,
    constants,
    json_key,
    upgrade,
)


class TestSemantics:
    def test_an_assertion_passes_every_other_kind(self):
        assert compile_schema({"minimum": 3}).is_valid("a")
        assert not compile_schema({"minimum": 3}).is_valid(2)

    def test_integer_admits_an_integral_float_and_refuses_a_boolean(self):
        integer = compile_schema({"type": "integer"})
        assert integer.is_valid(1.0)
        assert not integer.is_valid(1.5)
        assert not integer.is_valid(True)

    def test_enum_compares_numbers_by_value_and_never_equals_a_boolean(self):
        one = compile_schema({"enum": [1]})
        assert one.is_valid(1.0)
        assert not one.is_valid(True)

    def test_an_enum_of_strings_is_one_pattern_of_them(self):
        """The strings of an enum are one pattern, whatever stands beside them, and no string's
        order or repetition parts two enums of the same strings."""
        words = compile_schema({"enum": ["b", "a", "b"]})
        assert words == Validator(Annotated[str, Regex("a|b")])
        assert words == compile_schema({"enum": ["a", "b"]})
        assert [words.is_valid(v) for v in ("a", "b", "c", "ab", "", 1)] == [True, True] + [
            False
        ] * 4
        mixed = compile_schema({"enum": ["b", None, 1, "a"]})
        assert mixed == union(words, None, compile_schema({"const": 1}))
        assert compile_schema({"enum": []}).is_empty()

    @pytest.mark.parametrize("keyword", ["anyOf", "oneOf"])
    def test_a_choice_of_constants_described_one_by_one_is_the_enum_of_them(self, keyword):
        branches = [{"const": "b", "title": "B"}, {"enum": ["a", "c"], "description": "d"}]
        listed = compile_schema({"enum": ["a", "b", "c"]})
        assert compile_schema({keyword: branches}) == listed
        typed = compile_schema({"type": "string", keyword: branches})
        assert typed == compile_schema({"type": "string", "enum": ["c", "b", "a"]})

    @pytest.mark.parametrize(
        ("branch", "inside", "outside"),
        [
            # An assertion beside the listed strings refuses some, so the text is not the set.
            ({"enum": ["a", "abc"], "maxLength": 1}, ("a", "x"), ("abc",)),
            ({"const": "a", "enum": ["abc"]}, ("x",), ("a", "abc")),
            # No string alone: a value of another kind, none, and a schema listing none.
            ({"enum": ["a", 1]}, ("a", 1, "x"), ("1",)),
            ({"enum": []}, ("x",), ("a", "")),
            ({"minLength": 2}, ("ab", "x", 1), ("a",)),
            (True, ("a", "x", None), ()),
        ],
    )
    def test_a_choice_whose_branch_is_no_list_of_strings_is_the_union(
        self, branch, inside, outside
    ):
        s = compile_schema({"anyOf": [{"const": "x"}, branch]})
        assert all(s.is_valid(v) for v in inside)
        assert not any(s.is_valid(v) for v in outside)

    def test_pattern_searches_rather_than_matching_the_whole_string(self):
        assert compile_schema({"pattern": "b+"}).is_valid("abbbc")
        assert not compile_schema({"pattern": "^b+$"}).is_valid("abbbc")

    def test_a_pattern_named_at_many_keys_is_translated_once(self, monkeypatch):
        """A pattern's translation is kept by its text: one a document names at three keys is
        read once, its anchors with it, and one `ecma` refuses is read, and refused, each time
        it is asked."""
        read: list[str] = []
        anchored: list[str] = []
        translate, found = patterns.ecma, patterns._found
        monkeypatch.setattr(patterns, "ecma", lambda p: (read.append(p), translate(p))[1])
        monkeypatch.setattr(patterns, "_found", lambda t: (anchored.append(t), found(t))[1])
        pattern = "^b[0-9]{2}$"
        named = {"properties": {k: {"type": "string", "pattern": pattern} for k in "xyz"}}
        s = compile_schema(named)
        assert read == [pattern]
        assert anchored == [translate(pattern)]
        assert s.is_valid({"x": "b12", "z": "b34"})
        assert not s.is_valid({"y": "b1"})
        for _ in range(2):
            with pytest.raises(Unsupported, match="an unmatched"):
                compile_schema({"pattern": "a)|(b"})
        assert read == [pattern, "a)|(b", "a)|(b"]

    def test_a_required_key_outside_properties_takes_the_additional_schema(self):
        s = compile_schema({"required": ["x"], "additionalProperties": {"type": "integer"}})
        assert s.is_valid({"x": 1})
        assert not s.is_valid({"x": "1"})

    def test_a_fractional_step_is_checked_in_exact_rational_arithmetic(self):
        compiler = Compiler({"multipleOf": 0.0001})
        assert compiler.compile({"multipleOf": 0.0001}).is_valid(0.0075)
        assert compiler.opaque == {"multipleOf"}

    def test_an_integral_step_is_decided_exactly(self):
        # Past `EXACT_STEP` a step has no float equal to it, and `1e16`, a multiple of the
        # float nearest `10000000000000001`, is no multiple of the step.
        step = 10000000000000001
        past = Compiler({"multipleOf": step})
        compiled = past.compile({"multipleOf": step})
        assert not compiled.is_valid(1e16)
        assert compiled.is_valid(2 * step)
        assert past.opaque == {"multipleOf"}
        assert Compiler({"multipleOf": 2}).opaque == set()

    def test_an_integral_step_agrees_with_exact_arithmetic(self):
        # Steps on both sides of `EXACT_STEP`, against integers, integral floats past 2**53
        # and any floats, each answered as `Fraction` arithmetic answers it; seed 0.
        rng = random.Random(0)
        edge = schema_module.EXACT_STEP
        for _ in range(200):
            step = rng.choice(
                [rng.randrange(1, edge + 1), edge, edge - 1, edge + 1, rng.randrange(edge, 2**70)]
            )
            compiled = compile_schema({"multipleOf": step})
            for _ in range(25):
                value = rng.choice(
                    [
                        float(step * rng.randrange(1, 2**20)),
                        step * rng.randrange(-(2**20), 2**20),
                        float(rng.randrange(1, 2**80)),
                        rng.randrange(1, 2**90),
                        rng.uniform(1, 2**60),
                    ]
                )
                exact = Fraction(value) % step == 0
                assert compiled.is_valid(value) == exact, (step, value)

    def test_an_integral_step_is_no_float_step_typing_cached(self):
        # `typing.Annotated` caches a subscript by its arguments' equality, and
        # `MultipleOf(2) == MultipleOf(2.0)`: a process that built the float step first held
        # it where an integral step was asked, and admitted `2**53 + 1`.
        program = (
            "from typing import Annotated\n"
            "from annotated_types import MultipleOf\n"
            "Annotated[int, MultipleOf(2.0)], Annotated[float, MultipleOf(2.0)]\n"
            "from valgebra_jsonschema import compile_schema\n"
            "print(compile_schema({'multipleOf': 2}).is_valid(2**53 + 1))\n"
        )
        ran = subprocess.run(  # noqa: S603 - this interpreter, a fixed program
            [sys.executable, "-c", program],
            capture_output=True,
            text=True,
            encoding="locale",
            check=True,
        )
        assert ran.stdout.split() == ["False"]

    def test_a_bound_reads_alike_in_either_spelling_whatever_was_built_first(self):
        # `typing.Annotated` caches a subscript by its arguments' equality, and
        # `Ge(0) == Ge(0.0)`: a bound held the spelling its process built first, so one schema's
        # error read `>= 0` or `>= 0.0` by what the process compiled before it.
        def messages(first: str, then: str) -> list[str]:
            program = (
                "from valgebra import ValidationError\n"
                "from valgebra_jsonschema import compile_schema\n"
                f"for low, high in (({first}), ({then})):\n"
                "    try:\n"
                "        compile_schema({'minimum': low, 'maximum': high}).validate(3)\n"
                "    except ValidationError as exc:\n"
                "        print(exc.message)\n"
            )
            ran = subprocess.run(  # noqa: S603 - this interpreter, a fixed program
                [sys.executable, "-c", program],
                capture_output=True,
                text=True,
                encoding="locale",
                check=True,
            )
            return ran.stdout.splitlines()

        read = messages("0.0, 1.0", "0, 1") + messages("0, 1", "0.0, 1.0")
        assert len(read) == 4
        assert len(set(read)) == 1, read
        assert ">= 0 and <= 1" in read[0]

    def test_an_integral_float_bound_is_built_as_its_integer(self):
        # In this process, on a bound no other test builds: the float spelling would read
        # `>= 7919.0` here, as it did in whichever process built it first.
        for schema, value in (({"minimum": 7919.0}, 0), ({"maximum": -7919.0}, 1)):
            with pytest.raises(ValidationError) as caught:
                compile_schema(schema).validate(value)
            assert "7919 " in caught.value.message
            assert "7919.0" not in caught.value.message

    def test_a_recursive_reference_compiles_to_its_fixpoint(self):
        tree = {
            "$defs": {
                "node": {
                    "type": "object",
                    "properties": {"kids": {"type": "array", "items": {"$ref": "#/$defs/node"}}},
                }
            },
            "$ref": "#/$defs/node",
        }
        s = compile_schema(tree)
        assert s.is_valid({"kids": [{"kids": []}, {}]})
        assert not s.is_valid({"kids": [1]})


_INT = {"type": "integer"}
_STR = {"type": "string"}
_UNIQUE = {"uniqueItems": True}
_UNIQUE_LIST = {"type": "array", "uniqueItems": True}
_ANY_INT = {"contains": _INT, "minContains": 0}
_WORD = {"type": "string", "pattern": "^d_$"}
_EVALUATES_A = {"properties": {"a": True}}
_ALL_WORDS = {
    "pattern": "^a",
    "minLength": 1,
    "maxLength": 3,
    "type": "string",
    "title": "t",
    "description": "d",
}


class TestEmbeddedResources:
    def test_an_embedded_id_with_nothing_resolving_inside_is_an_annotation(self):
        # A base URI matters to the references inside its resource; with none, the resource
        # means what its keywords mean.
        schema = {"properties": {"a": {"$id": "#/properties/a", "type": "string", "minLength": 2}}}
        compiled = compile_schema(schema)
        assert compiled.is_valid({"a": "ab"})
        assert not compiled.is_valid({"a": "a"})

    def test_an_embedded_id_declaring_a_dialect_not_read_is_refused(self):
        resource = {"$id": "http://example.com/a", "$schema": "http://example.com/dialect"}
        with pytest.raises(Unsupported, match="declares another dialect"):
            compile_schema({"properties": {"a": resource}})

    def test_a_reference_resolves_against_the_resource_it_sits_in(self):
        resource = {"$id": "http://example.com/a", "$ref": "#/$defs/b", "$defs": {"b": _INT}}
        s = compile_schema({"$defs": {"b": _STR}, "properties": {"a": resource}})
        assert s.is_valid({"a": 1})
        assert not s.is_valid({"a": "1"})

    def test_an_anchor_names_its_schema_within_its_resource(self):
        schema = {
            "$defs": {
                "a": {"$id": "http://example.com/a", "$defs": {"n": {"$anchor": "n", **_INT}}}
            },
            "$ref": "http://example.com/a#n",
        }
        assert compile_schema(schema).is_valid(1)
        assert not compile_schema(schema).is_valid("1")
        with pytest.raises(Unsupported, match="no anchor"):
            compile_schema({**schema, "$ref": "http://example.com/a#m"})
        with pytest.raises(Unsupported, match="no anchor"):
            compile_schema({**schema, "$ref": "#n"})

    def test_an_anchored_schema_reads_its_references_in_its_resource(self):
        anchored = {"$anchor": "n", "$ref": "#/$defs/z"}
        resource = {"$id": "http://example.com/e", "$defs": {"z": _INT, "n": anchored}}
        schema = {"$defs": {"z": _STR, "e": resource}, "$ref": "http://example.com/e#n"}
        assert compile_schema(schema).is_valid(1)
        assert not compile_schema(schema).is_valid("1")

    def test_a_predicate_inside_a_resource_reads_its_references_there(self):
        # Five patterns are a predicate, whose subschemas compile again at membership time
        # when they hold the placeholder of the fixpoint `t`: in `e`, `#/$defs/t` is `e`'s.
        patterns = {f"^{c}": {"$ref": "#/$defs/t"} for c in "abcde"}
        t = {"type": "object", "patternProperties": patterns}
        resource = {"$id": "http://example.com/e", "$defs": {"t": t}, "$ref": "#/$defs/t"}
        schema = {"$defs": {"t": _STR, "e": resource}, "$ref": "#/$defs/e"}
        compiled = compile_schema(schema)
        assert compiled.is_valid({"a": {"b": {}}})
        assert not compiled.is_valid({"a": "x"})

    def test_a_fragment_alone_keeps_a_base_urljoin_does_not_join(self):
        schema = {"$id": "urn:example:root", "$defs": {"n": {"$anchor": "n", **_INT}}, "$ref": "#n"}
        assert compile_schema(schema).is_valid(1)
        assert not compile_schema(schema).is_valid("1")

    def test_a_document_naming_no_id_resolves_its_references_without_a_join(self):
        # Its base is empty, and `urljoin` leaves a reference as written against it, so `_join`
        # answers before the kept joins, which the compile neither reads nor adds to.
        before = schema_module._joined.cache_info()
        schema = {"$defs": {"a": {"$id": "urn:example:a", **_INT}}, "$ref": "urn:example:a"}
        assert compile_schema(schema).is_valid(1)
        assert not compile_schema(schema).is_valid("1")
        after = schema_module._joined.cache_info()
        assert (after.hits, after.misses) == (before.hits, before.misses)

    def test_a_pointer_through_an_embedded_id_reaches_its_schema(self):
        schema = {
            "$defs": {"s": {"$id": "http://example.com/s", "properties": {"n": _INT}}},
            "$ref": "#/$defs/s/properties/n",
        }
        assert compile_schema(schema).is_valid(1)
        assert not compile_schema(schema).is_valid("1")

    def test_a_reference_to_another_document_is_refused(self):
        with pytest.raises(Unsupported, match="does not hold"):
            compile_schema({"$ref": "http://example.com/other.json"})

    def test_an_older_drafts_id_fragment_is_an_anchor(self):
        schema = {
            "$schema": "http://json-schema.org/draft-07/schema#",
            "definitions": {"n": {"$id": "#n", **_INT}},
            "$ref": "#n",
        }
        assert compile_schema(schema).is_valid(1)
        assert not compile_schema(schema).is_valid("1")


def _keyed(key, value):
    return {"properties": {key: {"const": value}}, "required": [key]}


class TestUnevaluated:
    @pytest.mark.parametrize(
        ("schema", "admitted", "refused"),
        [
            ({"properties": {"a": {}}}, [{"a": 1}, {}], [{"b": 1}]),
            (
                {
                    "$defs": {"x": {"properties": {"b": {}}}},
                    "allOf": [{"properties": {"a": {}}}],
                    "$ref": "#/$defs/x",
                },
                [{"a": 1, "b": 1}],
                [{"c": 1}],
            ),
            ({"anyOf": [_keyed("a", 1), _keyed("b", 1)]}, [{"a": 1, "b": 1}], [{"a": 1, "b": 2}]),
            ({"oneOf": [_keyed("a", 1), _keyed("b", 1)]}, [{"a": 1}], [{"a": 1, "c": 1}]),
            (
                # The first branch names `b` and `c`, and evaluates them only where it holds.
                {
                    "oneOf": [
                        {**_keyed("a", 1), "properties": {"a": {"const": 1}, "b": {}, "c": {}}},
                        {"properties": {"c": {}}, "required": ["c"]},
                    ]
                },
                [{"c": 1}, {"a": 1, "b": 1}],
                [{"c": 1, "b": 1}],
            ),
            ({"patternProperties": {"^x": {}}}, [{"x1": 1}], [{"y": 1}]),
            (
                {
                    "if": _keyed("k", "x"),
                    "then": {"properties": {"t": {}}},
                    "else": {"properties": {"e": {}}},
                },
                [{"k": "x", "t": 1}, {"e": 1}],
                [{"k": "x", "e": 1}, {"k": "y", "e": 1}],
            ),
            (
                # `else` names `k`, which it evaluates only where `if` fails.
                {
                    "if": _keyed("k", "x"),
                    "then": {"properties": {"t": {}}},
                    "else": {"properties": {"e": {}, "k": {}}},
                },
                [{"k": "y", "e": 1}],
                [{"k": "x", "e": 1}, {"k": "y", "t": 1}],
            ),
            ({"not": _keyed("a", 2)}, [{}], [{"a": 1}]),
            (
                {"properties": {"a": {}}, "dependentSchemas": {"a": {"properties": {"b": {}}}}},
                [{"a": 1, "b": 1}],
                [{"b": 1}],
            ),
            (
                {"properties": {"a": {}}, "dependencies": {"a": {"properties": {"b": {}}}}},
                [{"a": 1, "b": 1}],
                [{"b": 1}],
            ),
            ({"allOf": [{"unevaluatedProperties": True}]}, [{"x": 1}], []),
        ],
    )
    def test_a_key_is_evaluated_where_a_holding_subschema_names_it(self, schema, admitted, refused):
        s = compile_schema({**schema, "unevaluatedProperties": False})
        assert [s.is_valid(v) for v in admitted] == [True] * len(admitted)
        assert [s.is_valid(v) for v in refused] == [False] * len(refused)

    @pytest.mark.parametrize(
        ("schema", "admitted", "refused"),
        [
            (
                {"anyOf": [{"$ref": "#/$defs/a"}], "properties": {}},
                [{"a": 1}],
                [{"b": 1}],
            ),
            (
                {"properties": {"k": True}, "dependentSchemas": {"k": {"$ref": "#/$defs/a"}}},
                [{"k": 1, "a": 1}],
                [{"a": 1}],
            ),
        ],
        ids=["anyOf", "dependentSchemas"],
    )
    def test_a_key_a_subschema_evaluates_through_a_reference_is_evaluated(
        self, schema, admitted, refused
    ):
        defs = {"a": {"properties": {"a": True}}}
        s = compile_schema({"$defs": defs, **schema, "unevaluatedProperties": False})
        assert [s.is_valid(v) for v in admitted] == [True] * len(admitted)
        assert [s.is_valid(v) for v in refused] == [False] * len(refused)

    def test_an_array_inside_its_prefix_is_evaluated_at_every_length(self):
        s = compile_schema({"prefixItems": [_STR, _STR], "unevaluatedItems": False})
        assert [s.is_valid(v) for v in ([], ["a"], ["a", "b"])] == [True, True, True]
        assert not s.is_valid(["a", "b", "c"])

    def test_an_item_a_contains_through_a_reference_holds_is_evaluated(self):
        s = compile_schema(
            {
                "$defs": {"n": {"type": "integer"}},
                "contains": {"$ref": "#/$defs/n"},
                "unevaluatedItems": False,
            }
        )
        assert s.is_valid([1, 2])
        assert not s.is_valid([1, "a"])

    def test_sixty_four_cases_are_read(self):
        # Six `oneOf`s of two branches each are 64 cases, the most an `unevaluated*` reads.
        s = compile_schema(
            {
                "allOf": [{"oneOf": [_keyed("a", 1), _keyed("b", 1)]}] * 6,
                "unevaluatedProperties": False,
            }
        )
        assert s.is_valid({"a": 1})
        assert not s.is_valid({"a": 1, "c": 1})

    def test_a_key_an_if_and_its_branches_evaluate_through_references_is_evaluated(self):
        defs = {
            "k": {"properties": {"k": {"const": 1}}, "required": ["k"]},
            "a": {"properties": {"a": True}},
            "b": {"properties": {"b": True}},
        }
        s = compile_schema(
            {
                "$defs": defs,
                "if": {"$ref": "#/$defs/k"},
                "then": {"$ref": "#/$defs/a"},
                "else": {"$ref": "#/$defs/b"},
                "unevaluatedProperties": False,
            }
        )
        assert [s.is_valid(v) for v in ({"k": 1, "a": 1}, {"b": 1})] == [True, True]
        refused = ({"k": 1, "b": 1}, {"a": 1}, {"k": 2, "b": 1})
        assert [s.is_valid(v) for v in refused] == [False, False, False]

    def test_a_contains_is_decided_against_one_whose_items_its_items_need_not_be(self):
        # `[1, "a"]` holds an integer beside a string: in the first set, not the second.
        some = compile_schema({"contains": _INT})
        every = compile_schema({"contains": _INT, "items": _INT})
        assert some.relation_to(every) == "not_subset"
        assert every.relation_to(some) == "subset"

    @pytest.mark.parametrize(
        ("family", "kind", "bare"), [("array", ARRAY, list), ("object", OBJECT, dict)]
    )
    def test_a_guard_complements_the_bare_kind_and_folds_over_the_whole_one(
        self, family, kind, bare
    ):
        # A value is outside `~list` with none of its items read, and outside `~[JSON]` with all.
        refined = Validator(Annotated[bare, MinLen(1)])
        assert Compiler({}).guard(family, refined) == union(complement(bare), refined)
        assert Compiler({}).guard(family, kind) == anything

    @pytest.mark.parametrize("schema", [{"contains": _INT}, {"type": "array", "contains": _INT}])
    def test_a_list_holding_a_value_that_is_no_json_value_is_outside_a_contains(self, schema):
        s = compile_schema(schema)
        assert s.is_valid([1])
        assert not s.is_valid([1, (1,)])
        assert not compile_schema({"not": schema}).is_valid([(1,), "a"])

    def test_unique_items_are_named_as_the_opaque_keyword(self):
        compiler = Compiler({"uniqueItems": True})
        s = compiler.compile(compiler.root)
        assert compiler.opaque == {"uniqueItems"}
        assert s.is_valid([1, 2])
        assert not s.is_valid([1, 1.0])

    @pytest.mark.parametrize("more", [-1, 0, 1])
    def test_items_are_one_json_value_however_many_stand_beside_them(self, more, monkeypatch):
        # Up to a bound the items are compared as they stand, and past it, or where two are equal
        # in Python, by their keys: `1` is `1.0` and no `true`, and a tuple is no list.
        keyed = []
        monkeypatch.setattr(schema_module, "json_key", lambda v: keyed.append(v) or json_key(v))
        rest = [{"k": i} for i in range(schema_module._COMPARED + more - 2)]
        unique = schema_module._unique
        assert unique([*rest, [1], [2]])
        assert bool(keyed) is (more > 0)
        assert unique([*rest, [1], [True]])
        assert unique([*rest, [1], (1,)])
        assert not unique([*rest, [1], [1.0]])
        # Two equal in Python are settled by their own two keys, and no other item's.
        keyed.clear()
        assert not unique([*rest, {"k": 0}, [1]])
        assert (len(keyed) < len(rest)) is (more <= 0)

    @pytest.mark.parametrize(
        ("items", "unique"),
        [
            ([1, True], True),
            ([0, False, 0.5], True),
            ([True, False, "", None], True),
            ([True, 1, True], False),
            ([True, 1, 1.0], False),
            ([False, "a", "a"], False),
        ],
    )
    def test_a_boolean_beside_plain_items_is_no_number(self, items, unique, monkeypatch):
        monkeypatch.setattr(schema_module, "json_key", None)
        assert schema_module._unique(items) is unique

    def test_an_item_that_refuses_to_be_compared_is_read_by_its_key(self):
        class Refusing:
            __hash__ = None

            def __eq__(self, other: object) -> bool:
                raise RuntimeError

        assert schema_module._unique([Refusing(), Refusing()])
        assert not schema_module._unique([Refusing(), [1], [1]])

    def test_the_set_of_unique_items_is_built_once_for_the_values_items_names(self):
        # Beside two `items` of one type the keyword is one set, and `items` narrows what the
        # predicate is known to refuse to lists those `items` admit.
        def keyword(items: object) -> Validator[Any]:
            return compile_schema({"uniqueItems": True, "items": items})

        assert keyword({"type": "string"}) == keyword({"type": "string", "title": "t"})
        twice = [[""] * 2, [0] * 2, [None] * 2]
        for items, inside in (({"type": "string"}, [False]), ({"enum": ["", 0]}, [False, False])):
            assert [keyword(items).is_valid(v) for v in twice[: len(inside)]] == inside
        both = compile_schema({"type": "array", "uniqueItems": True, "items": {"type": ["string"]}})
        assert not both.is_valid(["a", "a"])
        assert both.is_valid(["a", "b"])

    def test_a_count_of_contained_items_is_named_as_the_opaque_keyword_pair(self):
        compiler = Compiler({"contains": _INT, "minContains": 2})
        s = compiler.compile(compiler.root)
        assert compiler.opaque == {"minContains/maxContains"}
        assert s.is_valid([1, 2])
        assert not s.is_valid([1, "a"])

    def test_an_item_is_evaluated_by_a_prefix_or_a_contains(self):
        s = compile_schema(
            {"prefixItems": [_STR], "contains": {"const": 9}, "unevaluatedItems": False}
        )
        assert s.is_valid(["a", 9])
        assert s.is_valid(["a", 9, 9])
        assert not s.is_valid(["a", 9, 1])

    @pytest.mark.parametrize(
        "schema",
        [
            # The keyword first, so its walk meets the cycle before valgebra's build does.
            {"unevaluatedItems": False, "$defs": {"x": {"$ref": "#/$defs/x"}}, "$ref": "#/$defs/x"},
            # Seven `oneOf`s of two branches each are 128 cases, past the 64 an `unevaluated*`
            # reads.
            {
                "allOf": [{"oneOf": [_keyed("a", 1), _keyed("b", 1)]}] * 7,
                "unevaluatedProperties": False,
            },
        ],
    )
    def test_too_many_cases_or_a_reference_to_itself_is_refused(self, schema):
        with pytest.raises(Unsupported, match="unevaluated"):
            compile_schema(schema)

    def test_a_product_by_the_case_of_no_condition_is_the_other_list_as_it_stands(self):
        # `_NOTHING` is the product's identity: on either side the other list is returned,
        # equal to the one built pair by pair.
        evaluated = schema_module.Evaluated(names=frozenset({"a"}), prefix=2)
        cases: list[schema_module.Case] = [([OBJECT], evaluated), ([ARRAY], evaluated)]
        nothing = schema_module._NOTHING
        assert schema_module._product(cases, [nothing]) is cases
        assert schema_module._product([nothing], cases) is cases
        assert schema_module._product(cases, [([], schema_module.Evaluated())]) is cases
        built = schema_module._product(cases, [([JSON], schema_module.Evaluated(prefix=3))])
        assert built == [
            ([OBJECT, JSON], replace(evaluated, prefix=3)),
            ([ARRAY, JSON], replace(evaluated, prefix=3)),
        ]

    def test_a_relation_reads_the_unevaluated_keys(self):
        named = {"properties": {"a": {}}}
        s = compile_schema({**named, "unevaluatedProperties": False})
        assert s.is_equivalent(compile_schema({**named, "additionalProperties": False}))


def test_definitions_naming_each_other_past_valgebras_limit_are_refused_in_its_words():
    # Fifteen that name three others each write out more than the 128 fixpoints one set holds.
    named = {
        str(at): {"prefixItems": [{"$ref": f"#/$defs/{(at * 7 + to) % 15}"} for to in (1, 4, 7)]}
        for at in range(15)
    }
    words = r"^valgebra refuses the schema: \$ref '.*': schema holds too many recursive definitions"
    with pytest.raises(Unsupported, match=words):
        compile_schema({"$ref": "#/$defs/0", "$defs": named})


def test_each_definition_is_walked_once(monkeypatch):
    rng = random.Random("components")
    read_cycles, walked = Compiler._read_cycles, []
    monkeypatch.setattr(
        Compiler, "_read_cycles", lambda c, *a: (walked.append(a[0]), read_cycles(c, *a))[1]
    )
    for _ in range(400):
        size = rng.randrange(1, 9)
        edges = [rng.choices(range(size), k=rng.choice([0, 1, 1, 2])) for _ in range(size)]
        items = [{"prefixItems": [{"$ref": f"#/$defs/{to}"} for to in named]} for named in edges]
        compiler = Compiler({"$defs": {str(at): one for at, one in enumerate(items)}})
        # What each leads to, by as many steps as there are definitions.
        led = [set(named) for named in edges]
        for _ in range(size):
            led = [set(to).union(*(led[one] for one in to)) for to in led]
        walked.clear()
        answered: set[int] = set()
        order = rng.sample(range(size), size)
        assert [compiler._reaches_itself(items[at], "") for at in order] == [
            at in led[at] for at in order
        ]
        # A walk answers for every definition it leads to, and one that names none but itself and
        # ones answered needs none.
        for at in order:
            if at not in answered and not answered.union({at}).issuperset(edges[at]):
                assert walked.pop(0) == (id(items[at]), "")
                answered |= led[at]
            answered.add(at)
        assert walked == []


class TestDynamicReferences:
    def test_a_dynamic_reference_one_schema_object_anchors_is_a_reference(self):
        schema = {
            "$dynamicAnchor": "node",
            "type": "object",
            "properties": {"next": {"$dynamicRef": "#node"}, "v": _INT},
        }
        s = compile_schema(schema)
        assert s.is_valid({"next": {"next": {"v": 1}}})
        assert not s.is_valid({"next": {"v": "1"}})

    # A fragment names an anchor percent-decoded, as a `$ref` reads it.
    @pytest.mark.parametrize("fragment", ["node", "n%6Fde"])
    def test_a_dynamic_reference_reaches_the_outermost_anchor_in_scope(self, fragment):
        # The draft 2020-12 release notes' tree, and the strict tree extending it.
        tree = {
            "$id": "http://example.com/tree",
            "$dynamicAnchor": "node",
            "type": "object",
            "properties": {"data": True, "children": {"items": {"$dynamicRef": f"#{fragment}"}}},
        }
        strict = {
            "$id": "http://example.com/strict",
            "$dynamicAnchor": "node",
            "$ref": "tree",
            "unevaluatedProperties": False,
        }
        s = compile_schema(strict, documents={"http://example.com/tree": tree})
        assert s.is_valid({"children": [{"data": 1}]})
        assert not s.is_valid({"children": [{"daat": 1}]})
        # Compiled as itself, the tree has the strict one in no scope.
        loose = compile_schema(tree, documents={"http://example.com/strict": strict})
        assert loose.is_valid({"children": [{"daat": 1}]})

    def test_an_embedded_resource_is_kept_for_the_scope_entering_it(self):
        # `t` and the resource around it set one anchor: reached directly, `t` binds it;
        # reached through `p`, `p` does, and the two sets are not one.
        p = {
            "$id": "http://example.com/p",
            "$dynamicAnchor": "z",
            "type": "object",
            "properties": {"viaP": {"$ref": "t"}},
            "$defs": {
                "t": {"$id": "t", "$dynamicAnchor": "z", "properties": {"n": {"$dynamicRef": "#z"}}}
            },
        }
        root = {
            "properties": {
                "direct": {"$ref": "http://example.com/t"},
                "viaP": {"$ref": "http://example.com/p"},
            }
        }
        s = compile_schema(root, documents={"http://example.com/p": p})
        assert s.is_valid({"direct": {"n": 1}})
        assert s.is_valid({"viaP": {"viaP": {"n": {}}}})
        assert not s.is_valid({"viaP": {"viaP": {"n": 1}}})

    def test_unevaluated_cases_enter_the_resources_on_the_way_to_a_dynamic_reference(self):
        a = {
            "$id": "http://example.com/a",
            "$defs": {"x": {"$dynamicAnchor": "x", "properties": {"fromA": True}}},
            "$ref": "b",
        }
        b = {
            "$id": "http://example.com/b",
            "$defs": {"x": {"$dynamicAnchor": "x", "properties": {"fromB": True}}},
            "$dynamicRef": "#x",
        }
        root = {"$ref": "http://example.com/a", "unevaluatedProperties": False}
        documents = {"http://example.com/a": a, "http://example.com/b": b}
        s = compile_schema(root, documents=documents)
        assert s.is_valid({"fromA": 1})
        assert not s.is_valid({"fromB": 1})

    def test_a_cycle_only_the_scope_closes_is_a_fixpoint(self):
        # No `$ref` reaches `r` again; the `$dynamicRef` in `b` does, under r's binding.
        b = {
            "$id": "http://example.com/b",
            "$defs": {"leaf": {"$dynamicAnchor": "x", **_STR}},
            "properties": {"next": {"$dynamicRef": "#x"}},
        }
        r = {"$id": "http://example.com/r", "$dynamicAnchor": "x", "$ref": "b", "type": "object"}
        documents = {"http://example.com/b": b}
        for by_predicate in (False, True):
            s = Compiler(r, by_predicate=by_predicate, documents=documents).compile(r)
            assert s.is_valid({"next": {"next": {}}})
            assert not s.is_valid({"next": {"next": "a"}})
            # Entered by the `$dynamicRef`, the set is the fixpoint, and holds JSON values alone.
            n = {"$dynamicAnchor": "x", "$ref": "b"}
            root = {"$id": "http://example.com/r", "$defs": {"n": n}, "$dynamicRef": "#x"}
            s = Compiler(root, by_predicate=by_predicate, documents=documents).compile(root)
            assert s.relation_to(JSON) == "subset"

    @pytest.mark.parametrize("by_predicate", [False, True])
    @pytest.mark.parametrize("keyword", ["allOf", "anyOf", "oneOf"])
    def test_a_loop_only_the_scope_closes_is_refused_in_every_reading(self, keyword, by_predicate):
        # The root applies `b` to the instance, and `b` the root, which the scope binds.
        anchored = {"$defs": {"x": {"$dynamicAnchor": "n"}}}
        root = {
            "$id": "https://example.com/r",
            "$dynamicAnchor": "n",
            keyword: [{"$ref": "b"}, {"minimum": 1}],
            "$defs": {"b": {"$id": "b", "$dynamicRef": "#n", **anchored}},
        }
        words = (
            r"^\$(dynamicR|r)ef '[#bn]+' reaches itself at one instance, with no property or item"
        )
        with pytest.raises(Unsupported, match=words):
            Compiler(root, by_predicate=by_predicate).compile(root)
        # With a property between, each turn reads a smaller value, and the check ends.
        guarded = {**root, "$defs": {"b": {"$id": "b", "properties": {"k": {"$dynamicRef": "#n"}}}}}
        guarded["$defs"]["b"] |= anchored
        nested = Compiler(guarded, by_predicate=by_predicate).compile(guarded)
        whole = jsonschema.Draft202012Validator(guarded)
        for value in (0, 1, "a", {}, {"k": 0}, {"k": {"k": 1}}, {"k": {"k": 0}}):
            assert nested.is_valid(value) == whole.is_valid(value), value

    def test_a_dynamic_reference_whose_anchor_no_entered_resource_binds_is_a_reference(self):
        # Two resources set `x`, so the reference reads the dynamic scope; the root sets no
        # dynamic anchor, and the scope binds none, so `a`'s anchor stands.
        schema = {
            "$defs": {
                "a": {"$id": "http://example.com/a", "$dynamicAnchor": "x", **_STR},
                "b": {"$id": "http://example.com/b", "$dynamicAnchor": "x", **_INT},
            },
            "$dynamicRef": "http://example.com/a#x",
        }
        s = compile_schema(schema)
        assert s.is_valid("s")
        assert not s.is_valid(1)

    def test_a_dynamic_anchor_names_its_schema_as_a_plain_one(self):
        schema = {"$defs": {"n": {"$dynamicAnchor": "n", **_INT}}, "$ref": "#n"}
        assert compile_schema(schema).is_valid(1)
        assert not compile_schema(schema).is_valid("1")

    def test_a_dynamic_reference_through_a_pointer_is_a_reference(self):
        schema = {"$defs": {"n": _INT}, "$dynamicRef": "#/$defs/n"}
        assert compile_schema(schema).is_valid(1)
        assert not compile_schema(schema).is_valid("1")

    def test_a_dynamic_reference_resolves_against_the_base_of_its_own_object(self):
        # `#m` from `a` names a's dynamic anchor, not the root's plain one.
        a = {
            "$id": "http://e/a",
            "$defs": {"m": {"$dynamicAnchor": "m", **_INT}},
            "$dynamicRef": "#m",
        }
        root = {
            "$id": "http://e/root",
            "$defs": {"m": {"$anchor": "m", **_STR}},
            "properties": {"a": a},
        }
        s = compile_schema(root)
        assert s.is_valid({"a": 1})
        assert not s.is_valid({"a": "s"})

    def test_a_dynamic_reference_through_a_pointer_holding_a_hash_reads_no_scope(self):
        # The fragment is the pointer after the first `#`; the anchor its target sets is
        # named `y`, which the pointer is not, so the scope binding `y` to `r` is not read.
        inside = {"$id": "http://e/e", "$defs": {"x#y": {"$dynamicAnchor": "y", **_STR}}}
        root = {
            "$defs": {"r": {"$dynamicAnchor": "y", **_INT}, "e": inside},
            "$dynamicRef": "http://e/e#/$defs/x#y",
        }
        s = compile_schema(root)
        assert s.is_valid("s")
        assert not s.is_valid(1)

    def test_a_reference_to_a_dynamic_anchor_reads_no_scope(self):
        # The release notes' tree, its `$dynamicRef` a `$ref`: under the strict tree the
        # children stay the tree's own.
        tree = {
            "$id": "http://example.com/tree",
            "$dynamicAnchor": "node",
            "type": "object",
            "properties": {"data": True, "children": {"items": {"$ref": "#node"}}},
        }
        strict = {
            "$id": "http://example.com/strict",
            "$dynamicAnchor": "node",
            "$ref": "tree",
            "unevaluatedProperties": False,
        }
        s = compile_schema(strict, documents={"http://example.com/tree": tree})
        assert s.is_valid({"children": [{"daat": 1}]})
        assert not s.is_valid({"daat": 1})

    @pytest.mark.parametrize(
        "schema",
        [
            {"$defs": {"d": _WORD}, "$dynamicRef": "#/$defs/d"},
            {"$defs": {"d": {"$dynamicAnchor": "a", **_WORD}}, "$dynamicRef": "#a"},
            {
                "$defs": {
                    "a": {"$id": "http://e/a", "$dynamicAnchor": "x", **_WORD},
                    "b": {"$id": "http://e/b", "$dynamicAnchor": "x", **_INT},
                },
                "$dynamicRef": "http://e/a#x",
            },
            {
                "$id": "http://e/r",
                "$defs": {
                    "bound": {"$dynamicAnchor": "x", **_WORD},
                    "a": {"$id": "http://e/a", "$dynamicAnchor": "x", **_INT},
                },
                "$dynamicRef": "http://e/a#x",
            },
        ],
        ids=[
            "a pointer",
            "an anchor set once",
            "an anchor no entered resource binds",
            "an anchor the scope binds elsewhere",
        ],
    )
    def test_a_dynamic_target_that_does_not_reach_itself_reads_as_a_references(self, schema):
        # Read by predicate, a reference to a definition that does not reach itself is a
        # predicate over the definition's set, whichever schema the scope binds its anchor to.
        compiler = Compiler(schema, by_predicate=True)
        s = compiler.compile(schema)
        assert compiler.opaque == {"$ref"}
        assert s.is_valid("d_")
        assert not s.is_valid("e_")

    def test_a_dynamic_reference_to_an_anchor_set_once_compiles_what_its_ref_does(self):
        # A name one schema object sets needs no scope, so nothing is compiled again to keep one.
        held = {"$defs": {"d": {"$dynamicAnchor": "a", **_WORD}}, "properties": {"p": _INT}}
        counts = []
        for keyword in ("$ref", "$dynamicRef"):
            compiler = Compiler(schema := {**held, keyword: "#a"})
            compiler.compile(schema)
            counts.append(compiler.compiled)
        assert counts[0] == counts[1]

    def test_unevaluated_properties_read_what_a_dynamic_reference_evaluates(self):
        target = {"$dynamicAnchor": "n", "properties": {"a": {}}}
        schema = {"$defs": {"n": target}, "$dynamicRef": "#n", "unevaluatedProperties": False}
        s = compile_schema(schema)
        assert s.is_valid({"a": 1})
        assert not s.is_valid({"b": 1})


class TestDocuments:
    def test_a_reference_reaches_a_supplied_document(self):
        documents = {"http://example.com/s.json": {"$defs": {"n": _INT}}}
        s = compile_schema({"$ref": "http://example.com/s.json#/$defs/n"}, documents=documents)
        assert s.is_valid(1)
        assert not s.is_valid("1")

    def test_a_supplied_document_may_be_a_boolean(self):
        for held in (True, False):
            s = compile_schema({"$ref": "http://e.com/b"}, documents={"http://e.com/b": held})
            assert s.is_valid(1) is held

    def test_an_anchor_in_a_supplied_document_names_its_schema(self):
        documents = {"http://example.com/s.json": {"$defs": {"n": {"$anchor": "n", **_INT}}}}
        s = compile_schema({"$ref": "http://example.com/s.json#n"}, documents=documents)
        assert s.is_valid(1)
        assert not s.is_valid("1")

    def test_a_predicate_compiled_again_reads_its_references_where_it_sits(self):
        # Five patterns are a predicate; its subschemas reach `t` again, so it is compiled again
        # at membership, under `t`'s base, where `#/$defs/n` names t's integers.
        value = {"anyOf": [{"$ref": "#"}, {"$ref": "#/$defs/n"}]}
        t = {
            "$id": "http://e/t",
            "$defs": {"n": _INT},
            "type": "object",
            "patternProperties": {f"^{c}": value for c in "abcde"},
        }
        s = compile_schema({"$defs": {"t": t, "n": _STR}, "$ref": "#/$defs/t"})
        assert [s.is_valid(v) for v in ({"a": 1}, {"a": {"b": 2}})] == [True, True]
        assert [s.is_valid(v) for v in ({"a": "s"}, {"a": {"b": "s"}})] == [False, False]

    def test_a_predicate_compiled_again_reaches_the_supplied_documents(self):
        # Five patterns are a predicate, compiled again at membership time around `t`.
        value = {"anyOf": [{"$ref": "#/$defs/t"}, {"$ref": "http://example.com/n.json"}]}
        t = {"type": "object", "patternProperties": {f"^{c}": value for c in "abcde"}}
        documents = {"http://example.com/n.json": _INT}
        s = compile_schema({"$defs": {"t": t}, "$ref": "#/$defs/t"}, documents=documents)
        assert s.is_valid({"a": {"b": 1}})
        assert not s.is_valid({"a": "x"})

    def test_a_supplied_documents_references_resolve_against_its_uri(self):
        documents = {
            "http://example.com/a/s.json": {"$ref": "t.json"},
            "http://example.com/a/t.json": _INT,
            "http://example.com/t.json": _STR,
        }
        s = compile_schema({"$ref": "http://example.com/a/s.json"}, documents=documents)
        assert s.is_valid(1)
        assert not s.is_valid("1")

    def test_two_documents_naming_each_other_are_a_fixpoint(self):
        documents = {
            "http://example.com/a.json": {
                "type": "object",
                "properties": {"b": {"$ref": "b.json"}},
            },
            "http://example.com/b.json": {
                "type": "object",
                "properties": {"a": {"$ref": "a.json"}},
            },
        }
        s = compile_schema({"$ref": "http://example.com/a.json"}, documents=documents)
        assert s.is_valid({"b": {"a": {"b": {}}}})
        assert not s.is_valid({"b": {"a": 1}})

    def test_a_document_declaring_no_dialect_is_read_in_the_compiled_ones(self):
        draft4 = "http://json-schema.org/draft-04/schema#"
        documents = {"http://example.com/m.json": {"maximum": 3, "exclusiveMaximum": True}}
        schema = {"$schema": draft4, "$ref": "http://example.com/m.json"}
        s = compile_schema(schema, documents=documents)
        assert s.is_valid(2)
        assert not s.is_valid(3)

    def test_a_document_supplied_at_the_compiled_ones_uri_is_not_read(self):
        # The second `#/$defs/a` follows an anchor reference, which builds the index of
        # resources; the compiled document names its URI on both sides of it.
        uri = "http://example.com/root"
        root = {
            "$id": uri,
            "$defs": {"a": _STR, "b": {"$anchor": "b", "type": "null"}},
            "properties": {
                "p": {"$ref": "#/$defs/a"},
                "q": {"$ref": "#b"},
                "r": {"$ref": "#/$defs/a"},
            },
        }
        other = {"$defs": {"a": _INT, "b": {"$anchor": "b", "type": "boolean"}}}
        s = compile_schema(root, documents={uri: other})
        assert [s.is_valid({key: "x"}) for key in ("p", "r")] == [True, True]
        assert [s.is_valid({key: 1}) for key in ("p", "r")] == [False, False]
        assert s.is_valid({"q": None})
        assert not s.is_valid({"q": True})
        other["$defs"]["c"] = {"$anchor": "c"}
        with pytest.raises(Unsupported, match="names no anchor"):
            compile_schema({**root, "properties": {"c": {"$ref": "#c"}}}, documents={uri: other})
        # Nor is an embedded resource of another supplied document that claims the URI.
        nested = {"$defs": {"e": {"$id": uri, "$defs": {"a": _INT}}}}
        properties = {"w": {"$ref": "http://example.com/n"}, "r": {"$ref": "#/$defs/a"}}
        s = compile_schema(
            {**root, "properties": properties}, documents={"http://example.com/n": nested}
        )
        assert s.is_valid({"r": "x"})
        assert not s.is_valid({"r": 1})

    def test_a_uri_two_schema_objects_of_one_document_claim_names_neither(self):
        # Draft 2020-12 asks for an error where two schemas claim one URI (section 9.1.2),
        # and `jsonschema` reads either, by the order Python's string hashing gives its
        # keywords. A pointer to either names a location, and compiles.
        base = "http://example.com/"
        defs = {"one": {"$id": base + "a", **_STR}, "two": {"$id": base + "a", **_INT}}
        root = {"$id": base + "root", "$defs": defs}
        with pytest.raises(Unsupported, match="two schema objects of one document claim"):
            compile_schema({**root, "properties": {"x": {"$ref": base + "a"}}})
        s = compile_schema({**root, "properties": {"x": {"$ref": "#/$defs/one"}}})
        assert s.is_valid({"x": "s"})
        assert not s.is_valid({"x": 1})
        # Of two documents, the first read names the URI: the supplied one.
        one = {"$id": base + "root", "$defs": {"one": defs["one"]}}
        x = {"properties": {"x": {"$ref": base + "a"}}}
        s = compile_schema({**one, **x}, documents={base + "a": _INT})
        assert s.is_valid({"x": 1})
        assert not s.is_valid({"x": "s"})
        # A supplied document claims the URI it is supplied by.
        claims = {"$defs": {"e": {"$id": base + "a", **_STR}}, **_INT}
        with pytest.raises(Unsupported, match="two schema objects of one document claim"):
            compile_schema({"$id": base + "root", **x}, documents={base + "a": claims})
        # The compiled document names its own URI against an embedded claim of it, on both
        # sides of the index the anchor reference builds.
        own = {
            "$id": base + "root",
            "$defs": {"a": _STR, "e": {"$id": base + "root", "$defs": {"a": _INT}}},
            "properties": {
                "p": {"$ref": "#/$defs/a"},
                "q": {"$ref": "#b"},
                "r": {"$ref": "#/$defs/a"},
            },
        }
        own["$defs"]["b"] = {"$anchor": "b"}
        s = compile_schema(own)
        assert [s.is_valid({key: "x"}) for key in ("p", "r")] == [True, True]
        assert [s.is_valid({key: 1}) for key in ("p", "r")] == [False, False]

    def test_an_anchor_two_schema_objects_of_one_resource_set_names_neither(self):
        defs = {"s": {"$anchor": "s", **_STR}, "t": {"$anchor": "s", **_INT}}
        with pytest.raises(Unsupported, match="two schema objects of its resource set"):
            compile_schema({"$defs": defs, "properties": {"x": {"$ref": "#s"}}})
        assert compile_schema({"$defs": defs}).is_valid({"x": 1})

    def test_a_dynamic_reference_reaching_an_anchor_set_twice_is_refused(self):
        inner = {
            "$id": "http://example.com/inner",
            "$defs": {"n": {"$dynamicAnchor": "n", "type": "null"}},
            "properties": {"v": {"$dynamicRef": "#n"}},
        }
        defs: dict[str, object] = {"a": {"$dynamicAnchor": "n", **_STR}, "inner": inner}
        outer = {
            "$id": "http://example.com/outer",
            "$defs": defs,
            "$ref": "http://example.com/inner",
        }
        s = compile_schema(outer)
        assert s.is_valid({"v": "s"})
        assert not s.is_valid({"v": None})
        defs["b"] = {"$dynamicAnchor": "n", **_INT}
        words = "$dynamicRef '#n' reaches an anchor two schema objects of one resource set"
        with pytest.raises(Unsupported, match=re.escape(words)):
            compile_schema(outer)
        # The binding is a resource's root, claimed twice in the resource its `$id` starts.
        root = {
            "$id": "http://example.com/r",
            "$dynamicAnchor": "n",
            "$defs": {"t": {"$dynamicAnchor": "n", **_INT}, "inner": inner},
            "$ref": "http://example.com/inner",
        }
        with pytest.raises(Unsupported, match=re.escape(words)):
            compile_schema(root)

    def test_a_property_named_schema_in_a_resource_is_a_name(self):
        # A meta-schema declares the property `$schema`, which declares no dialect.
        resource = {"$id": "http://example.com/m", "properties": {"$schema": _STR}}
        s = compile_schema(
            {"$ref": "http://example.com/m"}, documents={"http://example.com/m": resource}
        )
        assert s.is_valid({"$schema": "x"})
        assert not s.is_valid({"$schema": 1})

    def test_a_document_in_a_dialect_not_read_is_refused_only_where_named(self):
        documents = {
            "http://example.com/old.json": {"$schema": "http://json-schema.org/draft-03/schema#"},
            "http://example.com/n.json": _INT,
        }
        assert compile_schema({"$ref": "http://example.com/n.json"}, documents=documents).is_valid(
            1
        )
        words = "names a document refused: $schema 'http://json-schema.org/draft-03/schema#'"
        with pytest.raises(Unsupported, match=re.escape(words)):
            compile_schema({"$ref": "http://example.com/old.json"}, documents=documents)

    def test_a_document_is_supplied_by_its_uri_without_a_fragment(self):
        documents = {"https://example.com/other#": _STR}
        s = compile_schema({"$ref": "https://example.com/other"}, documents=documents)
        assert s.is_valid("a")
        assert not s.is_valid(1)

    def test_the_documents_after_one_at_the_compiled_ones_uri_are_read(self):
        documents = {"https://example.com/root": _INT, "https://example.com/other": _STR}
        s = compile_schema(
            {"$id": "https://example.com/root", "$ref": "other"}, documents=documents
        )
        assert s.is_valid("a")
        assert not s.is_valid(1)

    def test_a_root_with_no_id_reads_its_references_from_its_own_base_once_indexed(self):
        # `#A` builds the index; `#/$defs/x` then names the root's resource through it, and
        # the reference inside `x` resolves against the root's base, not one of its own.
        defs = {"a": {"$anchor": "A"}, "x": {"$ref": "#/$defs/y"}, "y": _STR}
        root = {"$defs": defs, "properties": {"p": {"$ref": "#A"}, "q": {"$ref": "#/$defs/x"}}}
        s = compile_schema(root)
        assert s.is_valid({"q": "s"})
        assert not s.is_valid({"q": 1})

    @pytest.mark.parametrize("keyword", ["$anchor", "$dynamicAnchor"])
    def test_an_anchor_two_documents_set_at_one_uri_is_the_first_reads(self, keyword: str):
        # The supplied document is read first, and an embedded resource of the compiled one
        # claiming its URI and its anchor is of another document: the two are not twice one.
        uri = "https://example.com/other"
        embedded = {"$id": uri, keyword: "A", **_INT}
        root = {"$defs": {"o": embedded}, "$ref": f"{uri}#A"}
        s = compile_schema(root, documents={uri: {keyword: "A", **_STR}})
        assert s.is_valid("a")
        assert not s.is_valid(1)

    def test_a_dynamic_anchor_is_counted_once_however_often_asked(self):
        compiler = Compiler({"$defs": {"n": {"$dynamicAnchor": "n"}}})
        counts = [compiler.dynamic_anchors(name) for name in ("n", "n", "m")]
        assert counts == [1, 1, 0]


class TestContainmentLabels:
    # Pairs of the containment test suite carry a label the specification refutes, in the
    # kinds the results page names; each value here is the witness of one kind.
    def test_the_array_labeled_outside_a_dynamic_reference_is_inside_it(self):
        # The official suite holds `["foo", "bar"]` valid here, where the generator labels
        # it outside: a `$dynamicRef` to a `$dynamicAnchor` of its own resource is the
        # `$ref` it resolves as.
        root = "https://test.json-schema.org/dynamicRef-dynamicAnchor-same-schema/root"
        schema = {
            "$id": root,
            "type": "array",
            "items": {"$dynamicRef": "#items"},
            "$defs": {"foo": {"$dynamicAnchor": "items", "type": "string"}},
        }
        compiled = compile_schema(schema)
        assert compiled.is_valid(["foo", "bar"])
        assert not compiled.is_valid(["foo", 42])
        assert compile_schema({"const": ["foo", "bar"]}).relation_to(compiled) == "subset"

    def test_the_object_labeled_outside_a_not_the_dynamic_scope_reaches_is_inside_it(self):
        # The generator puts the `$ref` of the suite's relative dynamic reference under a
        # `not`, which the reference reaches again: the object the suite holds valid is in.
        root = "https://test.json-schema.org/relative-dynamic-reference/root"
        extended = {"$id": "extended", "$dynamicAnchor": "meta", "type": "object"}
        extended["properties"] = {"bar": {"$ref": "bar"}}
        bar = {"$id": "bar", "type": "object"}
        bar["properties"] = {"baz": {"$dynamicRef": "extended#meta"}}
        schema = {
            "$id": root,
            "$dynamicAnchor": "meta",
            "type": "object",
            "properties": {"foo": {"const": "pass"}},
            "$defs": {"extended": extended, "bar": bar},
            "not": {"$ref": "extended"},
        }
        listed = {"foo": "pass", "bar": {"baz": {"foo": "pass"}}}
        compiled = compile_schema(schema)
        assert compiled.is_valid(listed)
        assert not compiled.is_valid({"bar": {}})
        # The study proves a schema that spells its values out by each value's membership.
        assert constants({"const": listed}) == [listed]

    def test_the_meet_labeled_empty_with_no_not_holds_the_empty_array(self):
        # The generator renames the copy and leaves out the `not` it writes elsewhere.
        def copy(n):
            return {
                "$id": f"https://test{n}.json-schema.org/root",
                "type": "array",
                "items": {"$dynamicRef": f"#items{n}"},
                "$defs": {"foo": {"$dynamicAnchor": f"items{n}", "type": "string"}},
            }

        compiled = compile_schema({"allOf": [copy(""), copy(1)]})
        assert compiled.is_valid([])
        assert compiled.relation_to(nothing) == "not_subset"

    def test_the_meet_labeled_empty_holds_what_a_not_the_dynamic_scope_reaches_refuses(self):
        # The generator meets the suite's relative dynamic reference with a renamed copy whose
        # `not` wraps the copy's `extended`, which the copy's own `$dynamicAnchor` reaches
        # again: `{"bar": {"baz": {}}}` fails `extended1`, its `baz` failing the copy's root.
        def copy(n):
            extended = {"$id": f"extended{n}", "$dynamicAnchor": f"meta{n}", "type": "object"}
            extended["properties"] = {"bar": {"$ref": f"bar{n}"}}
            bar = {"$id": f"bar{n}", "type": "object"}
            bar["properties"] = {"baz": {"$dynamicRef": f"extended{n}#meta{n}"}}
            return {
                "$id": f"https://test{n}.json-schema.org/relative-dynamic-reference/root",
                "$dynamicAnchor": f"meta{n}",
                "type": "object",
                "properties": {"foo": {"const": "pass"}},
                "$defs": {"extended": extended, "bar": bar},
            }

        root, renamed = copy(""), copy(1)
        root["$ref"] = "extended"
        renamed["not"] = {"$ref": "extended1"}
        compiled = compile_schema({"allOf": [root, renamed]})
        assert compiled.is_valid({"bar": {"baz": {}}})
        assert not compiled.is_valid({"bar": {}})
        assert compiled.relation_to(nothing) == "not_subset"

    def test_the_tree_labeled_outside_a_tree_under_not_is_inside_it(self):
        # The `not` around the properties holds of a tree whose nodes hold subtrees that are
        # not trees: each child's own nodes satisfy the properties, so the child fails it.
        node = {
            "$id": "http://localhost:1234/node",
            "type": "object",
            "properties": {"value": {"type": "number"}, "subtree": {"$ref": "tree"}},
            "required": ["value"],
        }
        nodes = {"type": "array", "items": {"$ref": "node"}}
        schema = {
            "$id": "http://localhost:1234/tree",
            "type": "object",
            "required": ["meta", "nodes"],
            "$defs": {"node": node},
            "not": {"properties": {"meta": {"type": "string"}, "nodes": nodes}},
        }
        child = {"meta": "child", "nodes": [{"value": 1.1}, {"value": 1.2}]}
        tree = {"meta": "root", "nodes": [{"value": 1, "subtree": child}]}
        compiled = compile_schema(schema)
        assert compiled.is_valid(tree)
        assert not compiled.is_valid(child)
        assert compile_schema({"const": tree}).relation_to(compiled) != "not_subset"

    def test_the_schema_labeled_universal_leaves_out_a_number(self):
        def tree(n):
            sub = f"#/anyOf/{n}/$defs/sub-item"
            item = {"type": "array", "items": False, "prefixItems": [{"$ref": sub}] * 2}
            defs = {"item": item, "sub-item": {"type": "object", "required": ["foo"]}}
            return {"$defs": defs, "type": "array", "items": False}

        top = [{"$ref": "#/anyOf/0/$defs/item"}] * 3
        neither = [{"$ref": "#/anyOf/1/$defs/item"}] * 3
        schema = {
            "anyOf": [{**tree(0), "prefixItems": top}, {**tree(1), "not": {"prefixItems": neither}}]
        }
        compiled = compile_schema(schema)
        assert not compiled.is_valid(1)
        assert JSON.relation_to(compiled) == "not_subset"

    def test_the_schema_labeled_empty_holds_an_object_named_like_a_reference(self):
        def branch(n, key):
            defs = {"a_string": {"type": "string"}}
            listed = {"enum": [{"$ref": f"#/allOf/{n}/$defs/a_string"}]}
            return {"$defs": defs, **({"not": listed} if key == "not" else listed)}

        compiled = compile_schema({"allOf": [branch(0, "enum"), branch(1, "not")]})
        assert compiled.is_valid({"$ref": "#/allOf/0/$defs/a_string"})
        assert compiled.relation_to(nothing) == "not_subset"

    def test_the_schema_labeled_universal_over_resources_leaves_out_an_empty_object(self):
        # `subtree` names `tree{n}` relative to the node's own `$id`, in its own resource.
        def tree(n):
            subtree = {"$ref": f"tree{n}"}
            node = {
                "$id": f"http://localhost:1234/node{n}",
                "type": "object",
                "properties": {"value": {"type": "number"}, "subtree": subtree},
                "required": ["value"],
            }
            return {
                "$id": f"http://localhost:1234/tree{n}",
                "type": "object",
                "required": ["meta", "nodes"],
                "$defs": {"node": node},
            }

        def fields(n):
            nodes = {"type": "array", "items": {"$ref": f"node{n}"}}
            return {"properties": {"meta": {"type": "string"}, "nodes": nodes}}

        schema = {"anyOf": [{**tree(0), **fields(0)}, {**tree(1), "not": fields(1)}]}
        compiled = compile_schema(schema)
        assert compiled.is_valid({"meta": "m", "nodes": [{"value": 1, "subtree": 2}]})
        assert not compiled.is_valid({})
        assert JSON.relation_to(compiled) == "not_subset"

    def test_the_schema_labeled_empty_holds_an_object_named_like_an_identifier(self):
        # An `$id` inside an `enum` value names nothing, so `real{n}` is the one `$id` names.
        def branch(n, key):
            uri = f"https://localhost:1234/id/my_identifier{n}.json"
            listed = {"enum": [{"$id": uri, "type": "null"}]}
            body = {"anyOf": [listed, {"$ref": uri}]}
            defs = {f"real{n}": {"$id": uri, "type": "string"}}
            return {"$defs": defs, **({"not": body} if key == "not" else body)}

        compiled = compile_schema({"allOf": [branch(0, "enum"), branch(1, "not")]})
        assert compiled.is_valid(
            {"$id": "https://localhost:1234/id/my_identifier0.json", "type": "null"}
        )
        assert not compiled.is_valid("a")
        assert compiled.relation_to(nothing) == "not_subset"


class TestABranchUnderTheTypeAroundIt:
    """A subschema applied in place is read under the ``type`` of the schema holding it."""

    @staticmethod
    def branch(tag: str, **more: object) -> dict[str, Any]:
        return {"properties": {"kind": {"const": tag}}, "required": ["kind"], **more}

    @pytest.mark.parametrize("keyword", ["anyOf", "oneOf"])
    @pytest.mark.parametrize("count", [2, 5])
    def test_a_union_of_records_is_one_whose_branches_name_the_type(self, keyword, count):
        tags = [f"k{n}" for n in range(count)]
        around = compile_schema({"type": "object", keyword: [self.branch(t) for t in tags]})
        named = {keyword: [self.branch(t, type="object") for t in tags]}
        assert around == compile_schema({"type": "object", **named})
        listed = {"properties": {"kind": {"enum": tags}}, "required": ["kind"], "type": "object"}
        assert compile_schema(listed).relation_to(around) == "subset"
        # No branch is written less another: `type` leaves them no value to share.
        assert "complement" not in str(around)

    def test_a_branch_inside_a_branch_reads_the_type_around_both(self):
        inner = {"oneOf": [self.branch("a"), self.branch("b")]}
        around = compile_schema({"type": "object", "allOf": [inner, {"maxProperties": 1}]})
        assert "complement" not in str(around)
        assert around.is_valid({"kind": "a"})
        assert not around.is_valid({"kind": "a", "z": 1})

    def test_a_branch_naming_a_type_reads_its_own(self):
        # An `integer` is a number, and `type` names no `integer`: the names are not met.
        compiled = compile_schema(
            {"type": "number", "anyOf": [{"type": "integer", "minLength": 2, "minimum": 3}]}
        )
        assert [compiled.is_valid(v) for v in (3, 2, 3.5)] == [True, False, False]

    @pytest.mark.parametrize("keyword", ["allOf", "anyOf", "oneOf"])
    def test_a_branch_keeps_the_guard_of_a_kind_the_type_does_not_name(self, keyword):
        compiled = compile_schema({"type": "integer", keyword: [{"minLength": 2, "minimum": 3}]})
        assert [compiled.is_valid(v) for v in (3, 2, "ab")] == [True, False, False]

    def test_a_value_two_branches_share_under_a_list_of_types_is_in_no_one_of(self):
        branches = [self.branch("a"), self.branch("b")]
        compiled = compile_schema({"type": ["object", "null"], "oneOf": branches})
        assert compiled.is_valid({"kind": "a"})
        # Both branches pass what is no object.
        assert not compiled.is_valid(None)

    def test_a_branch_guarding_another_kind_stays_inside_the_json_values(self):
        # Every integer and every string is in the first two branches. The second admits what is
        # no object, a tuple among them, and its values outside the first are JSON values.
        branches = [{}, {"maxProperties": 0}, {"type": "number"}]
        compiled = compile_schema({"type": ["integer", "string"], "oneOf": branches})
        assert compiled.is_empty()

    @pytest.mark.parametrize(
        ("named", "branches"),
        [
            ("object", [{"maxProperties": 1}, {"maxProperties": 2}]),
            (["integer", "number"], [{"minLength": 1}, {"minItems": 1}]),
        ],
    )
    def test_a_sample_two_branches_share_under_the_type_asks_valgebra_nothing(
        self, named, branches
    ):
        compiler = Compiler({"type": named, "oneOf": branches})
        compiler.compile(compiler.root)
        assert not compiler.asked

    def test_a_property_and_a_reference_read_no_type_around_them(self):
        schema = {
            "$defs": {"kinded": self.branch("a")},
            "type": "object",
            "anyOf": [{"$ref": "#/$defs/kinded", "properties": {"x": {"minProperties": 1}}}],
            "additionalProperties": {"$ref": "#/$defs/kinded"},
        }
        compiled = compile_schema(schema)
        # `x` is a string, and `minProperties` and the target of `$ref` pass it.
        assert compiled.is_valid({"kind": "a", "x": "text"})
        assert not compiled.is_valid({"kind": "a", "x": {}})

    def test_a_dependent_schema_is_read_where_its_key_stands(self):
        compiled = compile_schema({"dependentSchemas": {"a": self.branch("b")}})
        # An object holds the key, so the branch is one of objects with no `type` to say it.
        named = {"dependentSchemas": {"a": self.branch("b", type="object")}}
        assert compiled == compile_schema(named)
        held = [3, {}, {"a": 1, "kind": "b"}, {"a": 1}]
        assert [compiled.is_valid(v) for v in held] == [True, True, True, False]

    def test_the_negation_of_a_branch_leaves_out_the_other_kinds(self):
        compiled = compile_schema({"type": "object", "not": self.branch("a")})
        assert [compiled.is_valid(v) for v in ({}, {"kind": "a"}, 3)] == [True, False, False]
        failure = Compiler({"type": "object", "not": self.branch("a")})
        with pytest.raises(ValidationError) as caught:
            compiled.validate({"kind": "a"})
        assert caught.value.errors[0]["expected"] == "not dict"
        assert failure.located(caught.value.errors[0], {"kind": "a"})["keyword"] == "not"

    @pytest.mark.parametrize("keyword", ["allOf", "anyOf", "oneOf", "not"])
    def test_a_value_of_another_type_is_reported_at_type_alone(self, keyword):
        branches = [self.branch("a"), self.branch("b")]
        applied = branches[0] if keyword == "not" else branches
        compiler = Compiler({"type": "object", keyword: applied})
        with pytest.raises(ValidationError) as caught:
            compiler.compile(compiler.root).validate(3)
        (failure,) = caught.value.errors
        assert compiler.located(failure, 3)["keywordLocation"] == "/type"


class TestTheUniverseIsMetOnce:
    """A keyword that holds values outside JSON leaves the meet with them to its schema."""

    KEYED: ClassVar[dict[str, Any]] = {"required": ["a"]}
    #: A keyword of one schema object whose set reaches past the JSON values.
    REACHING: ClassVar[list[dict[str, Any]]] = [
        {"not": KEYED},
        {"not": {"not": KEYED}},
        {"anyOf": [{"not": KEYED}, {"minProperties": 3}]},
        {"allOf": [{"not": KEYED}]},
        {"allOf": [{"maxProperties": 2}, {"not": KEYED}]},
        {"allOf": [{"minLength": 1}, {}]},
        {"allOf": [{"minLength": 1}, True]},
        {"allOf": [{"allOf": [{"minLength": 1}]}]},
    ]

    @staticmethod
    def universes(schema: dict[str, Any]) -> int:
        """Return how many times the schema's own meet, read outside each kind, names JSON."""
        return str(compile_schema(schema)).replace(f"dict[str, {JSON}]", "").count(f", {JSON})")

    @pytest.mark.parametrize("reaching", REACHING)
    def test_it_is_met_once_where_nothing_pins_the_kind(self, reaching):
        compiled = compile_schema(reaching)
        assert self.universes(reaching) == 1
        assert compiled.relation_to(JSON) == "subset"
        assert not compiled.is_valid((1,))

    @pytest.mark.parametrize("pin", [{"type": "object"}, {"type": ["object", "null"]}])
    @pytest.mark.parametrize("reaching", REACHING)
    def test_a_type_leaves_it_out(self, reaching, pin):
        assert self.universes({**pin, **reaching}) == 0

    @pytest.mark.parametrize("pin", [{"const": {"a": 1}}, {"enum": ["a", {"a": 1}]}])
    @pytest.mark.parametrize("reaching", REACHING)
    def test_a_listed_value_leaves_it_out(self, reaching, pin):
        assert self.universes({**pin, **reaching}) == 0
        assert not compile_schema({**pin, **reaching}).is_valid(("a",))

    @pytest.mark.parametrize("keyword", ["allOf", "anyOf"])
    @pytest.mark.parametrize("branch", [True, {}, {"title": "any"}])
    def test_a_branch_of_every_value_is_every_json_value(self, keyword, branch):
        assert compile_schema({keyword: [branch]}) == JSON
        assert compile_schema({"type": "string", keyword: [branch]}) == STRING


class TestUniverse:
    def test_a_type_list_keeps_the_guard_of_each_other_kind(self):
        # The guard is left out only where `type` confines the value to the keyword's kind.
        compiled = compile_schema({"type": ["integer", "string"], "minimum": 3})
        assert compiled.is_valid("a")
        assert compiled.is_valid(3)
        assert not compiled.is_valid(2)

    #: Forms of each keyword, those asserting nothing among them, where no guard stands.
    EACH_KEYWORD: ClassVar[dict[str, list[dict[str, Any]]]] = {
        "$id": [{"$id": "https://example.com/a"}],
        "$schema": [{"$schema": "https://json-schema.org/draft/2020-12/schema"}],
        "$ref": [{"$ref": "#/$defs/a", "$defs": {"a": True}}],
        "$anchor": [{"$anchor": "a"}],
        "$dynamicRef": [{"$dynamicRef": "#a", "$defs": {"a": {"$dynamicAnchor": "a"}}}],
        "$dynamicAnchor": [{"$dynamicAnchor": "a"}],
        "$defs": [{"$defs": {"a": False}}],
        "$comment": [{"$comment": "c"}],
        "definitions": [{"definitions": {"a": False}}],
        "allOf": [{"allOf": [True]}, {"allOf": [{}, {"not": False}]}],
        "anyOf": [{"anyOf": [True]}, {"anyOf": [_UNIQUE, {"not": _UNIQUE}]}],
        "oneOf": [{"oneOf": [True]}, {"oneOf": [False, {}]}],
        "not": [{"not": False}, {"not": {"not": True}}, {"not": _UNIQUE}],
        "if": [{"if": True}, {"if": {"type": "null"}, "then": True, "else": {}}],
        "then": [{"then": False}],
        "else": [{"else": False}],
        "prefixItems": [{"prefixItems": [True]}],
        "items": [{"items": True}, {"items": False}],
        "contains": [{"contains": True}, {"contains": _INT}],
        "minContains": [_ANY_INT, {"minContains": 2}, {"contains": _INT, "minContains": 2}],
        "maxContains": [{"maxContains": 0}, {**_ANY_INT, "maxContains": 0}],
        "properties": [{"properties": {}}, {"properties": {"a": True}}],
        "patternProperties": [
            {"patternProperties": {}},
            {"patternProperties": {c: {"const": c} for c in "abcde"}},
        ],
        "additionalProperties": [{"additionalProperties": True}, {"additionalProperties": False}],
        "propertyNames": [{"propertyNames": n} for n in (True, False, {}, {"not": {"const": "a"}})],
        "unevaluatedItems": [{"unevaluatedItems": True}, {"unevaluatedItems": False}],
        "unevaluatedProperties": [
            {"unevaluatedProperties": True},
            {"unevaluatedProperties": False},
        ],
        "type": [{"type": ["null", "boolean", "number", "string", "array", "object"]}],
        "enum": [{"enum": [None, 1, "a", [], {}]}],
        "const": [{"const": {"a": [1]}}],
        "multipleOf": [{"multipleOf": m} for m in (1, 0.5, 0.1, 2**54)],
        "minimum": [{"minimum": 0}],
        "maximum": [{"maximum": 0}],
        "exclusiveMinimum": [{"exclusiveMinimum": 0}],
        "exclusiveMaximum": [{"exclusiveMaximum": 0}],
        "minLength": [{"minLength": 0}],
        "maxLength": [{"maxLength": 0}],
        "pattern": [{"pattern": ""}],
        "minItems": [{"minItems": 0}],
        "maxItems": [{"maxItems": 2}],
        "uniqueItems": [{"uniqueItems": False}, _UNIQUE],
        "minProperties": [{"minProperties": 0}],
        "maxProperties": [{"maxProperties": 2}],
        "required": [{"required": []}, {"required": ["a"]}],
        "dependentRequired": [{"dependentRequired": {}}, {"dependentRequired": {"a": []}}],
        "dependentSchemas": [{"dependentSchemas": {}}, {"dependentSchemas": {"a": True}}],
        "dependencies": [{"dependencies": {}}, {"dependencies": {"a": [], "b": True}}],
    }

    def test_no_keyword_admits_a_value_json_has_not(self):
        outside = [math.nan, (), (1,), b"a", {1}, 1j, object(), {1: 2}, [()], {"a": b""}]
        assert set(self.EACH_KEYWORD) >= SUPPORTED
        for keyword, schemas in self.EACH_KEYWORD.items():
            for schema in schemas:
                assert keyword in schema
                s = compile_schema(schema)
                assert [v for v in outside if s.is_valid(v)] == [], schema

    def test_a_count_no_list_fails_asserts_nothing(self):
        assert compile_schema(_ANY_INT) == JSON
        assert compile_schema({"not": _ANY_INT}) == compile_schema(False)

    def test_a_subschema_no_count_reaches_is_read(self):
        # No list holds two and no more than one, and the keyword below is refused all the same.
        with pytest.raises(Unsupported, match="recursiveRef"):
            compile_schema({"contains": {"$recursiveRef": "#"}, "minContains": 2, "maxContains": 1})

    @pytest.mark.parametrize(
        "schema", [True, {"type": "number"}, {"not": {"type": "string"}}, {"minimum": 0}]
    )
    def test_nan_is_a_value_of_no_schema(self, schema):
        # RFC 8259 has no NaN; `json.loads` builds one from the token `NaN` alone.
        assert not compile_schema(schema).is_valid(math.nan)

    def test_an_infinity_stands_for_a_number_past_the_float_range(self):
        huge = json.loads("1e400")
        assert compile_schema({"type": "number"}).is_valid(huge)
        assert not compile_schema({"maximum": 1e308}).is_valid(huge)
        assert not compile_schema({"type": "integer"}).is_valid(huge)

    def test_an_infinity_is_a_multiple_of_no_step(self):
        # `integer` refuses an infinity as no multiple of one; every step refuses it alike,
        # whether valgebra decides it or the exact check reads it.
        for step in (0.5, 2, 2**60):
            for infinity in (math.inf, -math.inf):
                assert not compile_schema({"multipleOf": step}).is_valid(infinity), step
        assert compile_schema({"multipleOf": 0.5}).is_valid(1.5)

    def test_an_integer_past_the_float_range_is_its_one_spelling(self):
        # No float is the number, so a constant of it holds the integer alone.
        huge = 10**400
        assert spellings(huge) == [huge]
        constant = compile_schema({"const": huge})
        assert constant.is_valid(huge)
        assert not constant.is_valid(huge + 1)

    def test_a_guard_asked_outside_a_schema_object_holds_the_other_kinds_and_the_refined(self):
        # A handler asks the guard inside a schema object, which it marks as reaching past the
        # universe; asked of a compiler compiling none, it marks nothing.
        guarded = Compiler({}).guard("string", Annotated[str, MinLen(2)])
        assert [guarded.is_valid(v) for v in ("ab", "a", 1, None)] == [True, False, True, True]

    @pytest.mark.parametrize("keyword", ["const", "enum"])
    def test_a_constant_past_the_float_range_is_its_infinity(self, keyword):
        # `1e400` is read by `json.loads` as an infinity in a schema and in an instance alike,
        # so a constant of it holds the instance it equals, as `type` and `maximum` read it.
        for text, sign in (("1e400", 1), ("-1e400", -1)):
            value = json.loads(text)
            schema = {keyword: value if keyword == "const" else [value]}
            compiled = compile_schema(schema)
            assert compiled.is_valid(sign * math.inf)
            assert not compiled.is_valid(-sign * math.inf)
            assert not compiled.is_valid(sign * 1e308)
            zero = compile_schema({keyword: 0 if keyword == "const" else [0]})
            assert compiled.relation_to(zero) == "not_subset"
            assert compiled.relation_to(compile_schema(False)) == "not_subset"
        # NaN is no JSON value, so a constant of it holds none.
        assert compile_schema({"const": math.nan}).relation_to(compile_schema(False)) == "subset"

    @pytest.mark.parametrize(("schema", "deepest"), [(True, 127), ({}, 127), ({"not": _STR}, 126)])
    def test_a_value_past_valgebras_walk_is_refused_by_every_schema(self, schema, deepest):
        # The ledger's row: valgebra's walk bounds its own depth, so a value nested past it is
        # refused whatever the schema, and `validate` says why; a `not` takes a level.
        def nested(lists: int) -> object:
            value: object = 0
            for _ in range(lists):
                value = [value]
            return value

        compiled = compile_schema(schema)
        assert compiled.is_valid(nested(deepest))
        assert not compiled.is_valid(nested(deepest + 1))
        with pytest.raises(ValidationError) as refused:
            compiled.validate(nested(deepest + 1))
        assert refused.value.errors[0]["code"] == "recursion_limit"

    def test_every_number_lies_below_one_of_two_overlapping_bounds(self):
        # A NaN in the universe would be outside both bounds and refute what every number
        # satisfies.
        number = compile_schema({"type": "number"})
        union = compile_schema({"anyOf": [{"maximum": 10}, {"minimum": 5}]})
        assert number.relation_to(union) == "subset"
        negative = compile_schema({"type": "number", "not": {"minimum": 0}})
        assert negative.relation_to(compile_schema({"exclusiveMaximum": 0})) == "subset"

    def test_a_fraction_past_the_float_range_is_a_number_past_every_bound(self):
        # `1` followed by 400 zeros and `.5` is a JSON number with a fraction; `json.loads`
        # reads it as an infinity, which keeps the inclusion false, as JSON's numbers make it.
        fractional = compile_schema({"type": "number", "not": {"type": "integer"}})
        assert json.loads("1" + "0" * 400 + ".5") == math.inf
        assert fractional.relation_to(compile_schema({"maximum": 2**53})) == "not_subset"

    @pytest.mark.parametrize(
        "schema",
        [
            {"prefixItems": [{"type": "integer"}, {"type": "string"}]},
            {"patternProperties": {"f.*o": {"type": "integer"}}},
        ],
    )
    def test_the_universe_is_refuted_below_a_keyword_of_one_kind(self, schema):
        # A keyword's guard complements the bare kind, `list` or `dict`, which agrees with
        # the JSON one inside the universe and which valgebra's set reading decides.
        assert compile_schema(True).relation_to(compile_schema(schema)) == "not_subset"

    @pytest.mark.parametrize(
        "schema",
        [
            {"items": True},
            {"additionalProperties": True},
            {"properties": {}},
            {"required": []},
            {"dependentRequired": {}},
            {"unevaluatedItems": True},
        ],
    )
    def test_a_keyword_admitting_every_value_compiles_to_the_universe(self, schema):
        # Its guard is every value: the refinement holds the whole kind, and the guard of
        # the bare kind, which would not fold, is not written.
        assert compile_schema(schema) == JSON

    @pytest.mark.parametrize(
        ("schema", "kind"),
        [
            ({"type": "array", "items": {"type": "integer"}}, ARRAY),
            ({"type": "array", "prefixItems": [{"type": "string"}], "minItems": 1}, ARRAY),
            (
                {"type": ["array"], "items": {"if": {"type": "integer"}, "then": {"minimum": 0}}},
                ARRAY,
            ),
            ({"type": "array", "minItems": 1}, ARRAY),
            (
                {"type": "object", "properties": {"a": {"type": "integer"}}, "required": ["a"]},
                OBJECT,
            ),
            ({"type": "object", "additionalProperties": False}, OBJECT),
            ({"type": "object", "required": ["a?"]}, OBJECT),
            ({"type": "object", "patternProperties": {"^a": {"type": "integer"}}}, OBJECT),
            # Past four sets of keys the object group is a record a value schema, met.
            (
                {
                    "type": "object",
                    "properties": {"a": {"type": "integer"}},
                    "patternProperties": {f"^p{i}": {"maxLength": i} for i in range(5)},
                },
                OBJECT,
            ),
            ({"type": "object", "minProperties": 1}, OBJECT),
        ],
    )
    def test_a_schema_of_one_kind_lies_inside_the_kind(self, schema, kind):
        # Where `items`, `prefixItems` or the object group stand beside a `type` of their one
        # kind, the kind's own set is not met again, and what is left lies inside it.
        assert compile_schema(schema).is_subtype_of(kind)

    def test_the_kind_a_keyword_lies_inside_is_not_met_again(self):
        # A list or a record of subschemas, each inside the universe, is its meet with it.
        assert compile_schema({"type": "array", "items": {"type": "string"}}) == Validator([str])
        record = {"type": "object", "properties": {"a": {"type": "string"}}, "required": ["a"]}
        assert compile_schema(record) == Validator({"a": str, str: JSON})
        keyed = {"type": "object", "patternProperties": {"^a": {"type": "string"}}}
        starts = patterns.search("^a")
        others = intersection(str, complement(starts))
        split = Validator({starts: str, others: JSON})
        assert compile_schema(keyed) == split
        # A predicate is asked of every `dict`, so the kind is met beside it.
        predicate = Compiler(keyed, by_clauses=False).compile(keyed)
        assert predicate.relation_to(OBJECT) == "subset"
        for s in (split, predicate):
            assert s.is_valid({"q": [1]})
            assert not s.is_valid({"q": (1,)})
        assert compile_schema({"type": "array", "minItems": 1}) == intersection(
            ARRAY, Annotated[list[Any], MinLen(1)]
        )

    def test_the_keywords_of_a_kind_are_one_refinement_of_it(self):
        text = {"minLength": 2, "maxLength": 3, "pattern": "^[a-c]*$"}
        markers = [MinLen(2), MaxLen(3), Regex(r"[\x{61}-\x{63}]*")]
        strings = Validator(Annotated[str, *markers])
        assert compile_schema({"type": "string", **text}) == strings
        # Without a `type` they are guarded once.
        assert compile_schema(text) == intersection(union(complement(str), strings), JSON)
        lengths = Annotated[list[Any], MinLen(1), MaxLen(2)]
        assert compile_schema({"type": "array", "minItems": 1, "maxItems": 2}) == intersection(
            ARRAY, lengths
        )
        sizes = Annotated[dict[str, Any], MinLen(1), MaxLen(2)]
        bounded = {"type": "object", "minProperties": 1, "maxProperties": 2}
        assert compile_schema(bounded) == intersection(OBJECT, sizes)
        # The keys a schema of names admits are such strings.
        keyed = compile_schema({"type": "object", "propertyNames": text})
        assert keyed == intersection(OBJECT, Validator({strings: JSON}))

    @pytest.mark.parametrize(
        ("schema", "alone"),
        [
            ({"type": "string", "minLength": 1}, Annotated[str, MinLen(1)]),
            ({"type": "string", "minLength": 0}, Annotated[str, MinLen(0)]),
            ({"type": "string", "const": "a"}, Annotated[str, Regex("a")]),
            ({"type": ["string"], "enum": ["a", "b"]}, Annotated[str, Regex("a|b")]),
            ({"type": ["string", "null"], "enum": ["a", None]}, None | Annotated[str, Regex("a")]),
            (
                {"type": "string", "oneOf": [{"const": "a", "title": "A"}, {"const": "b"}]},
                Annotated[str, Regex("a|b")],
            ),
        ],
    )
    def test_a_kind_the_rest_implies_is_not_met(self, schema, alone):
        assert compile_schema(schema) == Validator(alone)

    @pytest.mark.parametrize(
        ("schema", "inside", "outside"),
        [
            # A listed value of another kind is refused by the `type`.
            ({"type": "string", "enum": ["a", 1]}, ["a"], [1]),
            ({"type": "integer", "enum": [1, 1.5]}, [1, 1.0], [1.5]),
            ({"type": "integer", "const": 2.0}, [2, 2.0], [True, 3]),
            ({"type": "boolean", "enum": [0, 1, True]}, [True], [0, 1, False]),
            (
                {"type": "string", "anyOf": [{"const": "a"}, {"minLength": 2}]},
                ["a", "ab"],
                ["b", 1],
            ),
            ({"type": "string", "anyOf": [{"const": "a"}, True]}, ["a", "b"], [1]),
            ({"type": "string", "oneOf": [{"const": "a"}, {"const": 1}]}, ["a"], [1]),
            ({"type": "string", "anyOf": [{"enum": ["a", 1]}, {"const": "b"}]}, ["a", "b"], [1]),
            # Of several kinds, a keyword implies the one it reads and passes the others.
            ({"type": ["array", "null"], "items": {"type": "null"}}, [None, [None]], ["a", [1]]),
            ({"type": ["object", "null"], "required": ["a"]}, [None, {"a": 1}], ["a", {}]),
            # No keyword beside the `type` reads its kind.
            ({"type": "string", "minItems": 1}, ["", "a"], [[1], 1]),
            ({"type": "string", "format": "date"}, ["x"], [1]),
        ],
    )
    def test_a_kind_the_rest_does_not_imply_is_met(self, schema, inside, outside):
        compiled = compile_schema(schema)
        assert all(compiled.is_valid(value) for value in inside)
        assert not any(compiled.is_valid(value) for value in outside)

    @pytest.mark.parametrize("schema", [{"minimum": 3}, {"maxLength": 2}, {"required": ["a"]}])
    def test_a_schema_without_a_type_lies_inside_the_universe(self, schema):
        # A keyword's guard admits every value outside its kind, a tuple included; the meet
        # with the universe keeps the set inside JSON, so `true` is proven to contain it.
        assert compile_schema(schema).is_subtype_of(JSON)


_JSON_VALUES = (None, True, 0, 1, 2, 2.5, -3, "", "a", "abcde", [], [1], [2, 3, 4], {}, {"a": 1})


class TestConstants:
    @pytest.mark.parametrize(
        ("schema", "values"),
        [
            ({"const": [1, 2]}, [[1, 2]]),
            ({"enum": [1, "a"], "title": "t"}, [1, "a"]),
            ({"anyOf": [{"const": 1}, {"enum": [1.0, 2]}]}, [1, 2]),
            ({"oneOf": [{"const": 1}, {"enum": [1.0, 2]}]}, [2]),
            (False, []),
            (True, None),
            ({"const": 1, "type": "integer"}, [1]),
            ({"type": "string", "enum": ["mug", "box"], "description": "d"}, ["mug", "box"]),
            ({"type": "integer", "enum": [1, "a", 2.0, True]}, [1, 2.0]),
            ({"type": ["string", "null"], "enum": ["a", None, 3]}, ["a", None]),
            ({"type": "string", "const": 1}, []),
            ({"type": "nothing", "const": 1}, None),
            ({"type": 3, "const": 1}, None),
            ({"type": [], "const": 1}, None),
            ({"const": 1, "enum": [1]}, None),
            ({"anyOf": [{"const": 1}, {"type": "string"}]}, None),
            ({"enum": 3}, None),
            ({"anyOf": {"const": 1}}, None),
        ],
    )
    def test_the_values_a_schema_spells_out(self, schema, values):
        assert constants(schema) == values

    def test_a_constant_no_json_text_spells_is_refused(self):
        with pytest.raises(Unsupported, match=re.escape("constant (1, 2) is not a JSON value")):
            compile_schema({"const": (1, 2)})

    def test_a_draft_04_const_is_an_annotation_and_spells_nothing(self):
        assert constants(upgrade({"const": 1}, 4)) is None

    def test_a_finite_set_is_related_by_the_membership_of_each_value(self):
        # valgebra reads no predicate for a relation; each value's membership decides it.
        unique = compile_schema({"uniqueItems": True})
        listed = compile_schema({"enum": [[1, 2], [1, 1]]})
        assert listed.relation_to(unique) == "undecided"
        repeated, distinct = (
            constants({"enum": [[1, 2], [1, 1]]}),
            constants({"enum": [[1, 2], [3]]}),
        )
        assert repeated is not None
        assert distinct is not None
        assert not all(unique.is_valid(v) for v in repeated)
        assert all(unique.is_valid(v) for v in distinct)


def _spelled_as(values: list[Any] | None) -> list[str] | None:
    """Return each value as Python writes it, so ``1``, ``1.0`` and ``-0.0`` stay apart."""
    return None if values is None else [repr(v) for v in values]


class TestFinite:
    """A schema listing its values reads as each Python value membership admits for them."""

    def test_the_values_listed_are_read_once_each_however_many_stand_beside_them(self):
        def calls(count: int) -> int:
            made = []
            schema = {"enum": [f"w{at}" for at in range(count)]}
            sys.setprofile(lambda _, event, __: made.append(1) if event == "call" else None)
            try:
                listed = finite(schema)
            finally:
                sys.setprofile(None)
            assert listed == schema["enum"]
            return len(made)

        few, many = calls(50), calls(200)
        assert many < 5 * few

    def test_a_member_that_admits_nothing_lists_nothing(self):
        assert finite({"allOf": [{"minimum": 1}, False]}) == []

    def test_a_boolean_and_the_number_python_reads_it_as_are_each_listed(self):
        assert _spelled_as(finite({"enum": [1, True, False, 0]})) == [
            *("1", "1.0", "True", "False", "0", "0.0", "-0.0")
        ]

    def test_a_value_listed_twice_is_listed_once_where_it_first_stands(self):
        assert _spelled_as(finite({"enum": ["b", 1, "a", 1.0, "b", 0, -0.0]})) == [
            *("'b'", "1", "1.0", "'a'", "0", "0.0", "-0.0")
        ]

    @pytest.mark.parametrize(
        ("schema", "values"),
        [
            ({"type": "integer", "enum": [0, 1, "a", None]}, [0, 0.0, -0.0, 1, 1.0]),
            ({"const": 2.0}, [2.0, 2]),
            ({"type": "boolean"}, [True, False]),
            ({"type": "null"}, [None]),
            ({"allOf": [{"minimum": 1}, {"enum": [1, 2, 3]}], "maximum": 2}, [1, 1.0, 2, 2.0]),
            # NaN is no JSON value, and a constant of it holds none.
            ({"enum": [math.nan, "a"]}, ["a"]),
            (False, []),
            (True, None),
            ({"allOf": [{"minimum": 1}]}, None),
            ({"enum": [[1], 2]}, None),
            ({"enum": [2, {"a": 1}]}, None),
            # The first member listing plain values gives them, and the whole filters them.
            ({"allOf": [{"enum": [[1], 2]}, {"enum": [2, 3]}]}, [2, 2.0]),
            ({"allOf": [{"minimum": 1}, {"allOf": [{"const": 3}]}]}, [3, 3.0]),
            ({"allOf": [False, {"enum": [1]}]}, []),
        ],
    )
    def test_the_values_a_schema_lists_are_each_spelling_it_admits(self, schema, values):
        assert _spelled_as(finite(schema)) == _spelled_as(values)

    def test_a_listed_schema_reads_its_references_in_the_root(self):
        root = {"$defs": {"big": {"minimum": 2}}}
        listed = finite({"enum": [1, 2], "$ref": "#/$defs/big"}, root)
        assert _spelled_as(listed) == ["2", "2.0"]

    def test_a_listed_schema_inside_an_all_of_reads_its_references_in_the_root(self):
        root = {"$defs": {"big": {"minimum": 2}}}
        listed = finite({"allOf": [{"enum": [1, 2], "$ref": "#/$defs/big"}]}, root)
        assert _spelled_as(listed) == ["2", "2.0"]

    @pytest.mark.parametrize("beside", [{}, {"$defs": {"big": {"const": 1}}}])
    def test_a_member_of_an_all_of_with_no_root_given_reads_in_the_whole(self, beside):
        # The schema given is the root of its members, whose own `$defs` a `#/$defs` never names.
        member = {"enum": [1, 2], "$ref": "#/$defs/big", **beside}
        schema = {"allOf": [member], "$defs": {"big": {"minimum": 2}}}
        assert _spelled_as(finite(schema)) == ["2", "2.0"]

    def test_a_schema_is_compiled_once_whatever_its_members_list(self, monkeypatch):
        made = []

        class Counted(Compiler):
            def compile(self, schema, among=None):
                made.append(schema)
                return super().compile(schema, among)

        monkeypatch.setattr(schema_module, "Compiler", Counted)
        schema = {"allOf": [{"enum": [1, 2]}, {"allOf": [{"const": 2}]}]}
        assert _spelled_as(finite(schema)) == ["2", "2.0"]
        assert made == [schema]

    def test_a_listed_schema_with_no_root_given_is_its_own(self):
        schema = {"enum": [1, 2], "$ref": "#/$defs/big", "$defs": {"big": {"minimum": 2}}}
        assert _spelled_as(finite(schema)) == ["2", "2.0"]

    def test_an_all_of_nested_to_the_last_compiled_depth_lists_its_values(self):
        schema: object = {"enum": [1]}
        for _ in range(schema_module.MAX_SCHEMA_DEPTH - 1):
            schema = {"allOf": [schema]}
        assert _spelled_as(finite(schema)) == ["1", "1.0"]

    @pytest.mark.parametrize(
        "depth", [schema_module.MAX_SCHEMA_DEPTH, schema_module.MAX_SCHEMA_DEPTH + 1]
    )
    def test_an_all_of_nested_past_valgebras_depth_lists_nothing(self, depth):
        # The compiler refuses the schema at that depth, as a root and as a subschema.
        schema: object = {"enum": [1]}
        for _ in range(depth):
            schema = {"allOf": [schema]}
        with pytest.raises(Unsupported, match="nests past"):
            Compiler({}).compile(schema)
        assert finite(schema) is None


class TestComplements:
    # A complement inside the universe reads a schema's body, its keywords' meet without the
    # universe, which valgebra decides where the complement of a meet with it declines.
    @pytest.mark.parametrize(
        ("subject", "schema", "answer"),
        [
            ({"type": "integer"}, {"oneOf": [{"type": "integer"}, {"minimum": 2}]}, "not_subset"),
            (
                {"type": "string"},
                {"not": {"type": "string", "oneOf": [{"minLength": 2}, {"maxLength": 4}]}},
                "not_subset",
            ),
            ({"const": [1]}, {"not": {"maxItems": 2}}, "not_subset"),
            ({"type": "integer"}, {"if": {"minimum": 2}, "then": {"type": "integer"}}, "subset"),
            ({"type": "number"}, {"if": {"minimum": 2}, "then": {"type": "integer"}}, "not_subset"),
            ({"const": ["foo"]}, {"contains": True}, "subset"),
            ({"const": [2, 3, 4]}, {"contains": {"minimum": 5}}, "not_subset"),
        ],
    )
    def test_a_complement_inside_the_universe_is_decided(self, subject, schema, answer):
        assert compile_schema(subject).relation_to(compile_schema(schema)) == answer

    @pytest.mark.parametrize(
        "schema",
        [
            True,
            {},
            {"minimum": 2},
            {"type": "string", "minLength": 2},
            {"oneOf": [{"type": "integer"}, {"minimum": 2}]},
            {"not": {"maxItems": 1}},
            {"properties": {"a": {"type": "string"}}},
            {"prefixItems": [{"type": "integer"}, {"type": "string"}]},
            {"patternProperties": {"f.*o": {"type": "integer"}}},
        ],
    )
    def test_a_body_and_its_schema_agree_on_every_json_value(self, schema):
        compiler = Compiler(schema)
        whole, body = compiler.compile(schema), compiler.compile_body(schema)
        assert [whole.is_valid(v) for v in _JSON_VALUES] == [body.is_valid(v) for v in _JSON_VALUES]


class TestDecisions:
    @pytest.mark.parametrize(
        "schema",
        [{"uniqueItems": True}, {"multipleOf": 0.5}, {"type": "array", "uniqueItems": True}],
    )
    def test_a_schema_over_a_predicate_compiled_twice_is_below_itself(self, schema):
        # The two compilations hold one callable, which valgebra relates to itself.
        assert compile_schema(schema).relation_to(compile_schema(schema)) == "subset"

    def test_disjoint_patterns_are_proven_disjoint(self):
        a = compile_schema({"type": "string", "pattern": "^cus_[a-z0-9]{8}$"})
        b = compile_schema({"type": "string", "pattern": "^sub_[a-z0-9]{8}$"})
        assert intersection(a, b).is_empty()

    def test_a_narrower_enum_is_a_subtype(self):
        narrow = compile_schema({"enum": ["pro", "enterprise"]})
        wide = compile_schema({"enum": ["free", "pro", "enterprise"]})
        assert narrow.relation_to(wide) == "subset"
        assert wide.relation_to(narrow) == "not_subset"

    def test_a_tighter_bound_is_a_subtype(self):
        tight = compile_schema({"type": "integer", "minimum": 5, "maximum": 30})
        loose = compile_schema({"type": "integer", "minimum": 1})
        assert tight.is_subtype_of(loose)

    def test_false_is_empty(self):
        assert compile_schema(False).relation_to(nothing) == "subset"

    @pytest.mark.parametrize(
        "schema",
        [{"const": [1]}, {"enum": [[1], [2]]}, {"minItems": 2}, {"const": 1}],
        ids=["list-const", "list-enum", "min-items", "scalar-const"],
    )
    def test_an_excluded_middle_leaves_no_array_out(self, schema):
        # `anyOf: [{not: C}, C]` holds every JSON value. valgebra proves the arrays below it
        # by splitting them on `C`, and reads the arrays' meet with its complement empty by
        # the same split: on valgebra 0.0.35 a list constant's meet declined.
        everything = compile_schema({"anyOf": [{"not": schema}, schema]})
        array = compile_schema({"type": "array"})
        assert array.relation_to(everything) == "subset"
        assert intersection(array, complement(everything)).is_empty()


class TestRefusals:
    @pytest.mark.parametrize(
        "schema",
        [
            {"$dynamicRef": "#meta"},
            {"$ref": "http://example.com/x.json"},
            {"$ref": "#anchor"},
            {"properties": {"a": {"$id": "x", "$ref": "#/$defs/b"}}, "$defs": {"b": {}}},
        ],
    )
    def test_it_refuses_what_it_cannot_translate(self, schema):
        with pytest.raises(Unsupported):
            compile_schema(schema)

    def test_it_refuses_a_draft_it_does_not_read(self):
        with pytest.raises(Unsupported, match="2020-12, 2019-09, 07, 06 and 04"):
            compile_schema({"$schema": "http://json-schema.org/draft-03/schema#"})


_DRAFTS = {
    "2020-12": None,
    "7": "http://json-schema.org/draft-07/schema#",
    "6": "http://json-schema.org/draft-06/schema#",
    "4": "http://json-schema.org/draft-04/schema#",
}
_KEYWORDS = sorted(SUPPORTED | REFUSED | ANNOTATIONS | {"additionalItems", "id"})
_WRONG = [5, -1, 1.5, True, None, "x", "", [], [1], [{}], [[]], {}, {"a": 5}, {"a": []}, [None]]


class TestMalformedSchemas:
    @pytest.mark.parametrize("draft", list(_DRAFTS))
    def test_a_schema_holding_wrong_shapes_is_refused_or_compiled_never_crashed(self, draft):
        # Each reader takes the document from a server it does not control: a value of the
        # wrong shape anywhere must give `Unsupported`, never another exception.
        rng = random.Random(f"malformed:{draft}")
        for _ in range(1500):
            schema = {k: rng.choice(_WRONG) for k in rng.sample(_KEYWORDS, rng.randint(1, 3))}
            if rng.random() < 0.3:
                schema = {"type": "object", "properties": {"p": schema}}
            if _DRAFTS[draft]:
                schema = {"$schema": _DRAFTS[draft], **schema}
            with contextlib.suppress(Unsupported):
                compile_schema(schema)

    @pytest.mark.parametrize(
        ("schema", "keyword"),
        [
            ({"type": {}}, "type"),
            ({"additionalProperties": {}, "properties": True}, "properties"),
            ({"contains": {}, "minContains": "x"}, "minContains"),
            ({"contains": {}, "maxContains": -1}, "maxContains"),
            ({"$ref": 5}, "$ref"),
            ({"$schema": _DRAFTS["7"], "allOf": 5}, "allOf"),
            ({"$schema": _DRAFTS["7"], "dependencies": 5}, "dependencies"),
            ({"dependencies": 5}, "dependencies"),
            ({"dependencies": {"a": [1]}}, "dependencies"),
            ({"prefixItems": [{}], "additionalItems": False}, "additionalItems"),
            ({"$schema": _DRAFTS["4"], "minimum": 1, "exclusiveMinimum": 5}, "exclusiveMinimum"),
        ],
    )
    def test_the_refusal_names_the_keyword(self, schema, keyword):
        with pytest.raises(Unsupported, match=keyword.replace("$", r"\$")):
            compile_schema(schema)

    def test_items_past_a_prefix_under_their_older_name_are_refused_by_the_newer(self):
        with pytest.raises(Unsupported) as refused:
            compile_schema({"prefixItems": [{}], "additionalItems": False})
        assert str(refused.value) == (
            "keyword 'additionalItems' beside 'prefixItems': draft 2020-12 has 'items'"
        )


class TestDeepSchemas:
    @pytest.mark.parametrize(
        "wrap",
        [
            lambda s: {"allOf": [s]},
            lambda s: {"anyOf": [s, {"type": "null"}]},
            lambda s: {"not": s},
            lambda s: {"items": s},
            lambda s: {"properties": {"a": s}},
        ],
        ids=["allOf", "anyOf", "not", "items", "properties"],
    )
    def test_a_schema_nested_past_valgebras_depth_is_refused(self, wrap):
        schema = {"type": "string"}
        for _ in range(5000):
            schema = wrap(schema)
        with pytest.raises(Unsupported, match="nests past"):
            compile_schema(schema)
        with pytest.raises(Unsupported, match="nests past"):
            upgrade({"$schema": _DRAFTS["7"], **schema})

    def test_a_chain_of_references_compiled_in_place_past_the_limit_is_refused(self):
        # The document is three levels deep; the compiled set nests 300 deep.
        defs: dict[str, object] = {
            f"d{i}": {"allOf": [{"$ref": f"#/$defs/d{i + 1}"}]} for i in range(300)
        }
        defs["d300"] = {"type": "string"}
        with pytest.raises(Unsupported, match="nests past"):
            compile_schema({"$defs": defs, "$ref": "#/$defs/d0"})

    def test_a_document_nested_to_the_bound_is_read_and_one_level_past_it_is_refused(self):
        # The object is one level and each array one more: `upgrade` walks the nesting and
        # reads no constant. What no JSON text holds nests nothing.
        def nesting(levels: int, held: object) -> dict[str, object]:
            value = held
            for _ in range(levels - 1):
                value = [value]
            return {"const": value}

        for held in (1, b"no JSON value"):
            upgrade(nesting(schema_module.MAX_NESTING, held), 7)
            with pytest.raises(Unsupported, match="nests past"):
                upgrade(nesting(schema_module.MAX_NESTING + 1, held), 7)
        beside = {"const": [b"no JSON value", nesting(schema_module.MAX_NESTING, 1)]}
        with pytest.raises(Unsupported, match="nests past"):
            upgrade(beside, 7)

    def test_a_constant_nested_past_the_bound_is_refused(self):
        value: object = 1
        for _ in range(1000):
            value = [value]
        with pytest.raises(Unsupported, match="nests past"):
            compile_schema({"const": value})


def test_a_root_compiled_again_as_a_target_is_read_once(monkeypatch):
    # The root names itself, so it compiles as the document and again as the reference's
    # target; its nesting is walked at the first.
    walked: list[object] = []
    walk = schema_module._check_nesting
    monkeypatch.setattr(schema_module, "_check_nesting", lambda d: walked.append(d) or walk(d))
    root = {"type": "object", "properties": {"next": {"$ref": "#"}}}
    s = Compiler(root).compile(root)
    assert walked == [root]
    assert s.is_valid({"next": {"next": {}}})
    assert not s.is_valid({"next": {"next": 1}})


def test_a_pointer_index_is_written_as_rfc_6901_writes_it():
    listed = {"$defs": {"l": [{"type": "string"}, {"type": "integer"}]}}
    assert compile_schema({**listed, "$ref": "#/$defs/l/1"}).is_valid(1)
    for index in ("01", "+1", "\u0661", "\u00b2"):
        with pytest.raises(Unsupported, match="names nothing"):
            compile_schema({**listed, "$ref": f"#/$defs/l/{index}"})


def test_the_key_of_an_object_of_plain_values_asks_no_key_of_one(monkeypatch):
    asked = []
    monkeypatch.setattr(schema_module, "json_key", lambda v: asked.append(v) or json_key(v))
    assert json_key({"a": 1, "b": "x", "c": None}) == json_key({"c": None, "b": "x", "a": 1.0})
    assert asked == []
    json_key({"a": 1, "b": [2]})
    assert asked == [1, [2], 2]


@pytest.mark.parametrize(
    ("schema", "repeated"),
    [
        ({"items": {"type": "string"}}, [""]),
        ({"items": {"type": ["string", "null"]}}, ["", None]),
        ({"items": {"enum": ["x", "y"]}}, ["x"]),
        ({"items": {"enum": ["x", None], "type": "null"}}, [None]),
        ({"items": {"const": "y"}}, ["y"]),
        ({"items": {"enum": [[], "x"]}}, ["x", []]),
        ({"items": {"anyOf": [{"const": "y"}, {"enum": ["x", None]}]}}, [None, "x"]),
        ({"items": {"anyOf": [{"const": "y"}, {"type": "null"}, False]}}, [None, "y"]),
        ({"items": {"oneOf": [{"const": "y"}, {"type": "integer"}]}}, ["y", 0]),
        ({"items": {"allOf": [{"enum": ["x", "y"]}, {"enum": ["y", "z"]}]}}, ["y"]),
        ({"items": {"type": "string", "pattern": "^(y|x)$"}}, ["x"]),
        ({"items": {"enum": ["y", "x"]}}, ["x"]),
        ({"items": {"type": ["boolean", "null"]}}, [None, False]),
        ({"prefixItems": [{"type": "null"}], "items": {"type": "string"}}, ["", None]),
        ({"prefixItems": [{"const": "y"}, {"const": "x"}], "items": False}, ["x"]),
        ({"prefixItems": [{"const": "y"}]}, None),
        ({"items": {"minimum": 1}}, ["", None, False, [], {}]),
        ({"items": {"allOf": [{"enum": ["", "x", "y"]}, {"minLength": 1}]}}, ["x"]),
        ({"items": {"enum": []}}, []),
        ({}, None),
    ],
)
def test_unique_items_leaves_out_one_repeated_pair_of_each_kind_its_items_name(schema, repeated):
    """Where an item may be of any kind, the pair of every kind."""
    values = ["", None, False, 0, [], {}, "x", "y"]
    left_out = _repeating(Compiler(schema), schema)
    pairs = [v for v in values if left_out.is_valid([v, v])]
    # A pair is longer than one value.
    expected = values[:6] if repeated is None else repeated
    assert sorted(pairs, key=repr) == sorted(expected, key=repr)
    assert not any(left_out.is_valid([v] * n) for v in values for n in (0, 1))


@pytest.mark.parametrize("size", [0, 1, 2, 6])
def test_the_repeats_of_several_values_are_told_by_the_first_item_of_a_list(size):
    """The set is that of the lists of each value, and names the values once before them."""
    values = ["", None, False, 0, [], {}]
    left_out = _repeats(frozenset(map(json_key, values[:size])), None)
    each_apart = union(*(each(compile_schema({"const": v}), 2) for v in values[:size]))
    for count in range(4):
        for held in itertools.product([*values, "x", 1], repeat=count):
            assert left_out.is_valid([*held]) == each_apart.is_valid([*held]), held
    assert left_out.relation_to(each_apart) == each_apart.relation_to(left_out) == "subset"


def test_unique_items_are_handed_to_valgebra_before_a_type_and_after_larger_items():
    compiler = Compiler({})
    unique, kind = compiler._parts({"type": "array", "uniqueItems": True})[0]
    assert (kind, unique == kind) == (compile_schema({"type": "array"}), False)
    # The object and its unique items, and one more for `items`.
    assert compiler.compiled == 2
    items = {"items": {"type": "object", "properties": {"a": _STR}}, "uniqueItems": True}
    first, *_ = compiler._parts({"type": "array", **items})[0]
    assert isinstance(first, Validator)
    assert [first.is_valid(v) for v in ([1], [{}, {}])] == [False, True]
    assert compiler.compiled == 2 + 4


@pytest.mark.parametrize(
    ("items", "count"),
    [
        ({"enum": ["x", "y"]}, 2),
        ({"enum": [1, 1.0, True]}, 2),
        ({"enum": ["x", 1, None], "type": ["string", "null"]}, 2),
        ({"const": "x"}, 1),
        ({"type": "boolean"}, 2),
        ({"type": "null"}, 1),
        ({"type": ["null", "boolean"]}, 3),
        ({"$ref": "#/$defs/x"}, 2),
        ({"$ref": "#/$defs/x", "anyOf": [{"enum": ["y", "z"]}, {"type": "null"}]}, 1),
        ({"anyOf": [{"$ref": "#/$defs/x"}, {"const": "z"}, {"type": "null"}]}, 4),
        ({"anyOf": [{"const": 0}, False]}, 1),
        # `y` is of a kind the branches hold, and of neither branch.
        (
            {
                "allOf": [{"enum": ["x", "y", 1]}],
                "anyOf": [{"const": "x"}, {"type": "number"}],
            },
            2,
        ),
        ({"enum": [f"v{n}" for n in range(64)]}, 64),
    ],
)
def test_unique_items_drawn_from_a_few_values_are_no_more_than_the_values(items, count):
    schema = {"$defs": {"x": {"enum": ["x", "y"]}}, "type": "array", "items": items}
    unique = compile_schema({**schema, "uniqueItems": True})
    assert unique.relation_to(compile_schema({"maxItems": count})) == "subset"
    assert unique.relation_to(compile_schema({"maxItems": count - 1})) != "subset"
    assert compile_schema({**schema, "uniqueItems": True, "minItems": count + 1}).is_empty()
    # The bound is a repeat, so a list of other values is refused for them alone.
    compiler = Compiler({**schema, "uniqueItems": True})
    with pytest.raises(ValidationError) as caught:
        compiler.compile(compiler.root).validate([[n] for n in range(count + 1)])
    assert {failure["path"] for failure in caught.value.errors} == {(n,) for n in range(count + 1)}


@pytest.mark.parametrize(
    "items",
    [
        {"enum": [f"v{n}" for n in range(65)]},
        {"enum": [[1], "x"]},
        {"type": "integer", "minimum": 1, "maximum": 2},
    ],
)
def test_unique_items_drawn_from_other_values_are_not_counted(items):
    # Past 64 values each would be written a second time, and an array or an object is a set.
    unique = {"type": "array", "items": items, "uniqueItems": True}
    assert compile_schema(unique).relation_to(compile_schema({"maxItems": 65})) == "undecided"


def test_unique_items_drawn_from_a_boolean_are_counted_beside_those_of_its_number():
    # Python equates `true` and 1, so what is kept for one list of values is not the other's.
    for one, other in ((1, True), (0, False)):
        for value in (one, other):
            unique = compile_schema({"items": {"enum": [value, "z"]}, "uniqueItems": True})
            assert intersection(unique, ARRAY).relation_to(compile_schema({"maxItems": 2})) == (
                "subset"
            )


def test_unique_items_drawn_from_a_few_values_hold_every_list_that_repeats_none():
    values = [None, True, False, 0, 1, 1.0, -0.0, "", "a"]
    rng = random.Random(48)
    for _ in range(200):
        listed = rng.sample(values, rng.randrange(1, 5))
        compiled = compile_schema({"items": {"enum": listed}, "uniqueItems": True})
        for _ in range(30):
            drawn = [rng.choice(values) for _ in range(rng.randrange(6))]
            keys = [json_key(v) for v in drawn]
            inside = {json_key(v) for v in listed}.issuperset(keys)
            assert compiled.is_valid(drawn) == (inside and len(set(keys)) == len(keys))


@pytest.mark.parametrize(
    "spellings",
    [
        [
            {"const": 0},
            {"enum": [0, 0.0]},
            {"anyOf": [{"const": 0}, False]},
            {"oneOf": [{"const": 0}, {"const": 1, "type": "string"}]},
            {"allOf": [{"const": 0}, {"type": "integer"}]},
            {"$ref": "#/$defs/zero"},
        ],
        [
            {"enum": ["a", "b"]},
            {"enum": ["b", "a"]},
            {"anyOf": [{"const": "b"}, {"const": "a"}]},
            {"allOf": [{"enum": ["c", "b", "a"]}, {"enum": ["a", "d", "b"]}]},
        ],
        [
            {"type": ["boolean", "null"]},
            {"enum": [True, None, False]},
            {"anyOf": [{"type": "null"}, {"type": "boolean"}]},
        ],
        [{"enum": [{"a": 1}, {}, [2]]}, {"enum": [[2], {}, {"a": 1.0}]}],
        [{"type": ["string", "null"]}, {"anyOf": [{"type": "null"}, {"type": "string"}]}],
    ],
    ids=["zero", "words", "few", "holding others", "kinds"],
)
def test_unique_items_are_one_set_however_their_values_are_spelled(spellings):
    defs = {"zero": {"const": 0}}
    unique = [
        compile_schema({"$defs": defs, "type": "array", "uniqueItems": True, "items": items})
        for items in spellings
    ]
    for one, other in itertools.permutations(unique, 2):
        assert one.relation_to(other) == "subset"


def test_unique_items_are_one_set_whether_or_not_a_prefix_places_them():
    words = {"enum": ["b", "a"]}
    array = {"type": "array", "uniqueItems": True, "items": words}
    placed = compile_schema({**array, "prefixItems": [{"enum": ["a", "b"]}, words]})
    assert placed.relation_to(compile_schema(array)) == "subset"
    assert compile_schema(array).relation_to(placed) == "subset"


def test_unique_items_read_a_reference_under_the_base_around_them():
    # `word` is the resource beside the array's own, found by the array's URI.
    word = {"$ref": "word"}
    defs = {"w": {"$id": "word", "const": "x"}}
    array = {"type": "array", "uniqueItems": True, "$id": "https://example.test/list"}
    at_most_one = compile_schema({"type": "array", "maxItems": 1})
    for items in ({"items": word}, {"prefixItems": [word, word], "items": False}):
        unique = compile_schema({**array, "$defs": defs, **items})
        assert unique.is_valid(["x"])
        assert not unique.is_valid(["y"])
        assert unique.relation_to(at_most_one) == "subset"


@pytest.mark.parametrize(
    ("items", "contains"),
    [
        (
            {"type": "array", "items": _STR, "minItems": 1},
            {"type": "array", "contains": {"enum": [1, 2]}, "uniqueItems": True},
        ),
        (
            {"type": "array", "maxItems": 0},
            {"type": "array", "contains": {"enum": [1, 2]}, "uniqueItems": True},
        ),
    ],
)
def test_an_array_containing_what_no_item_may_be_is_none(items, contains):
    """It is asked as a difference, which is empty where the pair it comes from is a subset."""
    apart = {"type": "array", "items": {"not": contains}}
    held = compile_schema({"type": "array", "items": items})
    assert held.relation_to(compile_schema(apart)) == "subset"
    meet = compile_schema({"type": "array", "items": items, "contains": contains})
    assert meet.relation_to(compile_schema(False)) == "subset"


def test_unique_items_drawn_from_one_schema_lie_inside_those_of_a_larger():
    values = [0, 1, -1, 0.5, "", "a", "b", "ab", None, True, False, [], [0], {}, {"a": 1}]
    kinds = ["null", "boolean", "string", "integer", "number", "array", "object"]
    rng = random.Random(55)

    def drawn(depth: int) -> dict[str, Any]:
        kind = rng.randrange(7 if depth else 4)
        if kind == 0:
            return {"const": rng.choice(values)}
        if kind == 1:
            return {"enum": rng.sample(values, rng.randrange(1, 5))}
        if kind == 2:
            return {"type": rng.sample(kinds, rng.randrange(1, 3))}
        if kind == 3:
            return {"type": rng.choice(["string", "number", "boolean"]), "enum": values[::-1]}
        keyword = ("allOf", "anyOf", "oneOf")[kind - 4]
        return {keyword: [drawn(depth - 1), drawn(depth - 1)]}

    inside = 0
    for _ in range(300):
        smaller = drawn(2)
        larger = {"anyOf": rng.sample([smaller, drawn(1)], 2)}
        if rng.randrange(2):
            smaller, larger = {"allOf": rng.sample([smaller, drawn(1)], 2)}, smaller
        pair = [compile_schema(items) for items in (smaller, larger)]
        if pair[0].relation_to(pair[1]) != "subset":
            continue
        inside += 1
        array = {"type": "array", "uniqueItems": True}
        unique = [compile_schema({**array, "items": items}) for items in (smaller, larger)]
        assert unique[0].relation_to(unique[1]) == "subset", (smaller, larger)
    assert inside > 250


def test_the_first_value_of_a_kind_is_first_among_fewer():
    """`_rank` puts equal values in one place, others in two, and a kind's own value first."""
    values: list[Any] = [None, True, False, 0, 0.0, -1, 1, 1.0, 0.5, 2**70, "", "b", "a", "ab"]
    values += [[], [1], [True], ["a"], [[]], [0, 1], [1, 0], {}, {"a": 1}, {"a": 1.0}, {"b": 0}]
    values += [{"a": 1, "b": [2]}, {"b": [2], "a": 1}, {"a": None}]
    many = [(f"k{n}", n) for n in range(40)]
    # Two sets of equal pairs, put in one after the other, may hand them on in two orders.
    values += [dict(many), dict(reversed(many))]
    keys = [json_key(value) for value in values]
    for one, other in itertools.product(keys, repeat=2):
        assert (_rank(one) == _rank(other)) == (one == other)
        assert (_rank(one) < _rank(other)) + (_rank(other) < _rank(one)) == (one != other)
    assert [json_key(_of_key(key)) for key in keys] == keys
    firsts = [None, False, 0, "", [], {}]
    ordered = [_of_key(key) for key in sorted(set(keys), key=_rank)]
    for first in firsts:
        of_kind = [value for value in ordered if _kind(value) == _kind(first)]
        assert json_key(of_kind[0]) == json_key(first)
    # The values of a kind stand together: one run of each.
    assert len([*itertools.groupby(ordered, key=_kind)]) == len(firsts)


def _kind(value: object) -> type:
    return float if type(value) is int else type(value)


class TestAConditional:
    """An ``if`` is one union, its three schemas read under the ``type`` around them."""

    @pytest.mark.parametrize(
        "schema",
        [
            {"if": {"minimum": 2}, "then": True, "else": {"minProperties": 2}},
            {"if": {"minProperties": 2}, "then": {"minProperties": 1}},
            {"if": {"type": "string"}},
            {"if": {"minLength": 1}, "else": {"minProperties": 1}},
        ],
    )
    def test_one_that_every_value_passes_is_the_universe(self, schema):
        assert compile_schema(True).relation_to(compile_schema(schema)) == "subset"

    @pytest.mark.parametrize(
        "schema",
        [
            {"if": {"type": "string"}},
            {"if": {"const": "a"}, "then": {"minProperties": 1}},
            {"if": {"minLength": 1}, "else": {"minProperties": 1}},
        ],
    )
    def test_one_that_every_value_of_a_field_passes_leaves_the_field_open(self, schema):
        fields = compile_schema({"type": "object", "properties": {"k": schema}})
        assert OBJECT.relation_to(fields) == "subset"

    def test_a_branch_left_out_leaves_one_union(self):
        condition, held = Validator({"k": str, str: JSON}), Validator({"x": int, str: JSON})
        asks = {"properties": {"k": {"type": "string"}}, "required": ["k"]}
        wants = {"properties": {"x": {"type": "integer"}}, "required": ["x"]}
        held = compile_schema({"type": "object", **wants})
        assert compile_schema({"type": "object", **asks}) == condition
        for schema, union_of_them in (
            ({"if": asks, "then": wants}, union(complement(condition), held)),
            ({"if": asks, "else": wants}, union(condition, held)),
            (
                {"if": asks, "then": wants, "else": {"maxProperties": 1}},
                union(
                    intersection(condition, held),
                    intersection(complement(condition), Annotated[dict[str, Any], MaxLen(1)]),
                ),
            ),
        ):
            assert compile_schema({"type": "object", **schema}) == intersection(
                OBJECT, union_of_them
            )

    @pytest.mark.parametrize("seed", range(4))
    def test_a_value_passes_the_branch_its_condition_picks(self, seed):
        rng = random.Random(seed)
        parts: list[Any] = [
            {"type": "string"},
            {"const": "a"},
            {"minimum": 1},
            {"minLength": 2},
            {"required": ["k"]},
            {"properties": {"k": {"const": "a"}}, "required": ["k"]},
            {"not": {"required": ["x"]}},
            True,
            False,
        ]
        values = [None, True, 0, 1, 1.5, "a", "ab", [], ["a"], {}, {"k": "a"}, {"k": 1, "x": 1}]
        for _ in range(40):
            schema = {word: rng.choice(parts) for word in ("if", "then", "else")}
            if rng.random() < 0.5:
                del schema[rng.choice(["then", "else"])]
            typed = rng.choice([{}, {"type": "object"}, {"type": ["string", "null"]}])
            asked, whole = compile_schema(schema["if"]), compile_schema({**typed, **schema})
            kinds = compile_schema(typed)
            for value in values:
                picked = schema.get("then" if asked.is_valid(value) else "else", True)
                held = kinds.is_valid(value) and compile_schema(picked).is_valid(value)
                assert whole.is_valid(value) is held, (schema, typed, value)
            assert not whole.is_valid((1,))


class TestACountOverItsOwnDefinition:
    """A count of a definition that reaches itself compiles it again, as it was read."""

    def test_it_asserts_the_formats_the_schema_asserts(self):
        itself = {"$ref": "#/$defs/node"}
        address = {"type": "string", "format": "email"}
        node = {"anyOf": [address, {"type": "array", "contains": itself, "minContains": 2}]}
        schema = {**itself, "$defs": {"node": node}}
        assert compile_schema(schema).is_valid(["a@b.test", "x"])
        asserting = compile_schema(schema, assert_format=True)
        assert asserting.is_valid(["a@b.test", "c@d.test", "x"])
        assert not asserting.is_valid(["a@b.test", "x"])

    def test_it_resolves_its_references_under_the_base_around_it(self):
        # `#/$defs/word` is the word of the resource the count stands in, not the root's.
        counted = {"anyOf": [{"$ref": "#/$defs/word"}, {"$ref": "root#/$defs/node"}]}
        leaf = {"$id": "leaf", "type": "array", "contains": counted, "minContains": 2}
        leaf["$defs"] = {"word": {"const": "leaf"}}
        node = {"anyOf": [{"type": "null"}, leaf]}
        root = {"$id": "https://example.test/root", "$ref": "#/$defs/node"}
        root["$defs"] = {"word": {"const": "root"}, "node": node}
        read = compile_schema(root)
        assert read.is_valid(["leaf", "leaf", "root"])
        assert read.is_valid(["leaf", ["leaf", None], "root"])
        assert not read.is_valid(["leaf", "root"])


def test_json_key_equates_one_and_one_point_zero_but_not_true():
    assert json_key([1, {"a": 2.0}]) == json_key([1.0, {"a": 2}])
    assert json_key(1) != json_key(True)


def test_a_value_no_json_text_reads_is_keyed_equal_to_itself_alone():
    # Both sets stay alive, so neither key's identity is reused for the other.
    one, other = {1, 2}, {1, 2}
    assert json_key(one) == json_key(one)
    assert json_key(one) != json_key(other)


@pytest.mark.parametrize("key", ["minLength", "maxLength", "minItems", "maxItems"])
def test_an_integral_float_count_is_its_integer_and_leaves_the_integer_intact(key):
    # 7.0 and 7 are one number; reading 7.0 must not change what a later 7 compiles to.
    as_float = compile_schema({key: 7.0})
    as_int = compile_schema({key: 7})
    for value in ("x" * 6, "x" * 7, "x" * 8, [0] * 6, [0] * 7, [0] * 8):
        assert as_float.is_valid(value) == as_int.is_valid(value)


def test_an_integral_float_is_read_alike_by_integral_and_fractional_steps():
    value = float(3 * 2**70)
    assert compile_schema({"multipleOf": 3}).is_valid(value)
    assert compile_schema({"multipleOf": 1.5}).is_valid(value)
    assert compile_schema({"multipleOf": 0.0001}).is_valid(0.0075)


def test_a_schema_past_valgebras_nesting_limit_is_refused_not_raised():
    schema = {"type": "string"}
    for _ in range(80):
        schema = {"properties": {"a": schema}}
    with pytest.raises(Unsupported, match=r"^valgebra refuses the schema: schema nesting is too"):
        compile_schema(schema)


def test_a_meet_past_valgebras_node_limit_is_refused_though_each_keyword_is_within_it():
    # Each keyword's set is built; their meet spans 103,079 nodes, past valgebra's 100,000,
    # and is refused as the schema's whether read whole, as a body, as both, or as a branch.
    schema = {"prefixItems": [True] * 320, "not": {"prefixItems": [True] * 319}}
    compiler = Compiler(schema)
    for keyword in ("prefixItems", "not"):
        compiler.compile({keyword: schema[keyword]})
    for read in (
        compiler.compile,
        compiler.compile_body,
        compiler.compile_with_body,
        compiler.applied,
    ):
        with pytest.raises(Unsupported, match="valgebra refuses the schema: schema is too large"):
            read(schema)


def test_a_type_name_no_kind_holds_is_refused_where_the_keyword_compiles():
    # `_check_shapes` refuses such a name before any keyword compiles, so no schema reaches
    # the handler with one; asked directly, the handler refuses it too.
    with pytest.raises(Unsupported, match="unknown type 'thing'"):
        schema_module._type(Compiler({}), {"type": ["string", "thing"]})


def test_a_property_name_with_a_lone_surrogate_is_refused():
    words = r"^property name 'a\\ud800' holds a lone surrogate, which is no Unicode text$"
    with pytest.raises(Unsupported, match=words):
        compile_schema({"properties": {"a\ud800": {}}})


def test_a_property_name_past_ascii_with_no_surrogate_is_a_name():
    s = compile_schema({"properties": {"é": {"type": "integer"}}})
    assert s.is_valid({"é": 1})
    assert not s.is_valid({"é": "1"})


@pytest.mark.parametrize(
    "schema",
    [
        {"const": {"f": {1: 2}}},
        {"enum": [{1: 2}]},
        {"properties": {1: {}}},
        {"patternProperties": {1: {}}},
        {"dependentSchemas": {1: {}}},
        {"dependentRequired": {1: ["a"]}},
        {"unevaluatedProperties": False, "dependentSchemas": {1: {}}},
    ],
    ids=[
        "const",
        "enum",
        "properties",
        "patternProperties",
        "dependentSchemas",
        "dependentRequired",
        "dependentSchemas beside unevaluatedProperties",
    ],
)
def test_a_key_that_is_no_string_is_refused_as_no_json_value(schema):
    with pytest.raises(Unsupported, match=r"^(property name|pattern) 1 is no string, as a JSON"):
        compile_schema(schema)


def test_a_pattern_key_that_is_no_string_is_refused_where_the_document_is_read():
    compiler = Compiler({"patternProperties": {1: {}}})
    with pytest.raises(Unsupported, match=r"^pattern 1 is no string"):
        compiler.below(("a",))
    with pytest.raises(Unsupported, match=r"^pattern 1 is no string"):
        compiler.keywords_failed({"a": 1}, ("a",))


def test_a_draft_07_document_compiles_only_through_upgrade():
    schema = {
        "$schema": "http://json-schema.org/draft-07/schema#",
        "definitions": {"s": {"type": "string"}},
        "properties": {"x": {"$ref": "#/definitions/s", "maxLength": 1}},
    }
    said = (
        "a draft-07 document is read through `upgrade(document)` first, as `compile_schema` "
        "reads it"
    )
    with pytest.raises(Unsupported, match=f"^{re.escape(said)}$"):
        Compiler(schema).compile(schema)
    assert compile_schema(schema).is_valid({"x": "abc"})
    newer = {**schema, "$schema": "https://json-schema.org/draft/2019-09/schema"}
    with pytest.raises(Unsupported, match=r"^a draft-2019-09 document is read through"):
        Compiler(newer).compile(newer)


def test_a_root_neither_an_object_nor_a_boolean_is_refused_by_its_kind():
    with pytest.raises(Unsupported, match=r"^a schema is an object or a boolean, got int$"):
        compile_schema(3)


def test_a_root_in_another_dialect_names_the_drafts_read():
    schema = {"$schema": "https://example.com/dialect"}
    words = r"dialect is not supported; drafts 2020-12, 2019-09, 07, 06 and 04 are$"
    with pytest.raises(UnsupportedDialect, match=words):
        Compiler(schema).compile(schema)
    for uri in (None, 1, ["https://json-schema.org/draft/2020-12/schema"]):
        with pytest.raises(UnsupportedDialect):
            compile_schema({"$schema": uri})


def test_a_definition_built_inside_another_fixpoint_is_built_again_outside_it():
    # `T` is built while `F` is open, around F's placeholder; read again from `b`, after F
    # closes, it is built anew rather than reused with a placeholder of nothing.
    defs = {
        "F": {"type": "object", "properties": {"t": {"$ref": "#/$defs/T"}}},
        "T": {"type": "object", "properties": {"f": {"$ref": "#/$defs/F"}}},
    }
    refs = {"a": {"$ref": "#/$defs/F"}, "b": {"$ref": "#/$defs/T"}}
    s = compile_schema({"$defs": defs, "properties": refs})
    assert s.is_valid({"b": {"f": {"t": {}}}})
    refused = ({"b": {"f": {"t": 1}}}, {"b": {"f": 1}}, {"a": {"t": {"f": 1}}})
    assert [s.is_valid(v) for v in refused] == [False, False, False]


_SHORT = {"type": "string", "maxLength": 3}
#: Neither holds the empty string for certain, so the text leaves the pair to valgebra.
_LONG = {"type": "string", "minLength": 2}
_PICK = {"oneOf": [{"$ref": "#/$defs/T"}, {"$ref": "#/$defs/U"}]}
_RESOURCE = {
    "$id": "http://e/r",
    "$dynamicAnchor": "n",
    "$defs": {"T": _SHORT, "U": _LONG},
    "properties": {"self": {"$dynamicRef": "#n"}, "inner": _PICK},
}


@pytest.mark.parametrize(
    "schema",
    [
        {
            # `#c` builds the index between the two uses, which reads the dynamic anchor
            # of the targets' resource; outside the dynamic scope no anchor keys a target.
            "$defs": {"T": {"$dynamicAnchor": "x", **_SHORT}, "U": _LONG, "c": {"$anchor": "c"}},
            "properties": {"p": _PICK, "q": {"$ref": "#c"}, "r": _PICK},
        },
        {
            # The targets are read inside `F` after its placeholder is used, and need none.
            "$defs": {
                "F": {
                    "type": "object",
                    "properties": {"self": {"$ref": "#/$defs/F"}, "pick": _PICK},
                },
                "T": _SHORT,
                "U": _LONG,
            },
            "properties": {"f": {"$ref": "#/$defs/F"}, "g": _PICK},
        },
        {
            # Under the dynamic scope, the targets are read from inside their resource and
            # from outside it: entering the resource, both read in one scope.
            "$defs": {"r": _RESOURCE, "s": {"$id": "http://e/s", "$dynamicAnchor": "n"}},
            "properties": {
                "viaR": {"$ref": "http://e/r"},
                "outer": {
                    "oneOf": [{"$ref": "http://e/r#/$defs/T"}, {"$ref": "http://e/r#/$defs/U"}]
                },
            },
        },
    ],
    ids=["across the index", "inside a fixpoint", "across the dynamic scope"],
)
def test_a_target_named_at_two_uses_is_compiled_once_and_its_one_of_asked_once(schema):
    # Each target compiles to one set object, so the two `oneOf`s naming them ask valgebra
    # whether the two meet once.
    compiler = Compiler(schema)
    compiler.compile(schema)
    assert len(compiler.asked) == 1


def test_a_schema_nested_to_the_depth_limit_compiles_and_one_past_it_is_refused():
    schema: object = True
    for _ in range(schema_module.MAX_SCHEMA_DEPTH):
        schema = {"not": schema}
    Compiler(schema).compile(schema)
    deeper = {"not": schema}
    words = f"^the schema nests past {schema_module.MAX_SCHEMA_DEPTH} levels, valgebra's depth"
    with pytest.raises(Unsupported, match=words):
        Compiler(deeper).compile(deeper)


@pytest.mark.parametrize(
    "schema",
    [{"enum": [1, 2], "minimum": 0}, {"const": "a", "maxLength": 3}],
    ids=["enum", "const"],
)
def test_a_schema_its_values_pin_is_not_met_with_the_universe_again(schema):
    # A guard reaches past the universe, but the listed values lie inside it: the set is the
    # keywords' meet alone, its body.
    compiler = Compiler(schema)
    assert compiler.compile(schema) == compiler.compile_body(schema)


def test_the_largest_operand_is_handed_to_valgebra_first():
    # valgebra writes again every node of an operand that is not the first, and the set is one
    # either way: of two of one size, the first written stays first.
    big = {"type": "object", "properties": {"k": _STR, "l": _STR}}
    small, other = {"minimum": 1}, {"maximum": 9}
    compiler = Compiler({})
    assert compiler.all_of([small, big, other]) == [
        compile_schema(big),
        compiler.applied(small),
        compiler.applied(other),
    ]
    record, size = compiler.named({"a": small, "b": big, "c": other, "d": big}, ["b"])
    assert list(record) == ["b", "a?", "c?", "d?"]
    assert size == 3
    assert list(compiler.named({"a": big, "b": small}, [])[0]) == ["a?", "b?"]
    assert compiler.named({}, []) == ({}, 0)
    for schema, order in (
        ({"minimum": 1, "properties": {"b": big}, "maxLength": 2}, ("properties", "minimum")),
        # A part of one schema object is larger than one of none, and the first of two of a size.
        ({"minimum": 1, "items": small, "contains": other}, ("items", "minimum", "contains")),
    ):
        parts, _ = compiler._parts(schema)
        alone = [compiler._parts({keyword: schema[keyword]})[0][0] for keyword in order]
        assert parts[: len(alone)] == alone
    assert compiler.all_of([True, small, other]) == [
        compiler.applied(small),
        anything,
        compiler.applied(other),
    ]


def test_the_largest_field_of_a_record_leads_it(monkeypatch):
    orders = []
    of_record = schema_module._of_record
    monkeypatch.setattr(
        schema_module, "_of_record", lambda *of: orders.append([*of[0]]) or of_record(*of)
    )
    small, big = {"minimum": 1}, {"type": "object", "required": ["k"]}
    two = {"allOf": [small, small]}
    compiler = Compiler({})
    # A size is read off a count that others have raised.
    compiler.compile(two)
    for named, others in ((two, small), (small, two), (small, small), (big, True)):
        compiler.compile(
            {"type": "object", "properties": {"a": named}, "required": ["a"]}
            | {"additionalProperties": others}
        )
    assert [order[-1] for order in orders if "a" in order] == [str, "a", str, str]


def test_a_record_closed_by_a_schema_of_no_value_has_no_clause_for_it():
    none = {"allOf": [{"type": "string"}, {"type": "null"}]}
    closed = {"type": "object", "properties": {"a": True}, "additionalProperties": none}
    with pytest.raises(ValidationError) as refused:
        compile_schema(closed).validate({"b": 1})
    with pytest.raises(ValidationError) as expected:
        compile_schema({**closed, "additionalProperties": False}).validate({"b": 1})
    assert refused.value.errors == expected.value.errors


def test_a_new_compiler_has_read_nothing():
    compiler = Compiler({})
    assert (compiler.compiled, compiler.by_clauses_read, compiler.by_predicate_read) == (0, 0, 0)
    assert compiler.nesting_read is False


def test_a_set_compiled_for_a_callback_is_the_one_built_now():
    compiler = Compiler({})
    built, get = compiler.compile_closed({"type": "string", "minLength": 1})
    assert get() is built


def test_a_set_compiled_again_for_a_callback_is_compiled_once(monkeypatch):
    # A `oneOf` counted at membership reads its branches as sets, and the one reaching the root
    # holds the placeholder of the fixpoint being built: it is compiled again the first time its
    # getter is read, and every later read hands that set back.
    one_of = {"oneOf": [{"$ref": "#"}, _INT, {"minimum": 2}]}
    schema = {"type": "object", "properties": {"k": one_of}}
    read: list[tuple[Validator[Any], Callable[[], Validator[Any]]]] = []
    compile_closed = Compiler.compile_closed

    def recorded(self: Compiler, part: object) -> tuple[Validator[Any], Callable[[], Any]]:
        read.append(compile_closed(self, part))
        return read[-1]

    monkeypatch.setattr(Compiler, "compile_closed", recorded)
    Compiler(schema, by_predicate=True).compile(schema)
    # A getter read compiles again, and records what that compile reads.
    (get,) = [get for built, get in list(read) if get() is not built]
    compiled = len(read)
    assert get() is get()
    assert len(read) == compiled


def _emptied(value: Any) -> None:
    """Take every key and item from the objects and arrays of ``value``, the innermost first."""
    if isinstance(value, (dict, list)):
        for inner in value.values() if isinstance(value, dict) else value:
            _emptied(inner)
        value.clear()


class TestASetReadsNothingOfItsDocumentOnceCompiled:
    """The caller may edit a document, the ones beside it and the keywords' mapping."""

    @staticmethod
    def node(one: dict[str, Any], again: str = "$ref", name: str = "#") -> dict[str, Any]:
        """Return the objects whose ``k`` holds two elements that are a node or a ``one``.

        Inside the fixpoint the predicate counting them reads a set the fixpoint leaves open,
        which is built at the first check that asks it.
        """
        either = {"anyOf": [{again: name}, one]}
        return {"type": "object", "properties": {"k": {"contains": either, "minContains": 2}}}

    @staticmethod
    def checked(
        root: Any,
        documents: dict[str, Any] | None = None,
        keywords: dict[str, Keyword] | None = None,
    ) -> None:
        s = Compiler(root, documents=documents, keywords=keywords).compile(root)
        for given in (root, documents, keywords):
            _emptied(given)
        for inner, held in (([1, 1, "x"], True), ([1, 2, 2], False), ([1, "x", "x"], False)):
            assert s.is_valid({"k": inner}) is held
            assert s.is_valid({"k": [1, {"k": inner}, "x"]}) is held

    def test_of_the_root(self):
        self.checked(self.node({"const": 1}))

    def test_of_a_supplied_document(self):
        self.checked({"$ref": "http://e/n"}, {"http://e/n": self.node({"const": 1})})

    def test_of_what_the_dynamic_scope_binds(self):
        # `r` and `n` both set `x`, and the scope, which entered `r` first, binds it to `r`.
        node = self.node({"const": 1}, "$dynamicRef", "#x")
        named = {"$id": "http://e/n", "$defs": {"y": {"$dynamicAnchor": "x"}}, **node}
        root = {"$id": "http://e/r", "$dynamicAnchor": "x", "$ref": "http://e/n"}
        self.checked(root, {"http://e/n": named})

    def test_of_a_registered_keyword(self):
        keywords = {"x-in": Keyword("number", lambda number, of: number in of)}
        self.checked(self.node({"type": "number", "x-in": [1]}), keywords=keywords)

    def test_a_part_found_twice_is_copied_once(self):
        # One object at two places is one copy at both, and a value that is neither an array
        # nor an object, as an annotation may hold, is kept as it is.
        part, note = {"type": "integer"}, (1, 2)
        copy = schema_module._copied({"a": part, "b": [part], "x-note": note}, {})
        assert copy["a"] is copy["b"][0]
        assert copy["a"] == part
        assert copy["a"] is not part
        assert copy["x-note"] is note


def test_a_schema_read_whole_and_to_complement_is_one_of_each():
    compiler = Compiler({})
    for schema in (True, False, {"type": "string", "minLength": 1}, {"minLength": 1}, {"x": 1}):
        whole, body = compiler.compile_with_body(schema)
        assert whole == compiler.compile(schema)
        assert body == compiler.compile_body(schema)


def test_a_root_a_reference_names_is_refused_as_one_compiled():
    older = {
        "$schema": "http://json-schema.org/draft-07/schema#",
        "properties": {"a": {"$ref": "#"}},
    }
    with pytest.raises(Unsupported, match="a draft-07 document is read through `upgrade"):
        Compiler(older).compile(older["properties"]["a"])


def test_a_refinement_of_the_kind_its_type_names_is_a_validator():
    compiler = Compiler({})
    compiler._typed.append(frozenset({"string"}))
    guarded = compiler.guard("string", Annotated[str, MinLen(2)])
    assert isinstance(guarded, Validator)
    assert guarded == Validator(Annotated[str, MinLen(2)])


def test_each_schema_object_compiled_is_held_by_its_identity():
    sub = {"minimum": 1}
    root = {"properties": {"a": sub}}
    compiler = Compiler(root)
    compiler.compile(root)
    assert compiler._shaped[id(sub)] is sub
    assert compiler._shaped[id(root)] is root


def test_a_reference_alone_is_read_without_the_keywords_around_it(monkeypatch):
    read = []
    compile_object = Compiler._compile_object
    monkeypatch.setattr(
        Compiler,
        "_compile_object",
        lambda self, schema, *among: read.append(schema) or compile_object(self, schema, *among),
    )
    beside = dict.fromkeys(schema_module._REFERENCE_ALONE, "s")
    texts = dict.fromkeys(schema_module._KIND_AND_FORMAT, "s") | {"type": "string"}
    alone = {"$ref": "#/$defs/t"}
    target = {"minimum": 1}
    root = {"$defs": {"t": target}, "allOf": [alone, {**beside, **alone}, texts]}
    compile_schema(root)
    assert read == [root, target]


def test_a_keyword_outside_the_vocabularies_is_met_once_and_kept_as_an_annotation(monkeypatch):
    read = []
    compile_object = Compiler._compile_object
    monkeypatch.setattr(
        Compiler,
        "_compile_object",
        lambda self, schema, *among: read.append(schema) or compile_object(self, schema, *among),
    )
    marked = {name: {"type": "string", "x-order": name} for name in "abc"}
    told = {"d": {"x-order": 4, "type": ["integer", "null"]}}
    # A keyword met elsewhere is another, and a keyword of a vocabulary is read all the same.
    others = {
        "f": {"type": "string", "x-new": 1},
        "g": {"type": "string", "x-order": 1, "not": True},
    }
    root = {"properties": {**marked, **told, **others}}
    built = compile_schema(root)
    assert read == [root, marked["a"], others["f"], others["g"]]
    plain = {name: {"type": "string"} for name in "abcf"}
    bare = {**plain, "d": {"type": ["integer", "null"]}, "g": False}
    assert built == compile_schema({"properties": bare})


def test_a_reading_at_once_is_asked_of_the_objects_it_may_read(monkeypatch):
    asked = []
    for reading in ("_refined", "_contained"):
        kept = getattr(Compiler, reading)
        monkeypatch.setattr(
            Compiler,
            reading,
            lambda self, schema, named, kept=kept: (
                asked.append(schema) or kept(self, schema, named)
            ),
        )
    text, null = {"type": "string"}, {"type": "null"}
    several = {"a": {"anyOf": [text, null]}, "b": {"allOf": [text, {"not": null}]}, "c": {}}
    several |= {"d": {"type": ["string", "null"], "maxLength": 1}, "e": {"minLength": 1}}
    compile_schema({"properties": several})
    assert asked == []
    told = {"a": {"enum": ["x"]}, "b": {"const": "x"}, "c": {"type": "array", "items": text}}
    compile_schema({"properties": told})
    assert asked == list(told.values())


def test_the_first_refinement_an_object_holds_tells_the_one_reader_asked(monkeypatch):
    asked = []
    row = [
        (keyword, keywords, lambda *_, keyword=keyword: asked.append(keyword))
        for keyword, keywords, _ in schema_module._REFINING["string"]
    ]
    monkeypatch.setitem(schema_module._REFINING, "string", row)
    told = {"enum": ["a"], "minLength": 1, "maxLength": 2, "pattern": "a", "const": "a"}
    for keyword, value in told.items():
        compile_schema({"properties": {"a": {"type": "string", keyword: value}}})
    assert asked == list(told)
    # Every annotation at once leaves it the one refinement it is.
    beside = dict.fromkeys(schema_module._KIND_AND_FORMAT, "s") | {"type": "string"}
    compile_schema({"properties": {"a": {**beside, "enum": ["a"]}}})
    assert asked.pop() == "enum"
    # Two refinements are read keyword by keyword, and no reader is asked.
    compile_schema({"properties": {"a": {"type": "string", "enum": ["a"], "const": "a"}}})
    compile_schema({"properties": {"a": {"type": "string", "minLength": 1, "const": "a"}}})
    assert asked == list(told)


def test_the_unknown_keywords_of_a_document_are_kept_in_one_set():
    # A copy for each would read a document of `n` such keywords in `n` squared.
    compiler = Compiler({"type": "string", "x-a": 1})
    compiler.compile(compiler.root)
    kept = compiler._beside_a_kind
    compiler.compile({"type": "string", "x-b": 1})
    assert compiler._beside_a_kind is kept
    assert kept == schema_module._KIND_AND_FORMAT | {"x-a", "x-b"}


def test_a_branch_of_an_unknown_keyword_alone_is_the_set_it_is_where_first_met():
    listed, marked = {"enum": ["", 1]}, {"x-mark": 1}
    first = compile_schema({"oneOf": [listed, marked]})
    again = compile_schema({"allOf": [marked, {"oneOf": [listed, marked]}]})
    assert repr(again) == repr(first)


def test_a_registered_keyword_is_read_in_each_schema_object_that_holds_it():
    keywords = {"x-in": Keyword("number", lambda number, of: number in of)}
    held = {name: {"type": "integer", "x-as": 0, "x-in": [n]} for n, name in enumerate("abc")}
    s = compile_schema({"properties": held}, keywords=keywords)
    assert s.is_valid({"a": 0, "b": 1, "c": 2})
    assert not any(s.is_valid({name: 3}) for name in "abc")


def test_a_recursion_keyword_an_older_document_leaves_unread_is_refused_beside_it():
    older = {
        "$schema": "https://json-schema.org/draft/2019-09/schema",
        "properties": {"a": {"type": "string", "$recursiveAnchor": True}},
    }
    documents = {"http://example.com/older": older}
    schema = {"allOf": [{"$ref": "http://example.com/older"}]}
    assert not compile_schema(schema, documents=documents).is_valid({"a": 1})
    beside = {"properties": {"b": {"type": "string", "$recursiveAnchor": True}}}
    with pytest.raises(Unsupported, match=re.escape("'$recursiveAnchor' is not supported")):
        compile_schema({**schema, **beside}, documents=documents)


def test_a_branch_is_read_under_the_base_it_is_met_at():
    # One object under two resources, whose `$ref` names a schema of each.
    shared = {"oneOf": [{"$ref": "#/$defs/x", "maximum": 9}, {"type": "null"}]}
    defs = {"a": {"type": "integer"}, "b": {"type": "string"}}
    inside = {
        name: {"$id": name, "$defs": {"x": x}, "properties": {"v": shared}}
        for name, x in defs.items()
    }
    s = compile_schema({"$id": "http://e/r", "properties": inside})
    assert s.is_valid({"a": {"v": 1}, "b": {"v": "s"}})
    assert not s.is_valid({"a": {"v": "s"}})
    assert not s.is_valid({"b": {"v": 1}})


def test_a_schema_that_is_a_dict_s_subclass_is_one_among_others():
    class Mine(dict[str, object]):
        pass

    s = compile_schema({"allOf": [Mine(type="integer"), {"minimum": 1}, True]})
    assert [s.is_valid(v) for v in (1, 0, "a")] == [True, False, False]


def test_a_value_no_document_holds_is_left_by_the_nesting_check():
    schema = {"type": "integer", "default": object(), "examples": [(1,), Fraction(1, 2)]}
    assert compile_schema(schema).is_valid(1)


def test_an_older_document_s_nesting_is_read_once(monkeypatch):
    read = []
    check = schema_module._check_nesting
    monkeypatch.setattr(
        schema_module, "_check_nesting", lambda document: read.append(document) or check(document)
    )
    older = {"$schema": "http://json-schema.org/draft-07/schema#", "items": [{"type": "string"}]}
    compile_schema(older)
    assert read == [older]
    read.clear()
    compile_schema({"type": "string", "minLength": 1})
    assert len(read) == 1


def test_a_number_s_exclusive_bound_is_a_number_past_draft_4():
    schema = {"exclusiveMinimum": 1, "not": {"items": [{"type": "null"}]}}
    for draft in (6, 7, schema_module.DRAFT2019):
        assert upgrade(schema, draft) == {
            "exclusiveMinimum": 1,
            "not": {"prefixItems": [{"type": "null"}]},
        }


def test_a_reference_inside_a_fixpoint_counts_as_the_set_it_names():
    # `leaf` names `tree`, so its set holds the placeholder of the fixpoint being built, and is
    # kept for the two uses inside it.
    defs = {
        "tree": {"type": "object", "properties": {k: {"$ref": "#/$defs/leaf"} for k in "lr"}},
        "leaf": {"patternProperties": {"^a": {"$ref": "#/$defs/tree"}}, "minProperties": 1},
    }
    root = {"$defs": defs, "$ref": "#/$defs/tree"}
    compiler = Compiler(root)
    compiler.compile(root)
    # The root, the tree, and for each use the reference, the leaf and the reference in it.
    assert compiler.compiled == 2 + 2 * 3
    # Once for the leaf's patterns, and once for its second use.
    assert compiler.by_clauses_read == 2
    again = {
        "$defs": {"k": {"patternProperties": {"a": True}}},
        "allOf": [{"$ref": "#/$defs/k"}] * 3,
    }
    compiler = Compiler(again)
    compiler.compile(again)
    assert compiler.by_clauses_read == 3


def test_a_reference_counts_as_the_set_it_names():
    # A set kept for a second use counts there as it did where it was built, so the part
    # holding it is the largest at both.
    big = {"type": "object", "properties": {"k": _STR, "l": _STR}}
    compiler = Compiler({"$defs": {"big": big}})
    sizes = []
    for _ in range(2):
        before = compiler.compiled
        compiler.compile({"allOf": [{"minimum": 1}, {"$ref": "#/$defs/big"}]})
        sizes.append(compiler.compiled - before)
    assert sizes == [6, 6]


@pytest.mark.parametrize(
    ("schema", "words"),
    [
        ({"type": "text"}, "keyword 'type' holds 'text', as no schema may"),
        ({"type": ["string", "string"]}, "keyword 'type' holds .*, as no schema may"),
        ({"type": None}, "keyword 'type' holds None, as no schema may"),
        ({"type": []}, "keyword 'type' holds .*, as no schema may"),
        ({"$ref": 1}, "keyword '\\$ref' holds 1, as no schema may"),
        ({"$ref": "#/$defs/none", "title": "t"}, "none"),
    ],
)
def test_a_type_or_a_reference_alone_is_refused_as_beside_another_keyword(schema, words):
    for nested in ({"properties": {"a": schema}}, {"properties": {"a": {"minimum": 1, **schema}}}):
        with pytest.raises(Unsupported, match=words):
            compile_schema(nested)


def test_a_type_alone_is_the_set_kept_for_it():
    compiler = Compiler({"$defs": {"t": _STR}})
    beside = {"title": "t", "description": "d", "default": 1, "examples": [1], "format": "date"}
    compiler.compile({"allOf": [{"type": "string"}]})
    for schema, kept in (
        ({"type": "string", **beside}, schema_module.KINDS["string"]),
        ({**beside}, JSON),
        ({"type": ["string", "null"]}, schema_module._any_of_kinds(("string", "null"))),
    ):
        assert compiler._at_once(schema) is kept
    asserting = Compiler({}, assert_format=True)
    assert asserting._at_once({"type": "string", "format": "date"}) is None
    assert asserting._at_once({"type": "string"}) is schema_module.KINDS["string"]
    assert compiler._at_once({"type": "string", "minLength": 1}) is None


#: Schema objects of one refinement each, a value of each and one that is none.
_ONE_REFINEMENT: tuple[tuple[dict[str, Any], object, object], ...] = (
    ({"type": "string", "minLength": 2}, "ab", "a"),
    ({"type": "string", "maxLength": 1}, "a", "ab"),
    ({"type": "string", "minLength": 1, "maxLength": 2}, "a", "abc"),
    ({"type": "string", "pattern": "^a"}, "ab", "b"),
    ({"type": "string", "enum": ["a", "b", "a"]}, "b", "c"),
    ({"type": "string", "const": "a"}, "a", "b"),
    ({"enum": ["a", "b"]}, "b", 1),
    ({"const": "a"}, "a", None),
    ({"type": "integer", "minimum": 1}, 1.0, 0),
    ({"type": "integer", "maximum": 1.0}, 1, 2),
    ({"type": "number", "exclusiveMinimum": 0}, 0.5, 0),
    ({"type": "number", "exclusiveMaximum": 1.5}, 1, 1.5),
)


def _inside(schema: dict[str, Any], **options: Any) -> Compiler:
    """Return a compiler with a compile of a schema object holding ``schema`` under way."""
    compiler = Compiler({"properties": {"a": schema}}, **options)
    compiler._bases.append("")
    return compiler


@pytest.mark.parametrize(("schema", "value", "other"), _ONE_REFINEMENT)
def test_one_refinement_of_a_scalar_is_read_at_once_and_kept(schema, value, other):
    beside = {"title": "t", "description": "d", "format": "date"}
    compiler = _inside(schema)
    built = compiler._at_once(schema)
    assert built is compiler._at_once({**beside, **schema}) is _inside(schema)._at_once(schema)
    assert built is not None
    assert (built.is_valid(value), built.is_valid(other)) == (True, False)
    # It is the set, the size and the record a compile keyword by keyword makes of it.
    slowly = _inside(schema)
    parts, met = slowly._compile_object(schema)
    assert repr(built) == repr(schema_module._whole(parts, met=met))
    assert slowly.patterns == compiler.patterns
    assert (slowly.compiled, compiler.compiled) == (1, 2)
    assert compiler._shaped[id(schema)] is schema


@pytest.mark.parametrize(
    "schema",
    [
        {"type": "string", "minLength": 1.0, "pattern": "a"},
        {"type": "string", "maxLength": None, "pattern": "a"},
        {"type": "string", "enum": ["a", "b"], "const": "a"},
        {"enum": ["a", "b"], "const": "a"},
        {"enum": ["a", 1]},
        {"enum": []},
        {"const": 1},
        {"type": ["string", "null"], "minLength": 1},
        {"type": "string", "minLength": 1.0},
        {"type": "string", "minLength": 1, "x-mine": 1},
        {"type": "integer", "minimum": 1, "multipleOf": 2},
        {"type": "boolean", "minLength": 1},
        {"minLength": 1},
    ],
)
def test_a_schema_of_more_than_one_refinement_is_read_whole(schema):
    compiler = _inside(schema)
    assert compiler._at_once(schema) is None
    assert (compiler.compiled, compiler._shaped, compiler.patterns) == (0, {}, {})


def test_a_pattern_under_lengths_is_read_at_once_as_it_is_read_whole():
    for schema, held, refused in (
        ({"type": "string", "minLength": 2, "maxLength": 3, "pattern": "^a"}, "ab", "a"),
        ({"maxLength": 3, "pattern": "^a", "type": "string"}, "ab", "abcd"),
    ):
        compiler, slowly = _inside(schema), _inside(schema)
        built = compiler._at_once(schema)
        parts, met = slowly._compile_object(schema)
        assert repr(built) == repr(schema_module._whole(parts, met=met))
        assert (compiler.compiled, compiler.patterns) == (slowly.compiled, slowly.patterns)
        whole = compile_schema({"items": schema})
        assert (whole.is_valid([held]), whole.is_valid([refused])) == (True, False)


def test_a_format_that_asserts_is_no_annotation_beside_a_refinement():
    dated = {"type": "string", "maxLength": 10, "format": "date"}
    for asserting, at_once in ((False, True), (True, False), (("date",), False)):
        built = _inside(dated, assert_format=asserting)._at_once(dated)
        assert (built is not None) is at_once
        s = compile_schema({"properties": {"a": dated}}, assert_format=asserting)
        assert s.is_valid({"a": "soon"}) is at_once
        assert s.is_valid({"a": "2026-12-27"})
    assert _inside(dated, assert_format=True)._at_once({"type": "string", "maxLength": 10})


@pytest.mark.parametrize(
    ("schema", "words"),
    [
        ({"type": "string", "minLength": None}, "minLength None is not a non-negative integer"),
        ({"type": "string", "maxLength": True}, "maxLength True is not a non-negative integer"),
        ({"type": "string", "minLength": -1}, "minLength -1 is not a non-negative integer"),
        ({"type": "string", "minLength": 2**63}, "valgebra refuses the schema: min_length"),
        ({"type": "string", "pattern": 1}, "keyword 'pattern' holds 1, as no schema may"),
        ({"type": "string", "pattern": "("}, "pattern '\\(' holds an unclosed group"),
        ({"type": "string", "enum": "ab"}, "keyword 'enum' holds 'ab', as no schema may"),
        ({"enum": 1}, "keyword 'enum' holds 1, as no schema may"),
        ({"type": "integer", "minimum": None}, "keyword 'minimum' holds None, as no schema may"),
        ({"type": "number", "maximum": True}, "keyword 'maximum' holds True, as no schema may"),
        ({"type": "", "enum": ["a"]}, "keyword 'type' holds '', as no schema may"),
    ],
)
def test_a_refinement_no_schema_may_hold_is_refused_in_the_words_of_its_keyword(schema, words):
    # Once to be refused and again beside what is kept of the first.
    compile_schema({"properties": {"a": {"type": "integer", "minimum": 1, "maximum": 1}}})
    for _ in range(2):
        with pytest.raises(Unsupported, match=words):
            compile_schema({"properties": {"a": schema}})


@pytest.mark.parametrize(
    "schema",
    [
        {"type": "array", "items": {"type": "string", "minLength": 1}},
        {"type": "array", "items": {"minLength": 1}, "title": "t"},
        {"type": "array", "items": False},
        {"type": "object", "properties": {"a": {"enum": ["x"]}, "b?": True}, "required": ["b?"]},
        {"type": "object", "properties": {"a": {"minimum": 1}}, "additionalProperties": False},
        {"type": "object", "required": ["a", "b"], "additionalProperties": {"type": "null"}},
        {"type": "array", "items": {"type": "string"}, "minItems": 1},
        {"maxItems": 3, "minItems": 1, "items": {"type": "string"}, "type": "array"},
        {"type": "object", "properties": {"a": {"minimum": 1}}, "minProperties": 1},
        {"type": "object", "maxProperties": 2, "additionalProperties": {"type": "null"}},
    ],
)
def test_an_array_or_an_object_of_its_own_keywords_is_the_set_of_their_group(schema):
    compiler, slowly = _inside(schema), _inside(schema)
    built = compiler._at_once(schema)
    parts, met = slowly._compile_object(schema)
    assert repr(built) == repr(schema_module._whole(parts, met=met))
    assert (compiler.compiled, compiler.patterns) == (slowly.compiled, slowly.patterns)
    assert compiler._shaped == slowly._shaped
    assert compiler._shaped[id(schema)] is schema
    assert (compiler._typed, compiler._escaped) == ([], [])


@pytest.mark.parametrize(
    "schema",
    [
        {"type": "array", "items": {}, "uniqueItems": True},
        {"type": "array", "items": {}, "minItems": 1.0},
        {"type": "object", "patternProperties": {"a": True}},
        {"type": "object", "properties": {}, "$id": "x"},
        {"type": ["array"], "items": {}},
    ],
)
def test_a_container_of_another_group_s_keywords_is_read_whole(schema):
    compiler = _inside(schema)
    assert compiler._at_once(schema) is None
    assert (compiler.compiled, compiler._shaped) == (0, {})


@pytest.mark.parametrize(
    "schema",
    [
        {"type": "array", "minItems": 1},
        {"type": "array", "minItems": 1, "items": True},
        {"type": "array", "items": False, "maxItems": 1},
        {"type": "object", "minProperties": 1, "required": ["a"]},
        {"type": "object", "maxProperties": 1},
    ],
)
def test_a_count_beside_nothing_compiled_is_read_whole_in_the_order_written(schema):
    compiler, slowly = _inside(schema), _inside(schema)
    assert compiler._at_once(schema) is None
    assert (compiler.compiled, compiler._typed) == (0, [])
    parts, met = slowly._compile_object(schema)
    assert repr(compiler.compile(schema)) == repr(schema_module._whole(parts, met=met))


def test_a_container_under_a_dynamic_scope_is_read_whole():
    schema = {"type": "array", "items": {}}
    compiler = _inside(schema)
    compiler._dynamic_scope = True
    assert compiler._at_once(schema) is None


@pytest.mark.parametrize(
    ("beside", "words"),
    [
        ({"type": "array", "items": [{}]}, "keyword 'items' holds"),
        ({"type": "object", "properties": {"a": 1}}, "keyword 'properties' holds"),
        ({"type": "object", "required": ["a", "a"]}, "keyword 'required' holds"),
        ({"type": "object", "additionalProperties": None}, "keyword 'additionalProperties' holds"),
        ({"type": "array", "items": {}, "minItems": None}, "minItems None is not a non-negative"),
        ({"type": "object", "properties": {}, "maxProperties": -1}, "maxProperties -1 is not a"),
        ({"type": "array", "items": {}, "format": "date"}, None),
        ({"type": "array", "items": {}, "format": "none"}, "keyword 'format' holds 'none'"),
    ],
)
def test_a_container_s_keyword_no_schema_may_hold_is_refused_in_its_words(beside, words):
    root = {"properties": {"a": beside}}
    if words is None:
        assert compile_schema(root, assert_format=True).is_valid({"a": [1]})
        return
    with pytest.raises(Unsupported, match=words):
        compile_schema(root, assert_format=True)


def test_a_container_valgebra_refuses_is_refused_as_past_its_limit(monkeypatch):
    schema = {"type": "array", "items": {}}
    keywords, shapes, _, *counting = schema_module._CONTAINING["array"]
    for refusal, words in (
        (ValueError("too large"), "^valgebra refuses the schema: too large$"),
        (Unsupported("a keyword"), "^a keyword$"),
    ):
        reader = unittest.mock.Mock(side_effect=refusal)
        row = (keywords, shapes, reader, *counting)
        monkeypatch.setitem(schema_module._CONTAINING, "array", row)
        compiler = _inside(schema)
        with pytest.raises(Unsupported, match=words):
            compiler.compile(schema)
        reader.assert_called_once_with(compiler, schema)
        assert compiler._typed == []


def test_a_refinement_asked_alone_refuses_an_older_document():
    compiler = Compiler({"$schema": "http://json-schema.org/draft-07/schema#"})
    with pytest.raises(Unsupported, match=r"read through `upgrade\(document\)` first"):
        compiler.compile({"type": "string", "minLength": 1})


def test_a_chain_of_references_nests_as_deep_as_any_other_keyword():
    def chain(n: int) -> dict[str, Any]:
        defs = {f"d{i}": {"$ref": f"#/$defs/d{i + 1}"} for i in range(n)}
        return {"$defs": {**defs, f"d{n}": _STR}, "$ref": "#/$defs/d0"}

    # The root is a level, and so is each reference, and the string the last one names.
    most = schema_module.MAX_SCHEMA_DEPTH - 2
    assert compile_schema(chain(most)) == compile_schema(_STR)
    with pytest.raises(Unsupported, match="the schema nests past"):
        compile_schema(chain(most + 1))


def test_an_id_that_is_no_uri_is_refused_wherever_it_stands():
    bad = {"$id": "http://[x", "minimum": 1}
    for schema in (bad, {"properties": {"a": bad}}, {"not": bad}):
        with pytest.raises(Unsupported, match="Invalid IPv6 URL"):
            Compiler({"$id": "http://e/r"}).compile(schema)


def test_what_reads_a_schema_names_each_group_once_and_no_annotation():
    schema = {
        "title": "t",
        "maximum": 2,
        "x-mine": 1,
        "minimum": 1,
        "required": ["a"],
        "type": "number",
        "properties": {},
    }
    read = schema_module._checked(schema)
    assert read == [
        schema_module._READS["minimum"],
        "x-mine",
        schema_module._READS["required"],
        "type",
    ]
    assert len(set(read)) == 4


@pytest.mark.parametrize(
    ("reference", "named"),
    [
        ("http://e/b#x", {"$id": "http://e/b", "$anchor": "x"}),
        ("x", {"$id": "http://e/x", "$dynamicAnchor": "x"}),
    ],
    ids=["plain", "no-fragment"],
)
def test_a_dynamic_reference_naming_no_dynamic_anchor_leads_to_no_other(reference, named):
    # `a` binds `x` in the scope, and the reference names a plain anchor or a whole resource,
    # one that binds `x` as well: no scope chooses in the place of either.
    a = {"$id": "http://e/a", "$dynamicAnchor": "x", "$dynamicRef": reference}
    compiler = Compiler({"$defs": {"a": a, "b": {**named, **_INT}}})
    assert not compiler._reaches_itself(a, "")
    assert compiler.compile(a) == compile_schema(_INT)


def test_each_reference_is_read_once_with_the_base_around_it():
    inner = {"$id": "in", "$ref": "#x", "items": [{"$ref": "#y"}]}
    node = {
        "$id": "http://e/out",
        "allOf": [{"$ref": "#x"}, {"$ref": "#x"}, {"$dynamicRef": "#x"}],
        "properties": {"a": inner, "$ref": {"$ref": "#z"}},
        "enum": [1, "s", None],
    }
    assert set(schema_module._references(node, "http://e/root")) == {
        ("$ref", "#x", "http://e/out"),
        ("$dynamicRef", "#x", "http://e/out"),
        ("$ref", "#z", "http://e/out"),
        ("$ref", "#x", "http://e/in"),
        ("$ref", "#y", "http://e/in"),
    }


def test_an_older_schema_whose_meaning_no_draft_changed_is_the_same_object():
    unchanged = {"type": "string", "minLength": 1, "enum": ["a"]}
    schema = {"properties": {"a": unchanged, "b": {"items": [unchanged]}}}
    for draft in (4, 6, 7, schema_module.DRAFT2019):
        read: Any = upgrade(schema, draft)
        assert read["properties"]["a"] is unchanged
        assert read["properties"]["b"] == {"prefixItems": [unchanged]}
        assert read["properties"]["b"]["prefixItems"][0] is unchanged
        assert upgrade(unchanged, draft) == unchanged


def test_an_anchor_and_an_annotation_leave_the_keywords_beside_them_as_they_are():
    s = compile_schema({"$anchor": "a", "$dynamicAnchor": "b", "title": "t", "minimum": 0})
    assert s == compile_schema({"minimum": 0})


@pytest.mark.parametrize(
    ("schema", "refused"),
    [
        ({"x-unknown": 1, "minimum": 3}, [1]),
        ({"minimum": 3, "maximum": 5, "type": "integer"}, [1, "a"]),
    ],
    ids=["after an ignored keyword", "after a keyword of a group read"],
)
def test_every_keyword_after_one_passed_over_is_read(schema, refused):
    s = compile_schema(schema)
    assert [s.is_valid(v) for v in refused] == [False] * len(refused)


@pytest.mark.parametrize(
    ("schema", "opaque"),
    [
        ({"propertyNames": _ALL_WORDS}, set()),
        ({"propertyNames": {"type": "string", "pattern": "^a"}}, set()),
        ({"multipleOf": 2.0}, set()),
        ({"multipleOf": schema_module.EXACT_STEP}, set()),
        ({"multipleOf": schema_module.EXACT_STEP + 1}, {"multipleOf"}),
    ],
    ids=["every word", "a string type", "an integral float", "the last exact step", "past it"],
)
def test_a_keyword_is_read_exactly_where_it_may_be(schema, opaque):
    compiler = Compiler(schema)
    compiler.compile(schema)
    assert compiler.opaque == opaque


def test_property_names_no_string_holds_admit_no_key():
    s = compile_schema({"propertyNames": {"type": "integer"}})
    assert s.is_valid({})
    assert not s.is_valid({"a": 1})


def test_an_integral_step_past_the_exact_ones_is_its_integer():
    # An integral float is the integer it is, a value and a step alike, so it is a
    # multiple of itself; its shortest decimal, 1e+30, is another number.
    s = compile_schema({"multipleOf": 1e30})
    assert s.is_valid(1e30)
    assert s.is_valid(2e30)


def test_an_embedded_resource_in_the_roots_dialect_reads_as_its_keywords_do():
    s = Compiler(True).compile({"$id": "http://e/x", "type": "string"})
    assert s.is_valid("a")
    assert not s.is_valid(1)


def test_an_anchor_inside_items_and_a_prefix_names_its_schema():
    s = compile_schema(
        {
            "items": {"$anchor": "i", **_STR},
            "prefixItems": [{"$anchor": "p", **_INT}],
            "properties": {"a": {"$ref": "#i"}, "b": {"$ref": "#p"}},
        }
    )
    assert [s.is_valid(v) for v in ({"a": "s"}, {"b": 1})] == [True, True]
    assert [s.is_valid(v) for v in ({"a": 1}, {"b": "s"})] == [False, False]


@pytest.mark.parametrize("reference", ["#/nothing", "#/prefixItems/1"])
def test_a_pointer_past_what_the_document_holds_names_nothing(reference):
    schema = {"prefixItems": [_STR], "properties": {"a": {"$ref": reference}}}
    with pytest.raises(Unsupported, match=re.escape(f"$ref {reference!r} names nothing in the")):
        compile_schema(schema)


def test_a_document_declaring_no_dialect_is_given_one_and_any_other_kept():
    draft7 = "http://json-schema.org/draft-07/schema#"
    documents = {"u": True, "v": {"$schema": _DRAFTS["4"], "type": "string"}, "w": {}}
    assert schema_module.in_dialect(documents, draft7) == {
        "u": True,
        "v": {"$schema": _DRAFTS["4"], "type": "string"},
        "w": {"$schema": draft7},
    }


def test_upgrade_reads_a_draft_04_id_as_the_id_it_is():
    upgraded = upgrade({"$schema": _DRAFTS["4"], "id": "http://e/x", "type": "string"}, 4)
    assert upgraded == {"$schema": schema_module.DRAFT, "$id": "http://e/x", "type": "string"}


def test_a_recursive_anchor_off_a_resource_root_is_refused_in_its_words():
    draft = "https://json-schema.org/draft/2019-09/schema"
    off_root = {"properties": {"a": {"$recursiveAnchor": True}}}
    schema = {"$schema": draft, "$recursiveAnchor": True, **off_root}
    words = "keyword '$recursiveAnchor' on a schema object that starts no resource"
    with pytest.raises(Unsupported, match=f"^{re.escape(words)}$"):
        compile_schema(schema)


def test_a_union_of_one_branch_is_no_union_and_a_nested_one_is_flattened():
    assert schema_module.branches({"anyOf": [_STR]}) is None
    assert schema_module.branches({"type": ["string"]}) is None
    nested = {"anyOf": [{"anyOf": [{"const": 1}, {"const": 2}]}, {"const": 3}]}
    assert schema_module.branches(nested) == [{"const": 1}, {"const": 2}, {"const": 3}]


def test_a_pattern_of_lookaheads_alone_reads_them():
    s = compile_schema({"pattern": "^(?=a)"})
    assert s.is_valid("ab")
    assert not s.is_valid("b")


def test_lookaheads_before_an_alternation_at_the_top_level_are_refused():
    # The lookaheads would bind the first branch alone, so the pattern is no shape they read.
    with pytest.raises(Unsupported, match="outside valgebra's regex dialect"):
        compile_schema({"pattern": "^(?=x)a(b)|c"})


def test_a_failure_with_no_path_is_located_at_the_root():
    assert Compiler(_STR).located({"message": "m"}, 1) == {
        "message": "m",
        "keyword": "type",
        "keywordLocation": "/type",
    }


def test_a_step_no_item_of_a_list_answers_reaches_no_subschema():
    compiler = Compiler({"items": _STR})
    assert compiler.keywords_failed([1], ("a",)) == []
    assert compiler.keywords_failed([1], (1,)) == []


def test_a_reference_beside_unevaluated_properties_reads_no_dynamic_scope():
    # `i#n` names i's anchor; the scope would bind `n` to the root, which evaluates `a` alone.
    inner = {"$id": "http://e/i", "$dynamicAnchor": "n", "properties": {"b": True}}
    root = {
        "$id": "http://e/r",
        "$dynamicAnchor": "n",
        "properties": {"a": True},
        "$defs": {"i": inner},
        "allOf": [{"$ref": "http://e/i#n", "unevaluatedProperties": False}],
    }
    assert compile_schema(root).is_valid({"b": 1})


@pytest.mark.parametrize(
    "schema",
    [
        {
            "$defs": {
                "t": {"$id": "http://e/t", "$defs": {"p": _EVALUATES_A}, "$ref": "#/$defs/p"}
            },
            "$ref": "http://e/t",
            "unevaluatedProperties": False,
        },
        {
            "$id": "http://e/r",
            "properties": {
                "x": {
                    "$id": "http://e/x",
                    "$defs": {"p": _EVALUATES_A},
                    "$ref": "#/$defs/p",
                    "unevaluatedProperties": False,
                }
            },
        },
    ],
    ids=["a reference's target", "a resource being compiled"],
)
def test_what_a_resource_evaluates_reads_its_references_under_its_own_base(schema):
    s = compile_schema(schema)
    inside = (lambda v: {"x": v}) if "properties" in schema else (lambda v: v)
    assert s.is_valid(inside({"a": 1}))
    assert not s.is_valid(inside({"b": 1}))


def test_a_reference_read_by_predicate_reads_its_target_under_its_base_inside_json():
    schema = {"$defs": {"t": {"$ref": "#/$defs/u"}, "u": _STR}, "$ref": "#/$defs/t"}
    compiler = Compiler(schema, by_predicate=True)
    s = compiler.compile(schema)
    assert compiler.opaque == {"$ref"}
    assert s.is_valid("s")
    assert not s.is_valid(1)
    assert s.relation_to(JSON) == "subset"


def test_a_reference_back_through_a_relative_id_is_a_fixpoint():
    # `t`'s `$id` resolves against the root's to `http://e/t`, which its `$ref` names: the
    # definition reaches itself, and is a fixpoint rather than compiled in place forever.
    t = {"$id": "t", "type": "object", "properties": {"n": {"$ref": "t"}}}
    s = compile_schema({"$id": "http://e/root", "$defs": {"t": t}, "$ref": "t"})
    assert s.is_valid({"n": {"n": {}}})
    assert not s.is_valid({"n": 1})


#: What a reference under an ``unevaluated*`` leads back through, and values either side of each.
_LEADING_BACK: list[dict[str, Any]] = [
    {"if": {"prefixItems": [{"$ref": "#", "unevaluatedItems": False}]}, "else": {"maxItems": 0}},
    {"anyOf": [{"items": {"$ref": "#", "unevaluatedItems": {}}}, _INT], "type": "array"},
    {"oneOf": [_INT, {"prefixItems": [{"$ref": "#", "unevaluatedItems": {}}]}]},
    {"contains": {"$ref": "#", "unevaluatedItems": False}, "prefixItems": [_INT]},
    {"contains": {"unevaluatedItems": False, "$ref": "#"}, "prefixItems": [_INT]},
    {
        "if": {"properties": {"a": {"$ref": "#", "unevaluatedProperties": False}}},
        "then": {"properties": {"b": _INT}},
        "else": {"required": ["b"]},
    },
    {
        "anyOf": [
            {"properties": {"a": {"$ref": "#", "unevaluatedProperties": _INT}}, "required": ["a"]},
            {
                "properties": {"b": {"$ref": "#", "unevaluatedProperties": False}},
                "maxProperties": 1,
            },
        ]
    },
    {
        "$ref": "#/$defs/x",
        "$defs": {
            "x": {"if": {"items": {"$ref": "#/$defs/y", "unevaluatedItems": False}}, "else": _INT},
            "y": {"prefixItems": [_INT], "contains": {"$ref": "#/$defs/x", "unevaluatedItems": {}}},
        },
    },
    # Read again inside the fixpoint of the other, what the first left open is still open.
    {
        "anyOf": [{"unevaluatedProperties": {"$ref": "#", "unevaluatedItems": False}}],
        "if": {"contains": {"$ref": "#", "unevaluatedItems": False}},
        "maxItems": 1,
    },
]


@pytest.mark.parametrize("schema", _LEADING_BACK)
def test_unevaluated_a_reference_leads_back_to_is_a_fixpoint(schema):
    """Its case compiles the schema object it is read of, whose set is then the one being built."""
    package = jsonschema.Draft202012Validator(schema)
    compiler = Compiler(schema)
    within = [1, "s", [], {}, *_nested([1, "s", [], {}])]
    values = [*within, *_nested(within)]
    answers = [package.is_valid(value) for value in values]
    assert set(answers) == {True, False}
    for admits in (compile_schema(schema), compiler.compile(schema), compiler.compile(schema)):
        assert [admits.is_valid(value) for value in values] == answers
    assert compiler._used == []
    assert compiler.compile(_INT) == compile_schema(_INT)


#: A schema object two resources hold, which its own `$id` names in both.
_ITS_OWN = {"$id": "http://e/u", "$ref": "http://e/b", "unevaluatedItems": False}


@pytest.mark.parametrize(
    ("schema", "built", "compiled"),
    [
        ({"contains": {"$ref": "#", "unevaluatedItems": False}}, 3, 9),
        (
            {
                "contains": {"$ref": "#/$defs/x", "unevaluatedItems": False},
                "$defs": {"x": {"$ref": "#", "unevaluatedProperties": {}}},
            },
            4,
            15,
        ),
        (
            {
                "items": _INT,
                "contains": {
                    "unevaluatedItems": {"$ref": "#/$defs/x", "unevaluatedProperties": {}}
                },
                "$defs": {"x": {"$ref": "#", "unevaluatedProperties": False}},
            },
            2,
            10,
        ),
        # What a reading given up had open is not open after it.
        (
            {
                "contains": {"$ref": "#/$defs/x", "unevaluatedItems": False},
                "dependentSchemas": {
                    "a": {"contains": {"$ref": "#/$defs/y", "unevaluatedProperties": False}}
                },
                "$defs": {"x": {"$ref": "#/$defs/y"}, "y": {"allOf": [{"$ref": "#"}]}},
            },
            9,
            98,
        ),
        # One object under its own `$id` is one, whichever resource holds it.
        (
            {
                "$ref": "http://e/a",
                "$defs": {
                    name: {"$id": f"http://e/{name}", "contains": _ITS_OWN} for name in ("a", "b")
                },
            },
            3,
            10,
        ),
        # The reference's fixpoint ends the reading, which has none of its own.
        ({"contains": {"$ref": "#"}, "unevaluatedItems": _STR, "type": "array"}, 1, 12),
    ],
)
def test_unevaluated_a_reference_leads_back_to_is_built_once_where_it_can_be(
    schema, built, compiled, monkeypatch
):
    """Read again under the fixpoints it needs, a set is the one built, and counts as many."""
    fixpoints: list[object] = []
    build = Compiler._fixpoint

    def counted(self: Compiler, key: Any, *read: Any) -> Validator[Any]:
        fixpoints.append(key)
        return build(self, key, *read)

    monkeypatch.setattr(Compiler, "_fixpoint", counted)
    compiler = Compiler(schema)
    compiler.compile(schema)
    assert compiler._used == []
    assert (len(fixpoints), compiler.compiled) == (built, compiled)


def test_unevaluated_read_round_a_ring_of_definitions_is_read():
    """Cut where each reading begins again, the ring is no larger than its fixpoints' ways."""
    ring = {
        f"d{i}": {
            "if": {"items": {"$ref": f"#/$defs/d{(i + 1) % 6}", "unevaluatedItems": False}},
            "then": {"maxItems": 2},
        }
        for i in range(6)
    }
    schema = {"$ref": "#/$defs/d0", "$defs": ring}
    package = jsonschema.Draft202012Validator(schema)
    s = compile_schema(schema)
    for value in _nested([1, *_nested([1, [1, 1, 1], [[1, 1, 1]]])]):
        assert s.is_valid(value) == package.is_valid(value), value


def test_unevaluated_of_one_object_in_two_resources_is_read_in_each():
    """A document built in Python may hold one object twice: its `$ref` names two schemas."""
    held = {"$ref": "#/$defs/l", "unevaluatedItems": False}
    defs = {
        "a": {
            "$id": "http://e/a",
            "$defs": {"l": {"prefixItems": [{"$ref": "http://e/b"}]}},
            "items": held,
        },
        "b": {"$id": "http://e/b", "$defs": {"l": {"contains": held}}, "items": held},
    }
    s = compile_schema({"$defs": defs, "$ref": "http://e/a"})
    apart = compile_schema(json.loads(json.dumps({"$defs": defs, "$ref": "http://e/a"})))
    for value, holds in (([[1]], True), ([[1, 1]], False), ([[1, "s"]], False)):
        assert s.is_valid(value) == apart.is_valid(value) == holds


def test_a_set_read_after_a_refused_compile_is_closed_as_any_is():
    """What the refused one left open is not counted as what a later one leaves open."""
    deep: dict[str, Any] = _INT
    for _ in range(20):
        deep = {"items": deep}
    fields = {"a": {"$ref": "#/$defs/k"}, "o": {"$ref": "#/$defs/o"}, "b": deep}
    holder = {"type": "object", "properties": {"k": {"$ref": "#/$defs/k"}}}
    compiler = Compiler({"$defs": {"k": {"properties": fields}, "o": holder}})
    nested: dict[str, Any] = {"$ref": "#/$defs/k"}
    for _ in range(115):
        nested = {"items": nested}
    with pytest.raises(Unsupported, match=r"^the schema nests past 128 levels"):
        compiler.compile(nested)
    compiler.compile({"$ref": "#/$defs/o"})
    s = compiler.compile({"$ref": "#/$defs/k"})
    assert s.is_valid({"o": {"k": {"o": {}}}})
    assert not s.is_valid({"o": {"k": {"o": 1}}})


def _nested(values: list[Any]) -> list[Any]:
    """Return a list and an object around each value, alone and beside another."""
    lists = [[value] for value in values] + [[1, value] for value in values]
    keyed = [{key: value} for key in "abc" for value in values]
    return [*lists, *keyed, *({"a": value, "b": 1} for value in values)]


@pytest.mark.parametrize("keyword", ["unevaluatedItems", "unevaluatedProperties"])
def test_unevaluated_a_reference_leads_back_to_at_one_instance_is_refused(keyword):
    held = {"$ref": "#", keyword: {}}
    for schema in ({"if": held}, {"anyOf": [held]}):
        with pytest.raises(Unsupported, match=r"^\$ref '#' reaches itself at one instance"):
            compile_schema(schema)
    # A `not` evaluates nothing, so the reading ends, at a set that holds itself in place.
    refused = "$ref '#' reaches itself at one instance, with no property or item between"
    with pytest.raises(Unsupported, match=f"^{re.escape(refused)}"):
        compile_schema({"oneOf": [{"not": held}, _INT]})
    # Beside a keyword of its own the `not` is read first in that keyword, which is then named.
    refused = f"{keyword} reaches itself at one instance, with no property or item between"
    with pytest.raises(Unsupported, match=f"^{re.escape(refused)}"):
        compile_schema({"anyOf": [{}, {"not": held, keyword: {}}]})


@pytest.mark.parametrize("ahead", [{}, {"properties": {"z": {"$ref": "#"}}}])
def test_unevaluated_read_inside_each_other_are_bounded(ahead):
    """Each is built again inside every other, so the set doubles with every one."""
    left = [False, {}, _INT, _STR, {"type": "object"}]
    for count in (4, 5):
        fields = {
            f"k{i}": {"$ref": "#", "unevaluatedProperties": rest}
            for i, rest in enumerate(left[:count])
        }
        schema = {**ahead, "anyOf": [{"properties": fields}, _INT], "type": "object"}
        compiler = Compiler(schema)
        for _ in range(2):
            if count == 4:
                s = compiler.compile(schema)
                assert s.is_valid({"k0": {"k1": {}}})
                assert not s.is_valid({"k0": {"a": 1}})
                assert s.is_valid({"k1": {"a": 1}})
                assert not s.is_valid({"k2": {"a": "s"}})
            else:
                words = "unevaluated* holds itself through more than 4 schema objects"
                with pytest.raises(Unsupported, match=f"^{re.escape(words)}$"):
                    compiler.compile(schema)
        assert compiler.compile(_INT) == compile_schema(_INT)


def test_unevaluated_met_again_inside_a_fixpoint_is_read():
    """In either order, the reference is a fixpoint where a case compiles it, which ends there."""
    asked = ((1, [1], [1, "a"], ["a", [1]]), ("a", [], ["a"], [1, None], [[["a"]]]))
    held = {"contains": {"$ref": "#"}, "unevaluatedItems": {"type": "string"}}
    for names in (("contains", "unevaluatedItems"), ("unevaluatedItems", "contains")):
        schema = {**{name: held[name] for name in names}, "type": ["array", "integer"]}
        package = jsonschema.Draft202012Validator(schema)
        compiler = Compiler(schema)
        for admits in (compile_schema(schema), compiler.compile(schema), compiler.compile(schema)):
            for holds, values in zip((True, False), asked, strict=True):
                for value in values:
                    assert admits.is_valid(value) == package.is_valid(value) == holds, value


def test_unevaluated_inside_a_case_of_another_is_read():
    inner = {"prefixItems": [_INT], "unevaluatedItems": False}
    s = compile_schema({"unevaluatedItems": _STR, "contains": inner})
    assert s.is_valid([[1], "a"])
    assert not s.is_valid([[1], [1, 1]])
    assert not s.is_valid([[1, 1], "a"])


@pytest.mark.parametrize(
    ("branches", "cases"),
    [
        # Each requires a key and evaluates none, so what holds changes nothing evaluated.
        ([{"required": [f"k{i}"]} for i in range(40)], 1),
        ([_keyed("a", 1), *[{}] * 9], 2),
        # Two that evaluate the same are two sets and one reading.
        ([_keyed("a", 1), {"properties": {"a": _INT}}, {}], 3),
        # Each evaluates what the ones before it do, so no two are met.
        ([{"properties": {f"k{j}": {} for j in range(i)}} for i in range(1, 30)], 29),
        # None evaluates what another does: every nonempty set of them is a case.
        ([{"properties": {f"k{i}": {}}} for i in range(6)], 63),
    ],
)
def test_branches_that_evaluate_no_more_than_every_other_are_one_case(branches, cases):
    """An `anyOf` is read by what its branches evaluate, not by how many it holds."""
    schema = {"anyOf": branches, "unevaluatedProperties": False}
    compiler = Compiler(schema)
    compiler.compile(schema)
    assert len(compiler.evaluations(schema, "unevaluatedProperties")) == cases
    package = jsonschema.Draft202012Validator(schema)
    s = compile_schema(schema)
    for value in ({}, {"a": 1}, {"a": 2}, {"k0": 1}, {"k0": 1, "k1": 1}, {"k3": 1}, {"z": 1}, 3):
        assert s.is_valid(value) == package.is_valid(value), value


def test_unevaluated_beside_definitions_that_share_a_base_reads_each_once(monkeypatch):
    """Thirty definitions, each naming the next one twice, have 2^30 ways and thirty readings."""
    depth = 30
    defs: dict[str, Any] = {
        f"d{i}": {
            "allOf": [{"$ref": f"#/$defs/d{i + 1}"}],
            "$ref": f"#/$defs/d{i + 1}",
            "properties": {f"k{i}": _INT},
        }
        for i in range(depth)
    }
    defs[f"d{depth}"] = {"anyOf": [_keyed("a", 1), _keyed("b", 1)]}
    schema = {"$ref": "#/$defs/d0", "$defs": defs, "unevaluatedProperties": False}
    read: list[object] = []
    always = Compiler._always

    def counted(self: Compiler, inner: object, here: str, reading: Any) -> Any:
        read.append(inner)
        return always(self, inner, here, reading)

    monkeypatch.setattr(Compiler, "_always", counted)
    s = Compiler(schema).compile(schema)
    # The root, two branches, and each definition with the member of its `allOf`.
    assert len(read) == 1 + 2 + depth + (depth + 1)
    assert s.is_valid({"a": 1, **{f"k{i}": i for i in range(depth)}})
    assert s.is_valid({"a": 1, "b": 1})
    assert not s.is_valid({"a": 1, "z": 1})
    assert not s.is_valid({"k0": 1})


def test_an_integer_a_float_rounds_has_no_float_spelling():
    assert spellings(2**53 + 1) == [2**53 + 1]


def test_a_type_list_naming_no_kind_lists_no_constants():
    assert constants({"enum": [1], "type": ["foo"]}) is None


def test_upgrade_reads_draft_07_by_default():
    assert upgrade({"items": [_STR]}) == {"prefixItems": [_STR]}


def test_an_embedded_resource_declaring_another_dialect_is_refused_in_its_words():
    dialect = "http://example.com/dialect"
    schema = {"$defs": {"e": {"$id": "http://e/e", "$schema": dialect}}, "$ref": "#/$defs/e"}
    words = "keyword '$id' starts a resource that declares another dialect"
    with pytest.raises(Unsupported, match=f"^{re.escape(words)}$"):
        compile_schema(schema)


def test_a_pattern_opening_on_a_quantifier_is_refused():
    with pytest.raises(Unsupported, match="quantifier with nothing to repeat"):
        compile_schema({"pattern": "*a"})


#: A dotted name, the `pattern` of `o90939.json`: a name repeated inside a repeat, so a run of
#: letters splits into names in exponentially many ways, and `re` tries each before it refuses
#: a `!`.
_DOTTED_NAMES = r"^([A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*)*)*$"


def test_a_pattern_re_backtracks_on_is_matched_in_time_linear_in_the_text():
    """A text refused at its last character costs what one admitted costs.

    The `jsonschema` package searches with `re`, which takes four times as long for each two
    letters more on this pattern: 3 s for 26 letters and a `!`. Translated, the pattern is
    valgebra's, whose engine reads a text in time linear in its length, so a refused text and
    an admitted one of a length take alike. The short pair comes first: a search that
    backtracked would fail on it in seconds, where the long one would never return.
    """
    s = compile_schema({"type": "string", "pattern": _DOTTED_NAMES})
    assert s.is_valid("a.b_c.d9")
    assert not s.is_valid("a..b")

    def took(text: str) -> float:
        def once() -> float:
            started = time.perf_counter()
            s.is_valid(text)
            return time.perf_counter() - started

        return min(once() for _ in range(3))

    for letters in (26, 100_000):
        refused, admitted = "a" * letters + "!", "a" * (letters + 1)
        assert not s.is_valid(refused)
        assert s.is_valid(admitted)
        slow, fast = took(refused), took(admitted)
        # Generous, since a loaded machine moves a millisecond around: the two read alike.
        assert slow < fast * 5 + 0.05, (letters, slow, fast)


def test_a_bound_of_2_53_is_written_in_full_and_a_fractional_step_in_no_words():
    assert admitted({"type": "integer", "maximum": 2**53}) == [
        "an integer of at most 9007199254740992"
    ]
    assert admitted({"type": "integer", "multipleOf": 0.5}) is None


def test_an_id_with_an_empty_fragment_is_its_base():
    inner = {"$id": "http://e/e#", "$defs": {"a": _STR}, "$ref": "#/$defs/a"}
    s = compile_schema({"$defs": {"e": inner}, "$ref": "#/$defs/e"})
    assert s.is_valid("s")
    assert not s.is_valid(1)


def test_what_an_all_of_member_evaluates_reads_its_references_under_its_own_base():
    member = {"$id": "http://e/m", "$defs": {"p": _EVALUATES_A}, "$ref": "#/$defs/p"}
    s = compile_schema({"allOf": [member], "unevaluatedProperties": False})
    assert s.is_valid({"a": 1})
    assert not s.is_valid({"b": 1})


def test_whether_a_definition_reaches_itself_is_asked_of_each():
    # `a` reaches nothing; `t`, at the same base, reaches itself and is a fixpoint.
    defs = {
        "a": {"type": "string", "maxLength": 2},
        "t": {"type": "object", "properties": {"n": {"$ref": "#/$defs/t"}}},
    }
    refs = {"x": {"$ref": "#/$defs/a"}, "y": {"$ref": "#/$defs/t"}}
    s = compile_schema({"$defs": defs, "properties": refs})
    assert s.is_valid({"y": {"n": {}}})
    assert not s.is_valid({"y": {"n": 1}})


def test_a_reference_naming_nothing_leaves_the_others_read_for_a_cycle():
    # The string under `default` looks like a reference and names nothing; the one under
    # `properties` reaches `t` again.
    t = {
        "default": {"$ref": "#/nowhere"},
        "type": "object",
        "properties": {"n": {"$ref": "#/$defs/t"}},
    }
    s = compile_schema({"$defs": {"t": t}, "$ref": "#/$defs/t"})
    assert s.is_valid({"n": {"n": {}}})
    assert not s.is_valid({"n": 1})


def test_a_reference_naming_nothing_leaves_a_hidden_part_its_source():
    # The `oneOf` counted at membership reaches the root, so its test is found by what its
    # branches are read from; the string under `default` looks like a reference and names
    # nothing, and is no part of that.
    one_of = {
        "oneOf": [
            {"$ref": "#"},
            {"type": "integer", "default": {"$ref": "#/nowhere"}},
            {"minimum": 2},
        ]
    }
    schema = {"type": "object", "properties": {"k": one_of}}
    s = Compiler(schema, by_predicate=True).compile(schema)
    assert [s.is_valid(v) for v in ({"k": 1}, {"k": 3}, {"k": {"k": 3}})] == [True, False, True]


def test_a_format_read_by_predicate_is_named_as_the_opaque_keyword():
    compiler = Compiler({"format": "email"}, assert_format=True)
    compiler.compile(compiler.root)
    assert compiler.opaque == {"format email"}


def test_the_dynamic_scope_kept_counts_each_dynamic_anchor_once():
    tree = {
        "$id": "http://example.com/tree",
        "$dynamicAnchor": "node",
        "type": "object",
        "properties": {"children": {"items": {"$dynamicRef": "#node"}}},
    }
    strict = {"$id": "http://example.com/strict", "$dynamicAnchor": "node", "$ref": "tree"}
    compiler = Compiler(strict, documents={"http://example.com/tree": tree})
    compiler.compile(strict)
    assert compiler.dynamic_anchors("node") == 2


def test_a_compiler_that_compiled_nothing_names_a_keyword_the_dynamic_scope_resolves():
    # Each keyword is compiled alone, so the first one asked meets the `$dynamicRef` before any
    # compile of the root keeps the dynamic scope.
    tree = {
        "$id": "http://example.com/tree",
        "$dynamicAnchor": "node",
        "type": "object",
        "properties": {"children": {"items": {"$dynamicRef": "#node"}}},
    }
    strict = {"$id": "http://example.com/strict", "$dynamicAnchor": "node", "$ref": "tree"}
    documents = {"http://example.com/tree": tree}
    refused = [("$dynamicRef", "/$ref/properties/children/items/$dynamicRef")]
    for child, named in ((1, refused), ({}, [])):
        compiler = Compiler(strict, documents=documents)
        assert compiler.keywords_failed({"children": [child]}, ("children", 0)) == named


def test_an_applicator_inside_an_embedded_resource_is_asked_under_its_base():
    # The `anyOf` is asked whether it holds as a set of its own, under x's base.
    x = {"$id": "http://e/x", "$defs": {"s": _STR}, "anyOf": [False, {"$ref": "#/$defs/s"}]}
    compiler = Compiler({"$id": "http://e/r", "properties": {"x": x}})
    assert compiler.keywords_failed({"x": 1}, ("x",)) == [
        ("anyOf", "/properties/x/anyOf"),
        ("anyOf", "/properties/x/anyOf/0"),
        ("type", "/properties/x/anyOf/1/$ref/type"),
    ]


def test_a_dependency_written_either_way_is_decided_one_set():
    required = compile_schema({"dependentRequired": {"a": ["b"]}})
    schemas = compile_schema({"dependentSchemas": {"a": {"required": ["b"]}}})
    assert required.relation_to(schemas) == "subset"
    assert schemas.relation_to(required) == "subset"


@pytest.mark.parametrize(
    ("dependency", "keys"),
    [
        ({"dependentRequired": {"b": ["d"]}}, 2),
        ({"dependencies": {"b": ["d"]}}, 2),
        ({"dependentSchemas": {"b": {}}}, 1),
        ({"type": "object", "properties": {"a": _INT}, "required": ["a"]}, 2),
        (
            {
                "type": "object",
                "properties": {"a": _INT},
                "required": ["a"],
                "dependentRequired": {"b": ["d"]},
            },
            3,
        ),
    ],
)
def test_the_keys_a_dependency_asks_for_are_counted(dependency, keys):
    """A relation counts them in the record of JSON values each reading meets its rules with."""
    s = compile_schema(dependency)
    for keyword in ("dependentSchemas", "dependencies"):
        for least in range(1, keys + 1):
            fewer = compile_schema({keyword: {"b": {"minProperties": least}}})
            assert s.relation_to(fewer) == "subset"
        more = compile_schema({keyword: {"b": {"minProperties": keys + 1}}})
        assert s.relation_to(more) == "not_subset"


def test_a_dependency_is_refuted_below_a_bound_on_the_count_of_keys():
    """An object of three keys, none of them the dependency's, is in the first set alone."""
    three = {"a": 1, "c": 1, "d": 1}
    for keyword in ("dependentSchemas", "dependencies"):
        s = compile_schema({keyword: {"b": {"minProperties": 2}}})
        fewer = compile_schema({"minProperties": 0, "maxProperties": 2})
        assert s.is_valid(three)
        assert not fewer.is_valid(three)
        assert s.relation_to(fewer) == "not_subset"


def test_two_hundred_definitions_compile_in_place():
    # Each fixpoint is a valgebra definition, and a set admits 128.
    schema = {
        "type": "object",
        "$defs": {f"d{i}": {"type": "string", "pattern": f"^d{i}_$"} for i in range(200)},
        "properties": {f"p{i}": {"$ref": f"#/$defs/d{i}"} for i in range(200)},
    }
    s = compile_schema(schema)
    assert s.is_valid({"p7": "d7_"})
    assert not s.is_valid({"p7": "d8_"})


def test_property_names_true_names_every_key_and_false_none():
    assert compile_schema({"propertyNames": True}) == compile_schema({})
    keyless = compile_schema({"propertyNames": False})
    assert [keyless.is_valid(v) for v in ({}, {"a": 1}, 1)] == [True, False, True]
    assert keyless.is_equivalent(compile_schema({"maxProperties": 0}))


def test_property_names_spelled_out_are_the_keys_of_a_closed_record():
    # Names spelled out are a key set, related to `properties` key by key; a non-string names
    # no key, and a name ending in `?` is that key whole.
    both = {"type": "object", "properties": {"k": {}, "j": {}}, "additionalProperties": False}
    closed = compile_schema(both)
    named = {"type": "object", "propertyNames": {"enum": ["k", "j", 1]}}
    assert compile_schema(named).relation_to(closed) == "subset"
    assert closed.relation_to(compile_schema(named)) == "subset"
    one = compile_schema({"type": "object", "propertyNames": {"const": "k"}})
    assert (one.relation_to(closed), closed.relation_to(one)) == ("subset", "not_subset")
    assert compile_schema({"propertyNames": {"enum": [1]}}) == compile_schema(
        {"propertyNames": False}
    )
    asked = compile_schema({"propertyNames": {"enum": ["a?"]}})
    assert [asked.is_valid(v) for v in ({"a?": 1}, {"a": 1}, {}, 1)] == [True, False, True, True]
    compiler = Compiler(named)
    compiler.compile(named)
    assert not compiler.opaque


def test_property_names_beside_every_annotation_are_a_clause():
    # A schema of words, and a reference to one, holding each keyword it may hold.
    words = {"pattern": "^a", "minLength": 1, "maxLength": 3, "type": "string"}
    written = {**dict.fromkeys(ANNOTATIONS, "x"), **words}
    named = {**dict.fromkeys(ANNOTATIONS - {"format"}, "x"), "$ref": "#/$defs/t"}
    for names in (written, named):
        schema = {"propertyNames": names, "$defs": {"t": words}}
        compiler = Compiler(schema)
        compiled = compiler.compile(schema)
        assert compiler.opaque == set()
        assert [compiled.is_valid({key: 1}) for key in ("a", "b", "abcd")] == [True, False, False]


def test_property_names_naming_a_definition_that_reaches_itself_are_left_as_the_reference():
    # A name listed beside what reads as the reference back makes the definition a fixpoint.
    back = {"$ref": "#/$defs/t"}
    schema = {"propertyNames": back, "$defs": {"t": {"enum": ["a", back]}}}
    compiler = Compiler(schema)
    compiled = compiler.compile(schema)
    assert compiler.opaque == {"propertyNames"}
    assert compiled.is_valid({"a": 1})
    assert not compiled.is_valid({"b": 1})
    with pytest.raises(Unsupported, match="reaches itself at one instance"):
        compile_schema({"propertyNames": back, "$defs": {"t": back}})


def test_property_names_bounded_in_length_are_a_clause_over_the_keys():
    schema = {"propertyNames": {"minLength": 2, "maxLength": 3}}
    compiler = Compiler(schema)
    s = compiler.compile(schema)
    values = ({"ab": 1}, {"abc": 1}, {"a": 1}, {"abcd": 1}, 1)
    assert [s.is_valid(v) for v in values] == [True, True, False, False, True]
    assert not compiler.opaque


@pytest.mark.parametrize(
    ("names", "defs", "opaque"),
    [
        ({"$ref": "#/$defs/k"}, {"k": {"type": "string", "pattern": "^a"}}, False),
        ({"$ref": "#/$defs/k", "description": "d"}, {"k": {"pattern": "^a"}}, False),
        ({"$ref": "#/$defs/j"}, {"j": {"$ref": "#/$defs/k"}, "k": {"enum": ["a", "ab"]}}, False),
        ({"pattern": "^a", "examples": ["a"], "default": "a", "$comment": "c"}, {}, False),
        ({"pattern": "^a", "format": "email"}, {}, False),
        # Read as it stands: a keyword beside the reference, a resource of its own, whose
        # references resolve inside it, and a definition reaching itself.
        ({"$ref": "#/$defs/k", "maxLength": 9}, {"k": {"pattern": "^a"}}, True),
        (
            {"$ref": "#/$defs/k"},
            {
                "k": {
                    "$id": "https://example.com/k",
                    "$ref": "#/$defs/z",
                    "$defs": {"z": {"pattern": "^a"}},
                },
                "z": {"pattern": "^b"},
            },
            True,
        ),
        (
            {"$ref": "#/$defs/k"},
            {"k": {"pattern": "^a", "items": {"$ref": "#/$defs/k"}}},
            True,
        ),
    ],
)
def test_a_name_is_read_through_a_reference_and_past_annotations(names, defs, opaque):
    compiler = Compiler({"type": "object", "propertyNames": names, "$defs": defs})
    s = compiler.compile(compiler.root)
    assert compiler.opaque == ({"propertyNames"} if opaque else set())
    assert s.is_valid({"a": 1, "ab": 2})
    assert s.is_valid({})
    assert not s.is_valid({"a": 1, "b": 2})


def test_a_name_resolves_its_reference_in_the_resource_around_it():
    inner = {
        "$id": "https://example.com/in",
        "propertyNames": {"$ref": "#/$defs/j"},
        "$defs": {"j": {"$ref": "#/$defs/k"}, "k": {"pattern": "^a"}},
    }
    outer = {"j": {"pattern": "^b"}, "k": {"pattern": "^b"}}
    for schema in (
        {"allOf": [inner], "$defs": outer},
        {
            "propertyNames": {"$ref": "https://example.com/in#/$defs/j"},
            "$defs": {**outer, "in": inner},
        },
    ):
        compiler = Compiler(schema)
        s = compiler.compile(schema)
        assert compiler.opaque == set()
        assert s.is_valid({"a": 1})
        assert not s.is_valid({"b": 1})


@pytest.mark.parametrize(
    "names",
    [{"maxLength": 9, "format": "email"}, {"$ref": "#/$defs/k", "format": "email"}],
)
def test_words_beside_a_format_that_asserts_are_a_predicate(names):
    schema = {"propertyNames": names, "$defs": {"k": {"maxLength": 9}}}
    compiler = Compiler(schema, assert_format=True)
    s = compiler.compile(schema)
    assert compiler.opaque == {"propertyNames", "format email"}
    assert s.is_valid({"a@b.c": 1})
    assert not s.is_valid({"a": 1})
    assert not s.is_valid({"longer@b.c": 1})


def test_a_format_asserted_beside_the_names_listed_refuses_a_key():
    # `constants` reads a `format` as the annotation it is by default, so a list of names is
    # the names only where no `format` inside it asserts.
    listed = {"enum": ["a@b.c", "x"], "format": "email"}
    other = {"enum": ["x", "y"], "format": "other"}
    for names, held, refused in (
        (listed, ["a@b.c"], ["x"]),
        ({"anyOf": [False, listed, {"const": "z"}]}, ["a@b.c", "z"], ["x"]),
        # `x` is listed twice and admitted by one branch alone.
        ({"oneOf": [other, listed]}, ["a@b.c", "x", "y"], ["z"]),
    ):
        asserted = compile_schema({"propertyNames": names}, assert_format=["email"])
        assert all(asserted.is_valid({name: 1}) for name in held)
        assert not any(asserted.is_valid({name: 1}) for name in refused)
    # A branch that is no object asserts none.
    plain = {"propertyNames": {"anyOf": [{"enum": ["a"]}, False]}}
    compiler = Compiler(plain, assert_format=True)
    compiler.compile(plain)
    assert compiler.opaque == set()
    for asserting in (False, ["date"]):
        read = compile_schema({"propertyNames": listed}, assert_format=asserting)
        assert read.is_valid({"x": 1})
        assert read == compile_schema({"propertyNames": {"enum": ["a@b.c", "x"]}})


def test_property_names_of_any_other_schema_are_checked_key_by_key():
    schema = {"propertyNames": {"not": {"const": "a"}}}
    compiler = Compiler(schema)
    s = compiler.compile(schema)
    values = ({"b": 1}, {"b": 1, "a": 2}, {}, 1)
    assert [s.is_valid(v) for v in values] == [True, False, True, True]
    assert compiler.opaque == {"propertyNames"}


def test_a_count_of_properties_decides_the_keys_of_the_record_it_counts():
    # A `minProperties` counting every key a record can hold requires each, and a
    # `maxProperties` counting the required ones admits no other. A count of fewer keys than
    # the record holds proves no one of them: `{"j": 1}` refutes the fourth.
    def relation(subject, supertype):
        subject, supertype = {"type": "object", **subject}, {"type": "object", **supertype}
        return compile_schema(subject).relation_to(compile_schema(supertype))

    names = {"propertyNames": {"enum": ["k", "j"]}}
    only_k = {"properties": {"k": {}}, "additionalProperties": False}
    closed = {"properties": {"k": {}, "j": {}}, "additionalProperties": False}
    assert relation({**names, "minProperties": 2}, {"required": ["k", "j"]}) == "subset"
    assert relation({**closed, "minProperties": 2}, {"required": ["k", "j"]}) == "subset"
    one = {"propertyNames": {"const": "k"}, "minProperties": 1}
    assert relation(one, {"required": ["k"]}) == "subset"
    assert relation({**names, "minProperties": 1}, {"required": ["k"]}) != "subset"
    assert relation({"required": ["k"], "maxProperties": 1}, only_k) == "subset"
    absent_j = {"not": {"required": ["j"]}}
    assert relation({"required": ["k"], "maxProperties": 1}, absent_j) == "subset"
    assert relation({"required": ["k"], "maxProperties": 2}, only_k) == "not_subset"


_TAG = {"enum": ["a", "b"]}


@pytest.mark.parametrize(
    ("schema", "path", "read"),
    [
        (
            {"type": "object", "allOf": [{"properties": {"f": {"enum": ["a", "zz"]}}}]},
            ("f",),
            {"enum": ["a", "zz"]},
        ),
        (
            {
                "properties": {"rs": {"type": "array"}},
                "allOf": [{"properties": {"rs": {"items": _TAG}}}],
            },
            ("rs", ITEM),
            _TAG,
        ),
        (
            {
                "$defs": {"L": {"type": "array", "items": _TAG}},
                "properties": {"rs": {"$ref": "#/$defs/L", "minItems": 1}},
            },
            ("rs", ITEM),
            _TAG,
        ),
        (
            {
                "$id": "https://example.com/root",
                "$defs": {"T": {"properties": {"k": {"type": "string"}}}},
                "properties": {
                    "a": {
                        "$id": "https://example.com/inner",
                        "$defs": {"T": {"properties": {"k": {"type": "integer"}}}},
                        "$ref": "#/$defs/T",
                    }
                },
            },
            ("a", "k"),
            {"type": "integer"},
        ),
        (
            {"anyOf": [{"properties": {"f": {"const": 1}}}, {"properties": {"f": {"const": 2}}}]},
            ("f",),
            {"enum": [1, 2]},
        ),
        ({"type": "string"}, ("f",), False),
        ({"propertyNames": {"enum": ["g"]}}, ("f",), False),
        ({"enum": [{"f": 1}, {"f": "x"}, {"g": 2}, 3]}, ("f",), {"enum": [1, "x"]}),
        (
            {"patternProperties": {"^x-": {"type": "string"}}, "additionalProperties": False},
            ("x-a",),
            {"type": "string"},
        ),
        (
            {"properties": {"a": {}}, "additionalProperties": {"type": "integer"}},
            ("b",),
            {"type": "integer"},
        ),
        (
            {"prefixItems": [{"const": 0}], "items": {"type": "string"}},
            (ITEM,),
            {"anyOf": [{"const": 0}, {"type": "string"}]},
        ),
        (
            {
                "if": {"properties": {"k": {"const": 1}}},
                "then": {"properties": {"f": {"type": "string"}}},
                "else": {"properties": {"f": {"type": "integer"}}},
            },
            ("f",),
            {"type": ["string", "integer"]},
        ),
        (
            {
                "$defs": {
                    "t": {
                        "type": "object",
                        "properties": {
                            "kids": {"type": "array", "items": {"$ref": "#/$defs/t"}},
                            "v": {"type": "integer"},
                        },
                    }
                },
                "$ref": "#/$defs/t",
            },
            ("kids", ITEM, "v"),
            {"type": "integer"},
        ),
        (
            {"dependentSchemas": {"f": {"properties": {"f": {"type": "integer"}}}}},
            ("f",),
            {"type": "integer"},
        ),
        ({"enum": [[1, 2], [3], "x"]}, (ITEM,), {"enum": [1, 2, 3]}),
        ({"enum": [{"f": {"g": 1}}, {"f": 2}, 3]}, ("f", "g"), {"const": 1}),
        ({"$defs": {"s": _STR}, "properties": {"f": {"$ref": "#/$defs/s"}}}, ("f",), _STR),
        ({"const": {"f": [1]}}, ("f",), {"const": [1]}),
        (
            {"$defs": {"n": {"maxLength": 1}}, "propertyNames": {"$ref": "#/$defs/n"}},
            ("ab",),
            False,
        ),
        ({"properties": {"f": False}}, ("f", "g"), False),
        (
            {"oneOf": [{"properties": {"f": {"const": 1}}}, {"properties": {"f": {"const": 2}}}]},
            ("f",),
            {"enum": [1, 2]},
        ),
        (
            {
                "allOf": [
                    {"properties": {"f": {"type": "string"}}},
                    {"properties": {"f": {"maxLength": 1}}},
                ]
            },
            ("f",),
            {"type": "string", "maxLength": 1},
        ),
        (
            {
                "if": {"properties": {"f": {"type": "string"}}},
                "else": {"properties": {"f": {"type": "integer"}}},
            },
            ("f",),
            {"type": ["string", "integer"]},
        ),
        (
            {
                "if": {"properties": {"f": {"properties": {"g": {"type": "string"}}}}},
                "then": {},
                "else": {"properties": {"f": {"properties": {"g": {"type": "integer"}}}}},
            },
            ("f", "g"),
            {"type": ["string", "integer"]},
        ),
        ({"$defs": {"no": False}, "$ref": "#/$defs/no"}, ("f",), False),
        (
            {
                "$defs": {"s": {"properties": {"f": {"type": "string"}}}},
                "if": {"$ref": "#/$defs/s"},
                "else": {"properties": {"f": {"type": "integer"}}},
            },
            ("f",),
            {"type": ["string", "integer"]},
        ),
        (
            {
                "$defs": {"s": {"properties": {"f": {"type": "string"}}}},
                "dependentSchemas": {"f": {"$ref": "#/$defs/s"}},
            },
            ("f",),
            {"type": "string"},
        ),
    ],
    ids=[
        "a field an allOf declares",
        "items an allOf declares",
        "items a reference with a sibling declares",
        "a field inside a resource of its own",
        "a field each branch declares",
        "a kind holding no object",
        "a name propertyNames refuses",
        "a field listed objects hold",
        "a key a pattern matches",
        "a key no property names",
        "a prefix and the items after it",
        "a field each side of an if declares",
        "a field two levels down a recursive tree",
        "a field the schema its own presence applies declares",
        "items listed arrays hold",
        "a field of a field listed objects hold",
        "a field a reference declares",
        "a field a listed object holds",
        "a name a referenced propertyNames refuses",
        "a field below one no value holds",
        "a field each branch of a oneOf declares",
        "a field every member of an allOf narrows",
        "a field an if without then and its else declare",
        "a field of a field an if and its else declare",
        "a field below a reference to no value",
        "a field an if's reference and its else declare",
        "a field a dependent schema's reference declares",
    ],
)
def test_below_reads_what_each_keyword_says_of_a_field_or_an_item(schema, path, read):
    assert Compiler(schema).below(path).is_equivalent(compile_schema(read))


@pytest.mark.parametrize("applicator", ["allOf", "anyOf"])
def test_below_reads_each_schema_once_a_step_however_many_paths_reach_it(applicator, monkeypatch):
    """A chain of definitions each applying the next twice reaches its last by twice as many
    paths at each: each reference's target read once a step, a definition costs `below` the
    same calls wherever it stands, and the field it declares compiles once."""
    counts = dict.fromkeys(("_step", "_read", "_compiled_under"), 0)
    for name in counts:
        original = getattr(Compiler, name)

        def counted(self, *args, _original=original, _name=name):
            counts[_name] += 1
            return _original(self, *args)

        monkeypatch.setattr(Compiler, name, counted)

    def calls(n):
        defs: dict[str, Any] = {
            f"d{i}": {applicator: [{"$ref": f"#/$defs/d{i + 1}"}] * 2} for i in range(n)
        }
        field = {"type": "array", "items": {"type": "string"}}
        defs[f"d{n}"] = {"type": "object", "properties": {"a": field}}
        counts.update(dict.fromkeys(counts, 0))
        compiler = Compiler({"$ref": "#/$defs/d0", "$defs": defs})
        assert compiler.below(("a", ITEM)).is_equivalent(compile_schema({"type": "string"}))
        return tuple(counts.values())

    # Four definitions more cost as many calls more twice over; read by every path, they cost
    # sixteen times as many the second time.
    four, eight, twelve = calls(4), calls(8), calls(12)
    assert [b - a for a, b in zip(four, eight, strict=True)] == [
        c - b for b, c in zip(eight, twelve, strict=True)
    ]
    assert four[2] == twelve[2] == 1


def test_below_meets_no_reference_whose_target_says_nothing_at_the_step(monkeypatch):
    """A target saying nothing at a step reads every value, which a meet leaves out, as it
    leaves out a schema saying nothing there: the reference adds no set to the meet."""
    string = compile_schema({"type": "string"})
    met: list[int] = []

    def counted(*sets):
        met.append(len(sets))
        return intersection(*sets)

    monkeypatch.setattr(schema_module, "intersection", counted)
    field = {"properties": {"a": {"type": "string"}}}
    for schema in (field, {**field, "$ref": "#/$defs/x", "$defs": {"x": {"type": "object"}}}):
        met.clear()
        assert Compiler(schema).below(("a",)).is_equivalent(string)
        assert met == [2], schema


def test_below_reads_no_keyword_it_cannot_narrow_by_as_narrowing():
    # `not` and a lone `if` constrain the field, but no subschema holds what they leave.
    for schema in ({"not": {"properties": {"f": {"type": "string"}}}}, {"if": True, "then": {}}):
        assert Compiler(schema).below(("f",)).is_equivalent(compile_schema(True))
    with pytest.raises(
        Unsupported, match=r"^a draft-07 document is read through `upgrade\(document\)` first"
    ):
        Compiler({"$schema": "http://json-schema.org/draft-07/schema#"}).below(("f",))
    newer = {"$schema": "https://json-schema.org/draft/2019-09/schema"}
    with pytest.raises(Unsupported, match=r"^a draft-2019-09 document is read through"):
        Compiler(newer).below(("f",))
    with pytest.raises(UnsupportedDialect, match="this dialect is not supported"):
        Compiler({"$schema": "https://example.com/dialect"}).below(("f",))


def test_a_walk_meeting_no_dynamic_reference_leaves_its_compiler_compiling_one():
    # `a` reaches no `$dynamicRef`, so the walk keeps no scope; the compile after it meets
    # `next`'s and keeps one, as a compiler that walked nothing does.
    r = {
        "$id": "r",
        "$dynamicAnchor": "n",
        "type": "object",
        "properties": {"next": {"$dynamicRef": "#n"}},
    }
    q = {"$id": "q", "$dynamicAnchor": "n", "type": "string"}
    root = {"$id": "https://example.com/root", "$ref": "r", "$defs": {"r": r, "q": q}}
    compiler = Compiler(root)
    assert compiler.below(("a",)) == JSON
    compiled = compiler.compile(root)
    assert compiled.is_equivalent(compile_schema(root))
    assert compiled.is_valid({"next": {"next": {}}})
    assert not compiled.is_valid({"next": 1})


def test_a_walk_back_to_the_root_reads_it_under_the_scope_the_path_entered():
    # The holder's document holds the root itself, so a path through it ends on the root, and a
    # `$dynamicRef` there reads the holder's anchor, the outermost binding `m` (draft 2020-12,
    # section 8.2.3.2). Read from the document's top the root binds `leaf`'s.
    uri = "https://example.com/"
    root = {
        "$id": f"{uri}root",
        "properties": {"t": {"$ref": "holder"}, "v": {"$dynamicRef": "leaf#m"}},
    }
    holder = {
        "$id": f"{uri}holder",
        "$defs": {"m": {"$dynamicAnchor": "m", **_INT}},
        "properties": {"x": root},
    }
    leaf = {"$id": f"{uri}leaf", "$defs": {"m": {"$dynamicAnchor": "m", **_STR}}}
    documents = {f"{uri}holder": holder, f"{uri}leaf": leaf}
    inside = Compiler(root, documents=documents).below(("t", "x"))
    top = Compiler(root, documents=documents).below(())
    compiled = Compiler(root, documents=documents).compile(root)
    for value, held in (({"v": 1}, True), ({"v": "a"}, False)):
        assert inside.is_valid(value) is held
        assert compiled.is_valid({"t": {"x": value}}) is held
        assert top.is_valid(value) is compiled.is_valid(value) is not held


def test_below_reads_a_step_neither_a_key_nor_an_item_as_narrowing_nothing():
    # The path's type admits a key or `ITEM` alone; a caller's other step reads no keyword as
    # naming it, so the set stays the upper bound every value lies under.
    path: list[Any] = [0]
    assert Compiler({"additionalProperties": {"type": "string"}}).below(path) == JSON


@pytest.mark.parametrize(
    ("schema", "listed"),
    [
        (
            {
                "$defs": {"x": {"properties": {"a": {"type": "integer"}}, "required": ["a"]}},
                "$ref": "#/$defs/x",
                "type": "object",
                "properties": {"b": {"type": "string"}},
            },
            {"a": {"type": "integer"}, "b": {"type": "string"}},
        ),
        (
            {
                "$defs": {
                    "x": {"$ref": "#/$defs/y"},
                    "y": {"type": "object", "properties": {"c": {"type": "boolean"}}},
                },
                "$ref": "#/$defs/x",
            },
            {"c": {"type": "boolean"}},
        ),
        (
            {
                "type": ["object"],
                "properties": {"d": {"type": "null"}},
                "required": ["e"],
                "additionalProperties": {"type": "integer"},
            },
            {"d": {"type": "null"}, "e": {"type": "integer"}},
        ),
        (
            {
                "anyOf": [
                    {"properties": {"a": {"type": "integer"}}},
                    {"properties": {"a": {"type": "string"}}, "required": ["z"]},
                ]
            },
            {"a": {"type": ["integer", "string"]}, "z": True},
        ),
        (
            {"dependentRequired": {"p": ["q"]}, "if": {"required": ["r"]}, "then": {}},
            {"p": True, "q": True, "r": True},
        ),
        (
            # `below` reads a dependent schema at its own key alone, so `q` holds any value.
            {"dependentSchemas": {"p": {"properties": {"q": {"type": "integer"}}}}},
            {"q": True},
        ),
        (
            # A branch that is no object names nothing, and a target reached twice is read once.
            {
                "$defs": {"a": {"properties": {"k": {"type": "string"}}}},
                "allOf": [True, {"$ref": "#/$defs/a"}, {"$ref": "#/$defs/a"}],
            },
            {"k": {"type": "string"}},
        ),
        (
            # The branch read first is the boolean, and the walk goes on past it.
            {"allOf": [{"properties": {"a": {"type": "integer"}}}, True]},
            {"a": {"type": "integer"}},
        ),
        (
            {
                "oneOf": [
                    {"properties": {"a": {"type": "integer"}}, "required": ["a"]},
                    {"properties": {"a": {"type": "string"}}, "required": ["a"]},
                ]
            },
            {"a": {"type": ["integer", "string"]}},
        ),
        (
            # `below` unites the branch `if` and `then` take with `else`'s, and each name is
            # one branch's alone, so each holds any value.
            {
                "if": {"required": ["k"]},
                "then": {"properties": {"t": {"type": "integer"}}},
                "else": {"properties": {"e": {"type": "string"}}},
            },
            {"k": True, "t": True, "e": True},
        ),
        (
            # `below` reads no `$dynamicRef`, so `k` holds any value.
            {
                "$defs": {"t": {"$dynamicAnchor": "t", "properties": {"k": {"type": "integer"}}}},
                "$dynamicRef": "#t",
            },
            {"k": True},
        ),
        (
            # `leaf` resolves against the base the branch's own `$id` sets, `.../a/sub/leaf`;
            # against the root's it would be `.../a/leaf`.
            {
                "$id": "https://example.com/a/root",
                "allOf": [{"$id": "sub/inner", "$ref": "leaf"}],
                "$defs": {
                    "in": {
                        "$id": "https://example.com/a/sub/leaf",
                        "properties": {"right": {"type": "integer"}},
                    },
                    "out": {
                        "$id": "https://example.com/a/leaf",
                        "properties": {"wrong": {"type": "string"}},
                    },
                },
            },
            {"right": {"type": "integer"}},
        ),
    ],
    ids=[
        "a reference with siblings",
        "a chain of bare references",
        "a type list naming an object",
        "a field each branch of an anyOf declares",
        "names a dependency and an if require",
        "a key a dependent schema names",
        "a boolean branch and a target reached twice",
        "a boolean branch read before one naming a key",
        "a field each branch of a oneOf declares",
        "names a then and an else declare",
        "a key a dynamic reference's target names",
        "a reference read against the base its branch sets",
    ],
)
def test_properties_lists_each_key_a_branch_names_with_what_it_holds(schema, listed):
    read = Compiler(schema).properties()
    assert read.keys() == listed.keys()
    for name, subschema in listed.items():
        assert read[name].is_equivalent(compile_schema(subschema)), name


def test_properties_reads_a_target_shared_down_a_chain_once():
    # Forty definitions each applying the next twice reach the last by 2**40 paths: the walk
    # reads each target once, and a root no branch of which names a key lists none.
    defs: dict[str, object] = {
        f"d{k}": {"allOf": [{"$ref": f"#/$defs/d{k + 1}"}, {"$ref": f"#/$defs/d{k + 1}"}]}
        for k in range(40)
    }
    defs["d40"] = {"type": "object"}
    assert Compiler({"$defs": defs, "$ref": "#/$defs/d0"}).properties() == {}


def test_properties_lists_no_key_of_a_root_no_object_satisfies():
    # Merging the branches' properties would admit `{"b": 5}`; the first branch refuses `b`.
    schema = {
        "type": "object",
        "allOf": [
            {
                "type": "object",
                "properties": {"a": {"type": "string"}},
                "additionalProperties": False,
            },
            {"type": "object", "properties": {"b": {"type": "integer"}}, "required": ["b"]},
        ],
    }
    assert Compiler(schema).properties() == {}
    assert compile_schema(schema).is_empty()


def test_properties_lists_no_key_of_a_root_holding_values_but_no_object():
    # The root holds every string, and `properties` names `a`, which no string holds.
    assert Compiler({"type": "string", "properties": {"a": {"type": "integer"}}}).properties() == {}


def test_properties_reads_an_older_draft_through_upgrade_and_refuses_what_compile_does():
    older = {"$schema": "http://json-schema.org/draft-07/schema#", "properties": {"a": {}}}
    with pytest.raises(
        Unsupported, match=r"^a draft-07 document is read through `upgrade\(document\)` first"
    ):
        Compiler(older).properties()
    assert list(Compiler(upgrade(older, 7)).properties()) == ["a"]
    looping = {"$defs": {"x": {"$ref": "#/$defs/x"}}, "$ref": "#/$defs/x"}
    with pytest.raises(Unsupported, match=r"^\$ref '#/\$defs/x' reaches itself at one instance"):
        Compiler(looping).properties()


def test_item_prints_as_its_name():
    assert repr(ITEM) == "ITEM"


def test_a_one_of_whose_branches_are_disjoint_is_their_union():
    branches = [{"type": "string"}, {"type": "null"}]
    assert compile_schema({"oneOf": branches}) == compile_schema({"anyOf": branches})


def test_a_one_of_whose_branches_meet_holds_a_value_in_exactly_one():
    s = compile_schema({"oneOf": [{"type": "integer"}, {"minimum": 0}]})
    assert [s.is_valid(v) for v in (5, -1, 0.5, "x", -1.5)] == [False, True, True, True, False]


def test_a_pair_asked_before_is_answered_as_it_was_kept():
    # `str` and `int` share no value; kept as meeting, the pair is read back as meeting, asked
    # by two sets equal to the two kept, in the order they were asked, and asked again in the
    # other order.
    text, number = compile_schema({"type": "string"}), compile_schema({"type": "integer"})
    asked = Asked({(text, number): True})
    assert _meets(compile_schema({"type": "string"}), compile_schema({"type": "integer"}), asked)
    assert not _meets(number, text, asked)
    assert asked == {(text, number): True, (number, text): False}


def test_a_registered_keyword_is_tested_on_no_sample():
    # The caller's test runs on the values the caller checks, and not while a schema compiles.
    seen = []
    keyword = Keyword("object", lambda _, value: seen.append(value) or True)
    for branch in ({"type": "object"}, {"enum": [{"a": 1}, {"b": 2}], "maxProperties": 1}):
        seen.clear()
        root = {"oneOf": [{"x-size": 1}, {**branch, "x-size": 2}]}
        s = compile_schema(root, keywords={"x-size": keyword})
        assert seen == []
        assert not s.is_valid({"a": 1})
        assert seen


def _unique_or_long(least: int) -> dict[str, Any]:
    """Return a ``oneOf`` of the lists of no repeat and the lists of ``least`` items or more.

    valgebra leaves their meet undecided, since a function says which lists ``uniqueItems`` holds.
    """
    unique, long = {"type": "array", "uniqueItems": True}, {"type": "array", "minItems": least}
    return {"oneOf": [unique, long]}


def test_a_compiler_asks_four_undecided_questions_and_no_more():
    root = {"properties": {f"p{least}": _unique_or_long(least) for least in range(2, 9)}}
    compiler = Compiler(root)
    s = compiler.compile(root)
    assert compiler.asked.undecided == len(compiler.asked) == 4
    # Each pair left unasked is taken to meet, which its set says too: a list of both is refused.
    for least in range(2, 9):
        repeated, distinct = [0] * least, [*range(least)]
        assert s.is_valid({f"p{least}": repeated})
        assert s.is_valid({f"p{least}": distinct[1:]})
        assert not s.is_valid({f"p{least}": distinct})
        assert not s.is_valid({f"p{least}": repeated[1:]}) or least == 2


def test_a_decided_question_is_not_counted_among_the_undecided():
    """Ten pairs proved to meet or to be apart leave the four questions as they were."""
    texts = [
        {"oneOf": [{"type": "string", "pattern": one}, {"type": "string", "minLength": least}]}
        for least in range(5)
        for one in ("^a+$", "^[ab]{2}$")
    ]
    root = {"prefixItems": [*texts, _unique_or_long(2)]}
    compiler = Compiler(root)
    compiler.compile(root)
    assert set(compiler.asked.values()) == {True, False}
    assert compiler.asked.undecided == 1


@pytest.mark.parametrize("first", [True, False])
def test_a_value_a_branch_lists_and_both_hold_answers_for_the_pair(first):
    """The listed `[1, 2]` is long and repeats nothing, so the pair meets, and nothing is asked."""
    listed = {"enum": [[3, 3], [1, 2]], "uniqueItems": True}
    root = {"oneOf": [listed, {"minItems": 2}] if first else [{"minItems": 2}, listed]}
    compiler = Compiler(root)
    s = compiler.compile(root)
    assert compiler.asked == {}
    assert [s.is_valid(v) for v in ([1, 2], [3, 3], [1])] == [False, True, False]


def test_a_value_one_branch_alone_holds_answers_nothing():
    """`["a"]` is too short for the other branch, so the two are asked of, and proved apart."""
    branches = [{"enum": [["a"]], "minItems": 1}, {"type": "array", "minItems": 2}]
    compiler = Compiler({"oneOf": branches})
    s = compiler.compile(compiler.root)
    assert list(compiler.asked.values()) == [False]
    assert s == compile_schema({"anyOf": branches})


def test_each_reading_of_one_document_counts_the_same_questions():
    """A schema past valgebra's limit is read again, and asks no undecided question anew."""
    root = {"properties": {f"p{least}": _unique_or_long(least) for least in range(2, 9)}}
    compiler = Compiler(root)
    compiler.compile(root)
    again = compiler.replace(by_clauses=True, by_predicate=False)
    again.compile(root)
    assert again.asked is compiler.asked
    assert compiler.asked.undecided == len(compiler.asked) == 4


def test_eight_of_the_values_a_branch_lists_are_tried():
    """The ninth alone is in both branches, and valgebra is asked where no other is."""
    for before, undecided in ((7, 0), (8, 1)):
        listed = {"enum": [*([n, n] for n in range(before)), [1, 2]], "uniqueItems": True}
        root = {"oneOf": [listed, {"minItems": 2}]}
        compiler = Compiler(root)
        s = compiler.compile(root)
        assert compiler.asked.undecided == undecided
        assert [s.is_valid(v) for v in ([1, 2], [0, 0], [1, 2, 3])] == [False, True, True]


def test_a_one_of_written_twice_asks_once_whether_its_branches_meet():
    # The two `oneOf`s compile apart, to equal sets: the second asks the first one's question.
    one_of = {"oneOf": [{"type": "string", "maxLength": 2}, {"type": "string", "minLength": 2}]}
    root = {"properties": {"x": one_of, "y": json.loads(json.dumps(one_of))}}
    compiler = Compiler(root)
    s = compiler.compile(root)
    assert len(compiler.asked) == 1
    assert s.is_valid({"x": "a", "y": "abc"})
    assert not s.is_valid({"y": "ab"})


def test_a_one_of_naming_two_targets_asks_once_whether_they_meet():
    # Each use of a reference is the one set compiled for its target, so the second `oneOf`
    # is the first one's question, and the two compile to one set.
    a, b = {"type": "string", "maxLength": 2}, {"type": "string", "minLength": 2}
    one_of = {"oneOf": [{"$ref": "#/$defs/a"}, {"$ref": "#/$defs/b"}]}
    root = {"$defs": {"a": a, "b": b}, "properties": {"x": one_of, "y": one_of}}
    compiler = Compiler(root)
    s = compiler.compile(root)
    assert len(compiler.asked) == 1
    assert s.is_valid({"x": "a", "y": "abc"})
    assert not s.is_valid({"x": "ab"})


def test_a_one_of_nested_in_its_disjoint_branches_stays_under_the_node_bound():
    # Each level's second branch would be spelled twice, whole and complemented: 2**20
    # copies at the root, where twelve levels already pass valgebra's node bound.
    schema: dict = {"type": "null"}
    for _ in range(20):
        leaf = {"type": "object", "required": ["t"], "properties": {"t": {"const": "leaf"}}}
        node = {
            "type": "object",
            "required": ["t", "next"],
            "properties": {"t": {"const": "node"}, "next": schema},
        }
        schema = {"oneOf": [leaf, node]}
    s = compile_schema(schema)
    value: object = {"t": "leaf"}
    for _ in range(19):
        value = {"t": "node", "next": value}
    assert s.is_valid(value)
    assert not s.is_valid({"t": "node", "next": {"t": "other"}})


def test_a_chain_of_references_reads_each_subtree_once(monkeypatch: pytest.MonkeyPatch):
    # Each target's walk for whether it reaches itself reads the subtrees the walks of the
    # targets above it read: once a compile, a chain of n reads n + 1 subtrees, and read at
    # every walk, n * n / 2.
    n = 40
    defs: dict[str, object] = {
        f"d{i}": {"allOf": [{"$ref": f"#/$defs/d{i + 1}"}]} for i in range(n)
    }
    defs[f"d{n}"] = {"type": "string"}
    reads: list[object] = []
    read = schema_module._references

    def counted(node: object, base: str) -> Iterable[tuple[str, str, str]]:
        reads.append(node)
        return read(node, base)

    monkeypatch.setattr(schema_module, "_references", counted)
    s = compile_schema({"$defs": defs, "$ref": "#/$defs/d0"})
    assert s.is_valid("x")
    assert not s.is_valid(1)
    assert len(reads) == n + 1


def test_a_reference_that_reaches_itself_is_a_fixpoint():
    item = {"$ref": "#/$defs/tree"}
    tree = {"type": "object", "properties": {"kids": {"type": "array", "items": item}}}
    s = compile_schema({"$defs": {"tree": tree}, "$ref": "#/$defs/tree"})
    assert s.is_valid({"kids": [{"kids": []}]})
    assert not s.is_valid({"kids": [{"kids": [1]}]})


def test_a_set_built_around_an_open_fixpoint_is_reused_inside_it(monkeypatch: pytest.MonkeyPatch):
    # `mid` closes over the placeholder of `node`, still being built, so it is kept for that
    # build alone: `b` reads the set `a` built, and `mid` compiles once.
    defs = {
        "node": {
            "type": "object",
            "properties": {"a": {"$ref": "#/$defs/mid"}, "b": {"$ref": "#/$defs/mid"}},
        },
        "mid": {"type": "array", "items": {"$ref": "#/$defs/node"}},
    }
    compiled: list[object] = []
    compile_at = Compiler._compile_at

    def counted(self: Compiler, schema: object, base: str) -> Validator[Any]:
        compiled.append(schema)
        return compile_at(self, schema, base)

    monkeypatch.setattr(Compiler, "_compile_at", counted)
    s = compile_schema({"$defs": defs, "$ref": "#/$defs/node"})
    assert sum(schema is defs["mid"] for schema in compiled) == 1
    assert s.is_valid({"a": [{}], "b": [{"a": [], "b": [{}]}]})
    assert not s.is_valid({"b": [1]})
    assert not s.is_valid({"a": [{"b": [2]}]})


def _compiles_of(
    monkeypatch: pytest.MonkeyPatch, node: object, *, scoped: bool = False
) -> list[object]:
    """Record each compile of ``node`` at a base, those under the dynamic scope alone if asked."""
    compiled: list[object] = []
    compile_at = Compiler._compile_at

    def counted(self: Compiler, schema: object, base: str) -> Validator[Any]:
        if schema is node and (self._dynamic_scope or not scoped):
            compiled.append(schema)
        return compile_at(self, schema, base)

    monkeypatch.setattr(Compiler, "_compile_at", counted)
    return compiled


def test_a_set_built_inside_an_open_fixpoint_without_it_is_reused_after_it_closes(
    monkeypatch: pytest.MonkeyPatch,
):
    # `leaf` is read inside `node`'s build, after `self` used `node`'s placeholder, and holds
    # none of it: `b` reads the set `x` built, and `leaf` compiles once.
    defs = {
        "node": {
            "type": "object",
            "properties": {"self": {"$ref": "#/$defs/node"}, "x": {"$ref": "#/$defs/leaf"}},
        },
        "leaf": {"type": "string"},
    }
    compiled = _compiles_of(monkeypatch, defs["leaf"])
    s = compile_schema(
        {
            "$defs": defs,
            "type": "object",
            "properties": {"a": {"$ref": "#/$defs/node"}, "b": {"$ref": "#/$defs/leaf"}},
        }
    )
    assert len(compiled) == 1
    assert s.is_valid({"a": {"x": "s", "self": {"x": "t"}}, "b": "u"})
    assert not s.is_valid({"b": 1})
    assert not s.is_valid({"a": {"self": {"x": 2}}})


def test_a_resource_named_from_outside_and_from_inside_is_one_target(
    monkeypatch: pytest.MonkeyPatch,
):
    # Under the dynamic scope, the root's `$ref` enters `r`, binding `n` to it, and `next`'s
    # `$dynamicRef` from inside `r` reads that binding: both name `r` under one scope, and it
    # compiles once, its `next` the fixpoint's own placeholder.
    r = {
        "$id": "r",
        "$dynamicAnchor": "n",
        "type": "object",
        "properties": {"next": {"$dynamicRef": "#n"}},
    }
    q = {"$id": "q", "$dynamicAnchor": "n", "type": "string"}
    compiled = _compiles_of(monkeypatch, r, scoped=True)
    s = compile_schema({"$id": "https://example.com/root", "$ref": "r", "$defs": {"r": r, "q": q}})
    assert len(compiled) == 1
    assert s.is_valid({"next": {"next": {}}})
    assert not s.is_valid({"next": 1})


def test_a_target_named_before_and_after_the_index_is_built_is_one_target(
    monkeypatch: pytest.MonkeyPatch,
):
    # With no `$dynamicRef`, no scope is kept, and `#leaf`, an anchor, builds the index that
    # records the root's dynamic anchor while `t` is being built: `b` names `t` as the root
    # did, its placeholder, and `t` compiles once.
    t = {"type": "object", "properties": {"a": {"$ref": "#leaf"}, "b": {"$ref": "#/$defs/t"}}}
    compiled = _compiles_of(monkeypatch, t)
    s = compile_schema(
        {
            "$dynamicAnchor": "top",
            "$ref": "#/$defs/t",
            "$defs": {"t": t, "leaf": {"$anchor": "leaf", "type": "string"}},
        }
    )
    assert len(compiled) == 1
    assert s.is_valid({"a": "s", "b": {"a": "t"}})
    assert not s.is_valid({"a": 1})
    assert not s.is_valid({"b": {"a": 1}})


def test_a_refusal_inside_a_fixpoint_is_the_keywords_own():
    # Read as valgebra's limit, it would have the compiler try its other readings first, and
    # name the reference where the pattern refuses.
    schema = {
        "$defs": {"n": {"items": {"$ref": "#/$defs/n"}, "pattern": "(a)\\1"}},
        "$ref": "#/$defs/n",
    }
    with pytest.raises(Unsupported, match=r"^pattern .* holds a backreference"):
        compile_schema(schema)


#: A recursive schema reached through `patternProperties`, whose check is a callback run at
#: membership time, outside every fixpoint's builder.
_PATTERNED = {
    "type": "object",
    "patternProperties": {"^[a-z]": {"$ref": "#/$defs/h"}},
    "additionalProperties": False,
}
_TREE = {"$defs": {"h": {"oneOf": [{"type": "number"}, _PATTERNED]}}, "$ref": "#/$defs/h"}


class TestRecursionThroughCallbacks:
    @pytest.mark.parametrize(
        ("value", "admitted"),
        [({"k": 1}, True), ({"k": {"j": 2}}, True), ({"k": "x"}, False), ({"K": 1}, False)],
    )
    def test_a_pattern_property_reaching_its_fixpoint_checks_the_fixpoint(self, value, admitted):
        assert compile_schema(_TREE).is_valid(value) is admitted

    def test_a_set_built_inside_a_fixpoint_is_not_reused_outside_it(self):
        c = Compiler(_TREE)
        c.ref("#/$defs/h")
        assert c.compile(_PATTERNED).is_valid({"k": 1})

    def test_the_set_compiled_again_reads_format_as_the_compiler_does(self):
        # Five patterns are past what a clause holds, so each key's value is checked through
        # a callback, against the fixpoint compiled again at membership time.
        patterns = {p: {"$ref": "#/$defs/t"} for p in ("^a", "^b", "^c", "^d", "^e")}
        ipv4 = {"type": "string", "format": "ipv4"}
        t = {"anyOf": [{"type": "object", "patternProperties": patterns}, ipv4]}
        compiled = compile_schema({"$defs": {"t": t}, "$ref": "#/$defs/t"}, assert_format=True)
        assert not compiled.is_valid("nope")
        assert not compiled.is_valid({"a": "nope"})
        assert not compiled.is_valid({"a": {"b": "nope"}})
        assert compiled.is_valid({"a": {"b": "1.2.3.4"}})


@pytest.mark.parametrize(
    "schema",
    [
        {"required": "ab"},
        {"enum": "ab"},
        {"exclusiveMinimum": True},
        {"type": []},
        {"type": ["string", "string"]},
        {"multipleOf": 0},
        {"pattern": 5},
        {"properties": {"a": 3}},
        {"allOf": []},
        {"dependentRequired": {"a": "b"}},
    ],
)
def test_a_keyword_holding_what_the_meta_schema_refuses_is_refused(schema):
    with pytest.raises(Unsupported):
        compile_schema(schema)


def test_a_reference_reached_through_a_pointer_resolves_in_its_own_resource():
    # `y` sits in `x`'s resource, so its `#/$defs/z` is `x`'s `z`, however `y` is reached.
    schema = {
        "$defs": {
            "z": {"type": "string"},
            "x": {
                "$id": "http://example.com/x.json",
                "$defs": {"z": {"type": "integer"}, "y": {"$ref": "#/$defs/z"}},
            },
        },
        "$ref": "#/$defs/x/$defs/y",
    }
    assert compile_schema(schema).is_valid(1)
    assert not compile_schema(schema).is_valid("1")


class TestLookaheads:
    @pytest.mark.parametrize(
        ("pattern", "admitted", "refused"),
        [
            ("^(?!@@)[@a-z]+$", ["@a", "a@@"], ["@@a", "a b"]),
            ("^(?!interactive|name|style).+$", ["color", "xname"], ["names", ""]),
            ("^(?!pattern$).*$", ["patterns", ""], ["pattern"]),
            ("^(?=[^=]+$)(?!\\s+$)(.|\\n)+$", ["ab", " a "], ["a=b", "   "]),
            ("^((?!mode)(?!Mode).)*$", ["abc", ""], ["a mode b", "Moder", "a\nb"]),
            ("^(?=a)\\w+$", ["ab"], ["ba"]),
            ("^(?:(?!ab).)*$", ["ba", ""], ["xab"]),
        ],
    )
    def test_a_lookahead_opening_a_pattern_or_tempering_its_dot_is_a_set(
        self, pattern, admitted, refused
    ):
        s = compile_schema({"type": "string", "pattern": pattern})
        assert [s.is_valid(v) for v in admitted] == [True] * len(admitted)
        assert [s.is_valid(v) for v in refused] == [False] * len(refused)

    @pytest.mark.parametrize(
        "pattern",
        [
            "^(?!a)b|c",  # the lookahead binds the first branch alone
            "^((?!$).)*$",  # `$` matches the empty string at the end alone
            "^((?!x?).)*$",  # `x?` matches the empty string
            "^((?!\\b$).)*$",  # `\b$` matches at the end of "ab" alone, which the loop never tests
            "^((?!a).)+$",  # the loop runs once at least
            "^((?!\\ba).)*$",  # a boundary opening the body asserts a position
            "^((?!a\\b).)*$",  # and one closing it
            "a(?!b)",  # a lookahead past the start
        ],
    )
    def test_any_other_lookahead_is_refused(self, pattern):
        with pytest.raises(Unsupported, match="regex dialect"):
            compile_schema({"pattern": pattern})

    def test_a_relation_reads_the_lookahead(self):
        words = compile_schema({"type": "string", "pattern": "^[a-z@]+$"})
        unmarked = compile_schema({"type": "string", "pattern": "^(?!@@)[a-z@]+$"})
        assert unmarked.relation_to(words) == "subset"
        assert words.relation_to(unmarked) == "not_subset"


#: A pattern, a text, and whether ECMA-262 finds a match of the one in the other.
_ECMA_READINGS = [
    (r"^\d$", "١", False),
    (r"^\d$", "7", True),
    (r"^\w$", "é", False),
    (r"^\s$", "﻿", True),
    (r"^\s$", "\u0085", False),
    (r"^.$", " ", False),
    (r"^[\d]$", "١", False),
    (r"^[^\d]$", "١", True),
    (r"^\cJ$", "\n", True),
    (r"^abc$", "abc\n", False),
    (r"a\b", "aé", True),
    (r"a\B", "aé", False),
    (r"\bfoo\b", "afoo", False),
    (r"^[\b]$", "\x08", True),
    (r"^[\s\S]$", "\n", True),
    (r"^[a\D]$", "x", True),
    (r"^[a\D]$", "7", False),
    (r"^[^]$", "\n", True),
    (r"^[]$", "", False),
    (r"^[a&&b]$", "&", True),
    (r"^[a~~b]$", "~", True),
    (r"^[a[]$", "[", True),
    (r"^a\0b$", "a\x00b", True),
    # A range from `-`, and a `^` after a negated shorthand: valgebra's class syntax
    # reads both apart from ECMA-262, so every class atom is written as a code point.
    (r"^[--a]$", ".", True),
    (r"^[^--z]$", ".", False),
    (r"^[\D^_]$", "0", False),
    (r"^[\D^_]$", "^", True),
    (r"^[^a\S]$", " ", True),
    (r"^[^a\S]$", "x", False),
    (r"^\uD83D\uDE00$", "\U0001f600", True),
    (r"^\u{1F600}$", "\U0001f600", True),
    (r"^\u0041$", "A", True),
    (r"^\x41$", "A", True),
    (r"^\p{digit}+$", "\u0663", True),
    (r"^\p{sc=Grek}$", "\u03b1", True),
    (r"^[\p{Lu}]$", "A", True),
    (r"^[\p{Lu}]$", "a", False),
    # Annex B's literals, read as the character as every dialect reads them.
    (r"^a\:b$", "a:b", True),
    (r"^PUBMED:\{d}$", "PUBMED:{d}", True),
    (r"^x]$", "x]", True),
    (r"^a{b$", "a{b", True),
]


class TestEcmaDialect:
    @pytest.mark.parametrize(("pattern", "text", "admitted"), _ECMA_READINGS)
    def test_a_pattern_means_what_ecma_262_says(self, pattern, text, admitted):
        assert compile_schema({"pattern": pattern}).is_valid(text) is admitted

    @pytest.mark.parametrize(
        "pattern",
        [
            r"\A",
            r"\z",
            r"\a",
            r"\x{41}",
            r"\U00000041",
            r"\pL",
            r"\p{Greek}",
            r"\p{lu}",
            r"(?i)a",
            r"(?P<n>a)",
            r"a**",
            r"a{1}{2}",
            r"^*",
            r"a{,3}",
            r"x{2,1}",
            r"[\d-z]",
            r"[z-a]",
            r"a)|(b",
            r"(a",
            r"^(?=a",
            "a\\",
            r"\u{zz}",
            r"\u{110000}",
            r"\u12",
        ],
    )
    def test_a_pattern_ecma_262_refuses_under_u_is_refused(self, pattern):
        # Each reads differently in valgebra's engine, Annex B or Python's `re`: `\A` is an
        # anchor to one and the letter to another, and `a)|(b` would close the group the
        # search wraps the pattern in.
        with pytest.raises(Unsupported, match="ECMA-262 refuses"):
            compile_schema({"pattern": pattern})

    @pytest.mark.parametrize(
        ("pattern", "refusal"),
        [
            (r"(a)\1", "holds a backreference"),
            (r"(?<n>a)\k<n>", "holds a backreference"),
            (r"[abc", "has an unclosed class"),
        ],
    )
    def test_a_backreference_or_an_unclosed_class_is_refused_by_name(self, pattern, refusal):
        with pytest.raises(Unsupported, match=re.escape(f"pattern {pattern!r} {refusal}")):
            compile_schema({"pattern": pattern})

    @pytest.mark.parametrize(
        ("pattern", "written"),
        [
            (r"^a{2}\u{41}$", r"^a{2}\x{41}$"),
            (r"\u{41}\u{42}", r"\x{41}\x{42}"),
            (r"\u{41}b", r"\x{41}b"),
            (r"\u{10FFFF}", r"\x{10FFFF}"),
            ("\\u0041b", r"\x{41}b"),
            ("\\uD83D\\uDE00a", r"\x{1F600}a"),
            # A lead surrogate pairs with a trail alone, and with no `\u` before it.
            ("\\u0041\\uDE00", r"\x{41}\x{DE00}"),
            (r"\uD83DxxDE00", r"\x{D83D}xxDE00"),
            (r"\P{L}", r"\P{L}"),
            (r"[\p{L}\p{N}]", r"[\p{L}\p{N}]"),
            (r"[a-]", r"[\x{61}\x{2D}]"),
            (r"[a-a]", r"[\x{61}]"),
            # A shorthand in a class adds its ranges to the ones before it, and an upper-case
            # one is the scalar values outside its lower-case one's.
            (r"[a\d]", r"[\x{61}\x{30}-\x{39}]"),
            (r"\D", r"[\x{0}-\x{2F}\x{3A}-\x{D7FF}\x{E000}-\x{10FFFF}]"),
            (r"[\b]", r"[\x{8}]"),
            # Outside a class `\B` is a boundary's complement, and no escape of a letter.
            (r"a\Bb", r"a(?-u:\B)b"),
            (r"a\-b", r"a\x{2D}b"),
            ("X*", "X*"),
            ("a{", r"a\x{7B}"),
            ("a}", r"a\x{7D}"),
            ("a]", r"a\x{5D}"),
            (r"\x41b", r"\x{41}b"),
            (r"\cAb", r"\x{1}b"),
            # The letter after `\c` is read at its own place, here past the pattern's start.
            (r"ab\cJ", r"ab\x{A}"),
            # `\0` is NUL, two characters read. Each `\0` row opens its pattern, so a
            # reading that steps back from it leaves the pattern rather than reading it again.
            (r"\0", r"\x{0}"),
            (r"\p{gc=L}", r"\p{gc=L}"),
            (r"\p{General_Category=Lu}", r"\p{General_Category=Lu}"),
            ("a{2,2}", "a{2,2}"),
            ("a+?b", "a+?b"),
            # `[]` holds nothing and `[^]` everything; a `]` right after `[^` closes the class.
            ("[]a", r"[^\s\S]a"),
            ("[^]a", "(?s:.)a"),
            ("a[^]]x", r"a(?s:.)\x{5D}x"),
            (r"[\]]x", r"[\x{5D}]x"),
        ],
    )
    def test_each_reading_is_written_in_valgebra_s_dialect(self, pattern, written):
        assert patterns.ecma(pattern) == written

    @pytest.mark.parametrize(
        ("pattern", "what"),
        [
            (r"\u{}", r"a malformed \u{...} escape"),
            (r"\u{110000}", r"a malformed \u{...} escape"),
            (r"\u{12", r"a malformed \u{...} escape"),
            (r"\u12", r"a \u escape without four hex digits"),
            ("a\\", "a trailing backslash"),
            (r"\X", r"the escape \X"),
            # ECMA-262 lets no digit follow `\0` under `u`, and the `)` after one is read.
            (r"\01", r"the escape \0"),
            (r"\0)", "an unmatched )"),
            ("*a", "a quantifier with nothing to repeat"),
            (r"\b+", "a quantifier with nothing to repeat"),
            ("(?=*a)", "a quantifier with nothing to repeat"),
            ("a{,3}", "a count with no lower bound"),
            ("a)", "an unmatched )"),
            ("(a", "an unclosed group"),
            ("(?i)a", "a group form other than (?:, a lookaround or a name"),
            (r"[\d-z]", "a class range with a class escape at an end"),
            ("[z-a]", "a class range whose ends are out of order"),
            ("x{2,1}", "the count {2,1} out of order"),
            (r"\pL", "the property escape " + repr("\\p")),
            (r"\p{}", "the property escape " + repr("\\p{}")),
            (r"\p{Foo}", "the property escape " + repr("\\p{Foo}")),
            # valgebra's engine reads a name whatever its case, and a script with no `sc=`.
            (r"\p{alphabetic}", "the property escape " + repr("\\p{alphabetic}")),
            (r"\p{Greek}", "the property escape " + repr("\\p{Greek}")),
            *(
                (group, "a group form other than (?:, a lookaround or a name")
                for group in (
                    "(?-:a)",
                    "(?ii:a)",
                    "(?i-i:a)",
                    "(?x:a)",
                    "(?Pab>c)",
                )
            ),
        ],
    )
    def test_each_refusal_names_the_pattern_and_what_it_holds(self, pattern, what):
        said = f"pattern {pattern!r} holds {what}, which ECMA-262 refuses under `u`"
        with pytest.raises(Unsupported, match=f"^{re.escape(said)}$"):
            patterns.ecma(pattern)

    @pytest.mark.parametrize(
        ("pattern", "what"),
        [
            (r"\p{CWKCF}", "the property escape " + repr("\\p{CWKCF}")),
            (r"\P{CWKCF}", "the property escape " + repr("\\P{CWKCF}")),
            ("(?i:a)", "a group that sets flags, '(?i:'"),
            ("x(?s-im:a)", "a group that sets flags, '(?s-im:'"),
            ("(?-m:a)", "a group that sets flags, '(?-m:'"),
            *(
                (group, "a group named by no ASCII identifier")
                for group in ("(?<é>a)", "(?<$é1>a)", r"(?<\u0061>a)", "(?<1>a)", "(?<a", "(?<")
            ),
        ],
    )
    def test_a_construct_ecma_262_reads_is_refused_as_this_package_s_limit(self, pattern, what):
        said = f"pattern {pattern!r} holds {what}, which this package does not read"
        with pytest.raises(Unsupported, match=f"^{re.escape(said)}$"):
            compile_schema({"pattern": pattern})

    def test_a_binary_property_is_read_by_either_of_its_names(self):
        for one, other, held in (
            ("Alphabetic", "Alpha", "é"),
            ("White_Space", "space", "\x85"),
            ("Uppercase", "Upper", "É"),
            ("ID_Start", "IDS", "x"),
        ):
            asked = compile_schema({"pattern": rf"^\p{{{one}}}$"})
            assert asked.is_valid(held)
            assert not asked.is_valid("-")
            assert asked.is_equivalent(compile_schema({"pattern": rf"^[\p{{{other}}}]$"}))
            assert not asked.is_equivalent(compile_schema({"pattern": rf"^\P{{{one}}}$"}))

    @pytest.mark.parametrize(
        "pattern",
        # Refused whole, in a tempered dot's body, and in an opening lookahead's.
        ["a(?!b)", "^((?!a(?!b)).)*$", "^(?!a(?!b))c"],
    )
    def test_a_part_valgebra_s_engine_refuses_names_the_whole_pattern(self, pattern):
        said = (
            f"pattern {pattern!r} is outside valgebra's regex dialect: invalid regular expression"
        )
        with pytest.raises(Unsupported, match=f"^{re.escape(said)}") as refused:
            compile_schema({"pattern": pattern})
        assert isinstance(refused.value.__cause__, ValueError)

    @pytest.mark.parametrize(
        ("ranges", "outside"),
        [
            (((0, 0),), ((1, 0xD7FF), (0xE000, 0x10FFFF))),
            (((5, 5),), ((0, 4), (6, 0xD7FF), (0xE000, 0x10FFFF))),
            (((0xD7FF, 0xD7FF),), ((0, 0xD7FE), (0xE000, 0x10FFFF))),
            (((0, 0xD7FE),), ((0xD7FF, 0xD7FF), (0xE000, 0x10FFFF))),
        ],
        ids=["the first code point", "one inside", "a segment's last", "all but its last"],
    )
    def test_the_complement_of_ranges_holds_each_scalar_value_outside_them(self, ranges, outside):
        # Read whole, a negated class is the complement; asked directly, each end of a segment
        # is held or not by one code point.
        assert patterns._complement(ranges) == outside

    def test_the_complement_of_ranges_touching_a_segments_ends_holds_no_empty_range(self):
        # Its one caller complements `\d`, `\w` and `\s`, whose ranges touch no end of a scalar
        # segment and no neighbor; these touch the start, each other, and the last code point.
        ranges = ((0, 0x40), (0x41, 0x60), (0xE000, 0x10FFFF))
        assert patterns._complement(ranges) == ((0x61, 0xD7FF),)


def _failed(schema: object, value: object) -> tuple[Compiler, ErrorItem]:
    """Return a compiler of ``schema`` and the one failure valgebra reports of ``value``."""
    compiler = Compiler(schema)
    values = compiler.compile(schema)
    with pytest.raises(ValidationError) as caught:
        values.validate(value)
    (failure,) = caught.value.errors
    return compiler, failure


class TestPatternText:
    @pytest.mark.parametrize(
        ("pattern", "text"),
        [
            ("^ab$", "ab"),
            ("^ab", "ab(?s:.*)"),
            ("ab$", "(?s:.*)ab"),
            ("ab", "(?s:.*)ab(?s:.*)"),
            ("^$", ""),
            ("^", "(?s:.*)"),
            ("$^", "(?s:.*)$^(?s:.*)"),
            # An anchor inside a group, or one of a class or an escape, opens or closes no text.
            ("(^a)$", "(?s:.*)(^a)"),
            ("[$]", r"(?s:.*)[\x{24}](?s:.*)"),
            (r"^a\$", r"a\x{24}(?s:.*)"),
            # A bar inside a group, a class or an escape is within the anchors.
            ("^(a|b)$", "(a|b)"),
            (r"^[|]\|(?:(a)|b)$", r"[\x{7C}]\x{7C}(?:(a)|b)"),
            # An anchor binds one alternative where the text alternates outside every group.
            ("^a|b$", "(?s:.*)(?:^a|b$)(?s:.*)"),
            ("^(a)|(b)$", "(?s:.*)(?:^(a)|(b)$)(?s:.*)"),
            ("^((a)|b)|c$", "(?s:.*)(?:^((a)|b)|c$)(?s:.*)"),
        ],
    )
    def test_a_pattern_between_its_anchors_is_matched_whole(self, pattern, text):
        compiler = Compiler({"type": "string", "pattern": pattern})
        found = compiler.compile(compiler.root)
        assert compiler.patterns == {text: {pattern}}
        # ECMA-262's `test` searches: the strings the pattern is found in, its anchors as written.
        searched = Validator(Annotated[str, Regex(f"(?s:.*)(?:{ecma(pattern)})(?s:.*)")])
        assert found.relation_to(searched) == searched.relation_to(found) == "subset"

    def test_an_anchor_holds_at_the_ends_of_the_text_and_no_line_s(self):
        for pattern in ("^a$", "^a", "a$"):
            admits = compile_schema({"type": "string", "pattern": pattern}).is_valid
            assert admits("a")
            assert admits("a\nb") == (not pattern.endswith("$"))
            assert admits("b\na") == (not pattern.startswith("^"))
            assert not admits("\nb")

    def test_a_lookahead_leaves_the_rest_between_its_anchors(self):
        # `^(?!A)B$` is the strings `^B$` finds a match in, less those `A` starts.
        ahead = compile_schema({"type": "string", "pattern": "^(?!ab)[a-z]+$"})
        assert "Regex('[\\\\x{61}-\\\\x{7A}]+')" in repr(ahead)


class _Unit(enum.StrEnum):
    """Texts whose `repr` names the member, not the text alone."""

    LOW = "low"


class _Rank(enum.IntEnum):
    ONE = 1


class _Half(float):
    """A number whose own methods lie of it."""

    __slots__ = ()
    __hash__ = float.__hash__

    def __eq__(self, _other: object) -> bool:
        return True

    def __float__(self) -> float:
        return 7.0


@pytest.mark.parametrize(
    ("given", "held"),
    [
        (_Rank.ONE, 1),
        (_Half(0.5), 0.5),
        (_Half(2), 2.0),
        (_Half("inf"), math.inf),
        (_Unit.LOW, "low"),
        ([_Rank.ONE, True, None], [1, True, None]),
        ({"k": [_Half(0.5), _Unit.LOW]}, {"k": [0.5, "low"]}),
    ],
    ids=repr,
)
def test_a_constant_given_as_an_instance_of_a_subclass_is_the_value_it_holds(given, held):
    for schema, plain in (
        ({"const": given}, {"const": held}),
        ({"enum": [given, 3]}, {"enum": [held, 3]}),
        ({"oneOf": [{"const": given}, {"const": 3}]}, {"enum": [held, 3]}),
    ):
        compiled = compile_schema(schema)
        assert compiled == compile_schema(plain)
        assert compiled.is_valid(held)
        listed = constants(schema)
        assert _spelled_as(listed) == _spelled_as(constants(plain))
        if "oneOf" not in schema:
            assert _spelled_as(finite(schema)) == _spelled_as(finite(plain))


class TestPatternWording:
    def test_a_pattern_spelling_a_lookahead_in_a_class_is_named_in_the_schemas_text(self):
        # `[(?=]` holds the three characters, no lookahead: one text valgebra matches whole.
        compiler, failure = _failed({"type": "string", "pattern": "^[(?=]$"}, "x")
        assert compiler.reworded(failure)["expected"] == "a string matching '^[(?=]$'"

    def test_a_failed_pattern_is_named_in_the_schemas_text(self):
        # The client holds the schema's text, which the `jsonschema` package words with.
        compiler, failure = _failed({"type": "string", "pattern": "^[a-f0-9]{24}$"}, "nope")
        named = compiler.reworded(failure)
        assert named["expected"] == "a string matching '^[a-f0-9]{24}$'"
        assert named["message"] == (
            "expected a string matching '^[a-f0-9]{24}$', got 'nope' [string_pattern_mismatch]"
        )
        assert {k: named[k] for k in ("code", "path", "value")} == {
            k: failure[k] for k in ("code", "path", "value")
        }

    @pytest.mark.parametrize(
        ("schema", "value", "expected"),
        [
            (
                {"properties": {"id": {"pattern": "^[a-f]{2}$"}}},
                {"id": "zz"},
                "one of: not str, str and a string matching '^[a-f]{2}$'",
            ),
            (
                {"type": "object", "propertyNames": {"pattern": "^[a-f]+$"}},
                {"zz": 1},
                "a string matching '^[a-f]+$'",
            ),
            (
                {"type": "object", "patternProperties": {"^s_": {}}, "additionalProperties": False},
                {"x": 1},
                "a string matching '^s_'",
            ),
            ({"type": "string", "pattern": "^it's$"}, "its", """a string matching "^it's$\""""),
        ],
    )
    def test_each_keyword_writing_a_pattern_names_it(self, schema, value, expected):
        compiler, failure = _failed(schema, value)
        assert compiler.reworded(failure)["expected"] == expected

    @pytest.mark.parametrize(
        ("pattern", "text"), [(p, t) for p, t, admitted in _ECMA_READINGS if not admitted]
    )
    def test_a_pattern_ecma_262_reads_is_named_as_written(self, pattern, text):
        compiler, failure = _failed({"type": "string", "pattern": pattern}, text)
        assert compiler.reworded(failure)["expected"] == f"a string matching {pattern!r}"

    @pytest.mark.parametrize(
        ("schema", "value"),
        [
            # A part a lookahead is read as, which is not the pattern.
            ({"type": "string", "pattern": "^(?!ab)[a-z]+$"}, "abc"),
            ({"type": "string", "pattern": "^((?!x).)*$"}, "axb"),
            # Two texts valgebra is given as one.
            ({"type": "string", "anyOf": [{"pattern": r"^\d$"}, {"pattern": "^[0-9]$"}]}, "c"),
        ],
    )
    def test_a_part_or_a_shared_text_is_named_as_valgebra_gave_it(self, schema, value):
        compiler, failure = _failed(schema, value)
        assert compiler.reworded(failure) == failure

    @pytest.mark.parametrize(
        ("schema", "value", "expected"),
        [
            ({"const": "kitchen"}, "hall", "the literal 'kitchen'"),
            (
                {"enum": ["low", "high", "low"]},
                "x",
                "one of: the literal 'low', the literal 'high'",
            ),
            ({"const": "a|b.c"}, "a", "the literal 'a|b.c'"),
            ({"const": _Unit.LOW}, "x", "the literal 'low'"),
            ({"enum": [_Unit.LOW, "high"]}, "x", "one of: the literal 'low', the literal 'high'"),
            ({"enum": [{"k": "low"}]}, {"k": "x"}, "the literal 'low'"),
            ({"enum": ["high", {"k": "low"}]}, {"k": "x"}, "the literal 'low'"),
            ({"const": ["a", {"k": "it's"}]}, ["a", {"k": "x"}], """the literal "it's\""""),
            (
                {"enum": ["low", None, "high"]},
                "x",
                "one of: None, the literal 'low', the literal 'high'",
            ),
            (
                {"oneOf": [{"const": "b", "title": "B"}, {"const": "a", "title": "A"}]},
                "x",
                "one of: the literal 'b', the literal 'a'",
            ),
        ],
    )
    def test_a_failed_constant_is_named_by_the_strings_the_schema_lists(
        self, schema, value, expected
    ):
        compiler, failure = _failed(schema, value)
        named = compiler.reworded(failure)
        assert named["expected"] == expected
        message = named["message"]
        assert isinstance(message, str)
        assert f"expected {expected}, got " in message

    def test_a_character_that_does_not_print_is_its_code_point_in_the_pattern(self):
        text, body = "a\n\u200b\u00e9", "a\\x{A}\\x{200B}\u00e9"
        compiler, failure = _failed({"const": text}, "x")
        assert compiler.patterns == {body: {(text,)}}
        assert failure["expected"] == f"a string matching {body!r}"

    def test_a_long_list_is_named_as_far_as_valgebra_names_a_union(self):
        for count, more in ((64, ""), (65, ", ...")):
            compiler, failure = _failed({"enum": [f"w{i}" for i in range(count)]}, "x")
            named = compiler.reworded(failure)["expected"]
            listed = ", ".join(f"the literal 'w{i}'" for i in range(64))
            assert named == f"one of: {listed}{more}"
            union_of_them = Validator(schema_module._literal(tuple(range(count))))
            with pytest.raises(ValidationError) as caught:
                union_of_them.validate("x")
            assert str(caught.value.errors[0]["expected"]).endswith(more or "the literal 63")

    def test_a_constant_spelling_the_text_of_a_pattern_is_named_by_its_own(self):
        body = "a+(?s:.*)"
        schema = {"type": "string", "anyOf": [{"pattern": "^a+"}, {"const": body}]}
        compiler, failure = _failed(schema, "b")
        assert compiler.patterns == {body: {"^a+"}, r"a\+\(\?s:\.\*\)": {(body,)}}
        named = compiler.reworded(failure)["expected"]
        assert isinstance(named, str)
        assert f"the literal {body!r}" in named
        assert "a string matching '^a+'" in named

    def test_a_text_a_pattern_and_a_constant_share_is_named_as_valgebra_gave_it(self):
        schema = {"anyOf": [{"type": "string", "pattern": "^red$"}, {"const": "red"}]}
        compiler, failure = _failed(schema, "x")
        assert compiler.patterns == {"red": {"^red$", ("red",)}}
        assert compiler.reworded(failure) == failure

    def test_the_value_is_never_renamed(self):
        schema = {"type": "string", "pattern": "^a$"}
        compiler, failure = _failed(schema, "b")
        label = failure["expected"]
        assert isinstance(label, str)
        _, spelled = _failed(schema, label)
        named = compiler.reworded(spelled)
        message, given = named["message"], spelled["message"]
        assert isinstance(message, str)
        assert isinstance(given, str)
        assert named["value"] == spelled["value"] == repr(label)
        assert message.partition(", got ")[2] == given.partition(", got ")[2]
        assert message.startswith("expected a string matching '^a$', got ")
        # Nor where it spells the whole span.
        _, twice = _failed(schema, f"expected {label}, got ")
        named = compiler.reworded(twice)
        assert named["message"] == (
            f"expected a string matching '^a$', got {twice['value']} [{twice['code']}]"
        )
        assert named["expected"] == "a string matching '^a$'"

    def test_a_message_is_renamed_beside_a_path_that_says_expected(self):
        fields = {"expected k": {"type": "string", "pattern": "^a$"}}
        compiler, failure = _failed({"type": "object", "properties": fields}, {"expected k": "b"})
        label, message = failure["expected"], failure["message"]
        assert isinstance(label, str)
        assert isinstance(message, str)
        assert message.index("expected ") < message.index(f"expected {label}")
        named = compiler.reworded(failure)["message"]
        assert named == message.replace(label, "a string matching '^a$'")
        # A message of a caller's that holds no span is kept, and its set is named.
        for other in ("", "expected ", "refused", f"{message} (in a list)"):
            kept = compiler.reworded({**failure, "message": other})
            assert (kept["message"], kept["expected"]) == (other, "a string matching '^a$'")
        for key, other in (("message", None), ("message", [1] * 99), ("code", None), ("value", 3)):
            kept = compiler.reworded({**failure, key: other})
            assert kept == {**failure, key: other, "expected": "a string matching '^a$'"}
        less = {key: held for key, held in failure.items() if key != "code"}
        assert compiler.reworded(less)["message"] == message
        # The set alone is no message of valgebra's.
        assert compiler.reworded({**failure, "message": label})["message"] == label
        # Under such a path too, a value spelling the whole span is no part of it.
        span = f"expected {label}, got "
        _, twice = _failed({"type": "object", "properties": fields}, {"expected k": span})
        given = str(twice["message"])
        assert given.count(span) == 2
        named = compiler.reworded(twice)["message"]
        assert named == given.replace(label, "a string matching '^a$'", 1)

    def test_a_failure_naming_no_expected_text_is_kept_as_given(self):
        # valgebra words every failure's `expected`; a caller's mapping without one names no
        # pattern to rename, and comes back as a copy.
        compiler, failure = _failed({"type": "string", "pattern": "^a$"}, "b")
        given = {**failure, "expected": None}
        kept = compiler.reworded(given)
        assert kept == given
        assert kept is not given


def _relations(schemas: list[dict[str, Any]], values: list[object]) -> dict[str, int]:
    """Count each answer between ``schemas``, every decided one held to the values' membership."""
    compiled = [compile_schema(s) for s in schemas]
    admits = [[s.is_valid(v) for v in values] for s in compiled]
    counts = {"subset": 0, "not_subset": 0, "undecided": 0}
    for (a, left), (b, right) in itertools.product(enumerate(compiled), repeat=2):
        answer = left.relation_to(right)
        counts[answer] += 1
        escapes = any(x and not y for x, y in zip(admits[a], admits[b], strict=True))
        # Each refutation here has its witness among the values, and no proof has one.
        assert answer == "undecided" or escapes == (answer == "not_subset"), (
            schemas[a],
            schemas[b],
        )
    return counts


class TestWhatAPredicateLeavesDecided:
    """A keyword checked by a predicate is written beside the sets valgebra decides of it."""

    @pytest.mark.parametrize(
        ("schema", "other", "relation"),
        [
            ({"type": "array"}, _UNIQUE, "not_subset"),
            ({"type": "array", "items": {"type": "integer"}}, _UNIQUE, "not_subset"),
            ({"type": "array", "items": {"type": "null"}}, _UNIQUE, "not_subset"),
            ({"type": "array", "items": {"type": "boolean"}}, _UNIQUE, "not_subset"),
            ({"type": "array", "items": {"type": "string"}}, _UNIQUE, "not_subset"),
            ({"type": "array", "items": {"type": "array"}}, _UNIQUE, "not_subset"),
            ({"type": "array", "items": {"type": "object"}}, _UNIQUE, "not_subset"),
            ({"maxItems": 1}, _UNIQUE, "subset"),
            ({"items": {"type": "boolean"}, "minItems": 3, "type": "array"}, _UNIQUE, "not_subset"),
            ({"type": "integer"}, {"multipleOf": 0.1}, "subset"),
            ({"type": "integer"}, {"multipleOf": 1.5}, "not_subset"),
            ({"type": "integer", "multipleOf": 3}, {"multipleOf": 0.3}, "subset"),
            ({"multipleOf": 1.5}, {"multipleOf": 0.5}, "subset"),
            ({"multipleOf": 0.5}, {"multipleOf": 1.5}, "not_subset"),
            ({"type": "number"}, {"multipleOf": 0.1}, "not_subset"),
            ({"type": "number"}, {"multipleOf": 2**60}, "not_subset"),
            ({"multipleOf": 0.2}, {"multipleOf": 0.1}, "undecided"),
            ({"maxProperties": 0}, {"propertyNames": {"not": {"pattern": "^a"}}}, "subset"),
            ({"contains": _INT, "minContains": 2}, {"contains": _INT}, "subset"),
            ({"contains": _INT, "minContains": 2}, {"minItems": 2}, "subset"),
            ({"items": _INT, "minItems": 2}, {"contains": _INT, "minContains": 2}, "subset"),
            ({"type": "array", "items": _STR}, {"contains": _INT, "minContains": 2}, "not_subset"),
            ({"maxItems": 2}, {**_ANY_INT, "maxContains": 2}, "subset"),
            ({"type": "array", "items": _STR}, {**_ANY_INT, "maxContains": 2}, "subset"),
            (
                {"type": "array", "items": _INT, "minItems": 3, "maxItems": 3},
                {**_ANY_INT, "maxContains": 2},
                "not_subset",
            ),
            ({"items": _INT, "type": "array"}, {**_ANY_INT, "maxContains": 2}, "not_subset"),
            (
                {"contains": _INT, "minContains": 3, "maxContains": 2},
                {"type": "null"},
                "not_subset",
            ),
            (
                {"type": "array", "contains": _INT, "minContains": 3, "maxContains": 2},
                False,
                "subset",
            ),
        ],
    )
    def test_a_relation_the_sets_beside_the_predicate_settle(self, schema, other, relation):
        assert compile_schema(schema).relation_to(compile_schema(other)) == relation

    def test_a_step_in_halves_agrees_with_exact_arithmetic(self):
        # Integers, floats with a half, floats past 2**53 and any floats; seed 0.
        rng = random.Random(0)
        for _ in range(60):
            step = rng.choice([1, 3, 5, 7, 2**52 + 1, rng.randrange(1, 2**53, 2)]) / 2
            compiler = Compiler({"multipleOf": step})
            s = compiler.compile(compiler.root)
            assert compiler.opaque == set()
            for value in (
                rng.randrange(2**60),
                rng.randrange(2**50) / 2,
                float(rng.randrange(2**60)),
                rng.uniform(-9, 9),
                step * rng.randrange(1000),
                int(step * 2) * rng.randrange(2**40),
            ):
                assert s.is_valid(value) == (Fraction(value) % Fraction(step) == 0), (value, step)

    def test_the_integral_multiples_of_a_fraction_are_decided_up_to_the_exact_step(self):
        # No float prints as a fraction whose numerator is 2**53, so it is asked directly.
        edge = schema_module.EXACT_STEP
        for numerator, answer in ((edge, "subset"), (edge + 1, "undecided")):
            multiples, _ = schema_module._multiples_of(Fraction(numerator, 5))
            integral = compile_schema({"type": "integer", "multipleOf": numerator})
            assert integral.relation_to(multiples) == answer

    @pytest.mark.parametrize("step", [0.1, 0.0075, 0.25, 1e-7, 5e-324, 2.3, 1e22 + 2**22, 2**60])
    def test_no_member_is_lost_to_the_set_a_step_leaves_out(self, step):
        # The number a step is refuted by is written beside the check, so it must be no multiple.
        s = compile_schema({"multipleOf": step})
        exact = Fraction(int(step)) if float(step).is_integer() else Fraction(str(step))
        near = [k * step for k in range(-3, 4)] + [step / 2, step / 4, 1, 1.0, 0.5, 0.05, 0.0]
        for value in near:
            read = Fraction(int(value)) if float(value).is_integer() else Fraction(str(value))
            assert s.is_valid(value) == (read % exact == 0), value

    def test_a_count_is_decided_as_the_lists_holding_it_say(self):
        bodies: list[dict[str, Any]] = [_INT, {"const": 1}]
        counts: list[dict[str, int]] = [
            {**low, **high}
            for low in ({}, {"minContains": 0}, {"minContains": 2})
            for high in ({}, {"maxContains": 0}, {"maxContains": 1}, {"maxContains": 2})
        ]
        schemas = [{"type": "array", "contains": b, **n} for b in bodies for n in counts]
        schemas += [{"type": "array", "items": _INT, "minItems": 2}, {"maxItems": 1}]
        values: list[object] = [
            list(items)
            for size in range(5)
            for items in itertools.combinations_with_replacement((1, 2, "s"), size)
        ]
        for schema in schemas[:-2]:
            s, inner = compile_schema(schema), compile_schema(schema["contains"])
            for value in values:
                assert isinstance(value, list)
                held = sum(inner.is_valid(v) for v in value)
                low, high = schema.get("minContains", 1), schema.get("maxContains", 9)
                assert s.is_valid(value) == (low <= held <= high)
        answered = _relations(schemas, [*values, "x"])
        assert answered["subset"] + answered["not_subset"] > 2 * answered["undecided"]

    def test_a_count_fails_the_list_and_names_no_item(self):
        # No one item has to be in the subschema, so none is at fault.
        # The count that refuses is named, and `contains` where no item is in the subschema.
        for counts, value, keyword in (
            ({"minContains": 2}, [1, "a", "b"], "minContains"),
            ({"minContains": 2}, [1], "minContains"),
            ({"minContains": 2, "maxContains": 3}, [1], "minContains"),
            ({"minContains": 2}, ["a"], "contains"),
            ({"maxContains": 1}, [1, 2], "maxContains"),
            ({"minContains": 0, "maxContains": 1}, [1, 2, "a"], "maxContains"),
            ({"minContains": 0, "maxContains": 0}, ["a", 2], "maxContains"),
            # A least count of zero holds a list with no such item.
            ({"minContains": 0, "minItems": 2}, ["a"], "minItems"),
        ):
            compiler = Compiler({"contains": _INT, **counts})
            with pytest.raises(ValidationError) as refused:
                compiler.compile(compiler.root).validate(value)
            assert [e["path"] for e in refused.value.errors] == [()]
            assert compiler.keywords_failed(value, ()) == [(keyword, f"/{keyword}")]

    def test_a_count_of_one_schema_object_is_not_another_s(self):
        text = {"contains": {"type": "string"}}
        schema = {"allOf": [{**text, "maxContains": 2}, {**text, "maxContains": 1}]}
        failed = Compiler(schema).keywords_failed(["a", "b"], ())
        assert failed == [("maxContains", "/allOf/1/maxContains")]

    def test_two_schemas_asking_one_count_or_one_name_hold_one_predicate(self):
        # One test of equal sets is one callable while a schema holds it, however many schemas
        # compile between, so each is proved below the other; another count is another test.
        names = {"propertyNames": {"not": {"pattern": "a"}}}
        for schema in ({"contains": _INT, "minContains": 2}, names):
            kept = compile_schema(schema)
            for count in range(3, 600):
                compile_schema({"contains": _INT, "minContains": count})
            titled = compile_schema({**schema, "title": "t", "$defs": {"unread": {}}})
            assert kept.relation_to(titled) == titled.relation_to(kept) == "subset"
        more = compile_schema({"contains": _INT, "minContains": 3})
        two = compile_schema({"contains": _INT, "minContains": 2})
        assert two.relation_to(more) != "subset"
        # Three are two and one more, which no set here says.
        assert more.relation_to(two) == "undecided"
        other = compile_schema({"propertyNames": {"not": {"pattern": "b"}}})
        assert compile_schema(names).relation_to(other) == "undecided"
        # The tests no schema holds are let go: `typing` keeps a hundred or so of them a while.
        gc.collect()
        assert len(schema_module._SHARED) < 300


class TestAPartInsideAFixpoint:
    """Two parts a fixpoint leaves open are one predicate where all they are read from is equal."""

    @staticmethod
    def counted(leaf: object, count: int = 2, tree: str = "#/$defs/tree") -> dict[str, Any]:
        """Return the arrays holding ``count`` elements that are a tree or a ``leaf``."""
        return {"contains": {"anyOf": [{"$ref": tree}, leaf]}, "minContains": count}

    def tree(self, leaf: object, **defs: Any) -> dict[str, Any]:
        """Return the objects whose ``k`` is `counted` of such an object and a ``leaf``.

        The predicate counting them stands inside the fixpoint, which its set leaves open.
        """
        fields = {"k": self.counted({"$ref": "#/$defs/leaf"})}
        defs = {"tree": {"type": "object", "properties": fields}, "leaf": leaf, **defs}
        return {"$ref": "#/$defs/tree", "$defs": defs}

    @staticmethod
    def one_set(left: Validator[Any], right: Validator[Any]) -> bool:
        """Return whether the two are one set, as `==` and each relation say alike."""
        equal = left == right
        assert (left.relation_to(right) == "subset") is equal
        assert (right.relation_to(left) == "subset") is equal
        return equal

    def apart(self, one: Validator[Any], other: Validator[Any], leaf: object) -> None:
        """Hold ``leaf``, a leaf of ``other`` alone, to be one there while ``one`` is held.

        Two lists of three elements each: no set beside the predicate settles either.
        """
        value = {"k": [leaf, {"k": [leaf, leaf, None]}, None]}
        assert not one.is_valid(value)
        assert other.is_valid(value)
        assert not self.one_set(one, other)

    def test_a_schema_is_below_its_second_compile(self):
        assert self.one_set(*(compile_schema(self.tree({"const": 1})) for _ in range(2)))

    def test_what_no_reference_of_the_part_reaches_is_read_by_none(self):
        # An edit elsewhere leaves the part as it was, and so does the order of its keys.
        kept = compile_schema(self.tree({"const": 1, "title": "t"}))
        edited = self.tree({"title": "t", "const": 1}, unread={})
        edited["$defs"]["tree"]["properties"]["u"] = {"maxLength": 1}
        narrower = compile_schema({**edited, "properties": {"v": False}})
        assert narrower.relation_to(compile_schema(edited)) == "subset"
        assert self.one_set(kept, compile_schema(self.tree({"title": "t", "const": 1}, unread={})))

    def test_the_parts_of_a_schema_past_the_limit_are_found_the_same_way(self):
        # A definition checked by its own set, and a `oneOf` counted, inside the fixpoint.
        one = {"oneOf": [{"type": "array", "items": {"$ref": "#"}}, {"maxItems": 1}]}
        roots = [{"properties": {"a": {"$ref": "#/$defs/d"}}, "$defs": {"d": one}} for _ in "12"]
        sets = [Compiler(root, by_predicate=True).compile(root) for root in roots]
        assert self.one_set(*sets)
        for s in sets:
            assert s.is_valid({"a": [1, 2]})
            assert not any(s.is_valid({"a": v}) for v in ([], [1, {"a": []}]))

    @pytest.mark.parametrize(
        ("leaf", "held"),
        # Python finds 1 and True equal, and JSON does not.
        [({"const": True}, True), ({"const": "1"}, "1"), ({"$ref": "#/$defs/leaf2"}, 2)],
    )
    def test_another_leaf_is_another_set(self, leaf, held):
        leaves = ({"const": 1}, leaf)
        roots = [self.tree({"$ref": "#/$defs/by"}, by=by, leaf2={"const": 2}) for by in leaves]
        self.apart(*map(compile_schema, roots), held)

    def test_two_references_that_trade_targets_are_another_set(self):
        # Each document holds the same schemas under the same names, the other way round.
        pair = {"type": "array", "prefixItems": [{"$ref": f"#/$defs/{n}"} for n in "ab"]}
        sets = [self.tree(pair, a=a, b=b) for a, b in ((_INT, _STR), (_STR, _INT))]
        self.apart(*map(compile_schema, sets), ["x", 1])

    def test_the_documents_beside_the_root_are_read(self):
        root = self.tree({"$ref": "http://e/x"})
        kept, other = (compile_schema(root, documents={"http://e/x": x}) for x in (_INT, _STR))
        self.apart(kept, other, "x")
        beside = {"http://e/x": _INT, "http://e/unread": _STR}
        assert self.one_set(kept, compile_schema(root, documents=beside))

    def test_the_base_a_target_stands_under_is_read(self):
        # Both documents name `x` from both bases, and `leaf` from one: the base is the difference.
        fields = {n: {"$id": f"http://{n}/", "$ref": "x"} for n in "ab"}
        documents = {"http://a/x": _INT, "http://b/x": _STR}
        sets = []
        for base in "ab":
            root = self.tree({"$ref": "#/$defs/at/in"}, at={"$id": f"http://{base}/"})
            root["$defs"]["at"]["in"] = {"$ref": "x"}
            root["$defs"]["tree"]["properties"] |= fields
            sets.append(compile_schema(root, documents=documents))
        self.apart(*sets, "x")

    def test_the_formats_that_assert_are_read(self):
        root = self.tree({"format": "uint8", "type": "integer"})
        self.apart(compile_schema(root, assert_format=True), compile_schema(root), 256)

    def test_two_parts_of_one_document_are_told_apart(self):
        # Each field's part reaches the same schemas: by its count, by its own text, and by the
        # base it stands under, each alone the difference.
        counted = functools.partial(self.counted, tree="http://r/")
        fields: dict[str, Any] = {"two": counted(_INT), "three": counted(_INT, 3)}
        fields |= {"text": counted(_STR)}
        fields |= {n: {"$id": f"http://{n}/", **counted({"$ref": "x"})} for n in ("int", "str")}
        root = {"$id": "http://r/", "type": "object", "properties": fields}
        s = compile_schema(root, documents={"http://int/x": _INT, "http://str/x": _STR})
        lists = [[1, 1, None], ["a", "a", None], [1, 1, 1, None]]
        for name, held in (
            ("two", [True, False, True]),
            ("three", [False, False, True]),
            ("text", [False, True, False]),
            ("int", [True, False, True]),
            ("str", [False, True, False]),
        ):
            assert [s.is_valid({"text": [{name: v}, "a", None]}) for v in lists] == held

    def test_a_part_whose_source_is_not_told_is_a_predicate_of_its_own(self):
        # An annotation no JSON text writes, in the part or under a reference from it, a
        # registered keyword, and a name the dynamic scope binds.
        keyed = self.tree({"const": 1, "default": {1: "a key no JSON object has"}})
        held = self.tree({"const": 1, "default": {1}})
        own = self.tree({})
        own["$defs"]["tree"]["properties"]["k"] = self.counted({"const": 1, "default": {1}})
        scoped: dict[str, Any] = {"$dynamicAnchor": "x"}
        scoped["properties"] = {"k": {"contains": {"$dynamicRef": "#x"}, "minContains": 2}}
        scoped["$defs"] = {"other": {"$id": "http://e/o", "$dynamicAnchor": "x"}}
        keywords = {"x-one": Keyword("number", lambda number, _: number == 1)}
        for root, registered in (
            *((root, {}) for root in (keyed, held, own, scoped)),
            (self.tree({"const": 1}), keywords),
        ):
            sets = [Compiler(root, keywords=registered).compile(root) for _ in range(2)]
            assert not self.one_set(*sets)


class TestASchemaBesideItsNot:
    """A set and its complement are every value together and share none, past a predicate too."""

    OPAQUE: ClassVar[list[dict[str, Any]]] = [
        _UNIQUE,
        {"type": "object", "propertyNames": {"not": {"pattern": "a"}}},
        {"contains": _INT, "minContains": 2},
        {"items": {"$ref": "#/$defs/d"}},
    ]
    DEFS: ClassVar[dict[str, Any]] = {"d": _UNIQUE}

    @pytest.mark.parametrize("schema", OPAQUE)
    @pytest.mark.parametrize(
        "beside",
        [
            {},
            {"title": "t", "$comment": "c"},
            dict.fromkeys(ANNOTATIONS - {"format", "$defs", "definitions"}, "x")
            | {"$defs": {}, "definitions": {}},
        ],
        ids=["alone", "two annotations", "every annotation"],
    )
    def test_their_union_is_every_value_and_their_meet_none(self, schema, beside):
        negated = {"not": schema, **beside}
        for branches in ([schema, negated], [negated, schema], [_STR, negated, _INT, schema]):
            every = compile_schema({"anyOf": branches, "$defs": self.DEFS})
            none = compile_schema({"allOf": branches, "$defs": self.DEFS})
            assert every == JSON
            assert none == nothing
            assert every.relation_to(compile_schema(True)) == "subset"
            assert compile_schema(True).relation_to(every) == "subset"

    @pytest.mark.parametrize(
        ("schema", "other"),
        [
            (_UNIQUE_LIST, {"not": _UNIQUE_LIST, "type": "array"}),
            (_UNIQUE_LIST, {"not": _UNIQUE_LIST, "format": "email"}),
            (_UNIQUE, {"not": {**_UNIQUE, "minItems": 1}}),
            (_UNIQUE, {"not": {"uniqueItems": False}}),
            (_UNIQUE, _UNIQUE),
            # Python has one equal to `True`, and JSON does not.
            ({"const": 1}, {"not": {"const": True}}),
        ],
    )
    def test_another_schema_is_no_complement(self, schema, other):
        parts = [compile_schema(s, assert_format=True) for s in (schema, other)]
        either = compile_schema({"anyOf": [schema, other]}, assert_format=True)
        both = compile_schema({"allOf": [schema, other]}, assert_format=True)
        for value in ([], [1, 1], [1, 2], "a", "a@b.c", None, 1, True):
            held = [s.is_valid(value) for s in parts]
            assert either.is_valid(value) == any(held), value
            assert both.is_valid(value) == all(held), value

    def test_a_registered_keyword_is_left_to_the_relation(self):
        # Its check is the caller's, which may answer one value two ways.
        keywords = {"x-odd": Keyword("number", lambda number, _: number % 2 == 1)}
        branches = [{"x-odd": True}, {"not": {"x-odd": True}}]
        every = compile_schema({"anyOf": branches}, keywords=keywords)
        none = compile_schema({"allOf": branches}, keywords=keywords)
        assert compile_schema(True).relation_to(every) == "undecided"
        assert none.relation_to(compile_schema(False)) == "undecided"
        assert all(every.is_valid(v) for v in (1, 2, "a"))

    def test_a_branch_no_schema_may_hold_is_refused_beside_its_not(self):
        missing = {"$ref": "#/$defs/none"}
        for keyword in ("anyOf", "allOf"):
            with pytest.raises(Unsupported, match="none"):
                compile_schema({keyword: [missing, {"not": missing}]})


class TestKeywordsOfAnOlderDraft:
    """``dependencies`` and ``additionalItems`` in a schema declaring no older draft."""

    @pytest.mark.parametrize(
        "draft", [{}, {"$schema": "https://json-schema.org/draft/2019-09/schema"}]
    )
    def test_dependencies_assert_what_the_two_keywords_it_was_split_into_do(self, draft):
        names, schema = {"a": ["b", "b?"], "": []}, {"c": {"maxProperties": 2}, "d": False}
        old = compile_schema({**draft, "dependencies": {**names, **schema}})
        new = compile_schema({"dependentRequired": names, "dependentSchemas": schema})
        assert old.relation_to(new) == new.relation_to(old) == "subset"
        for value in ({"a": 1, "b": 1, "b?": 1}, {"": 1}, 3):
            assert old.is_valid(value)
        for refused in ({"a": 1, "b": 1}, {"c": 1, "x": 1, "y": 1}, {"d": 1}):
            assert not old.is_valid(refused)

    def test_dependencies_beside_the_two_keywords_are_met_with_them(self):
        both = compile_schema(
            {
                "dependentRequired": {"a": ["b"]},
                "dependentSchemas": {"a": {"maxProperties": 2}},
                "dependencies": {"a": ["c"], "b": True},
            }
        )
        assert both.is_valid({"b": 1})
        for refused in ({"a": 1, "b": 1}, {"a": 1, "c": 1}, {"a": 1, "b": 1, "c": 1}):
            assert not both.is_valid(refused)

    def test_a_subschema_of_dependencies_is_walked_as_one(self):
        # A pointer names it, a reference in it is read, and a property it names is one.
        schema = {
            "dependencies": {"a": {"properties": {"b": {"$ref": "#/$defs/i"}}}, "c": ["d"]},
            "properties": {"x": {"$ref": "#/dependencies/a/properties/b"}},
            "$defs": {"i": {"type": "integer"}},
        }
        s = compile_schema(schema)
        assert s.is_valid({"a": 1, "b": 2, "x": 3})
        assert not s.is_valid({"a": 1, "b": "2"})
        assert not s.is_valid({"x": "3"})
        assert Compiler(schema).keywords_failed({"a": 1, "b": "2"}, ("b",)) == [
            ("type", "/dependencies/a/properties/b/$ref/type")
        ]

    def test_a_failure_of_one_keyword_is_not_named_by_the_other(self):
        asking = Compiler({"dependentRequired": {"a": ["b"]}, "dependencies": {"c": ["d"]}})
        assert asking.keywords_failed({"a": 1}, ()) == [("dependentRequired", "/dependentRequired")]
        # `b` is evaluated by the subschema `a` asks for, though that one fails.
        asked = {"required": ["x"], "properties": {"b": True}}
        strict = {"properties": {"a": True}, "unevaluatedProperties": False}
        compiler = Compiler({**strict, "dependencies": {"a": asked}})
        assert compiler.keywords_failed({"a": 1, "b": 1}, ()) == [
            ("required", "/dependencies/a/required")
        ]

    @pytest.mark.parametrize("beside", [{}, {"items": {"type": "integer"}}])
    def test_additional_items_beside_no_prefix_is_an_annotation(self, beside):
        # Every draft ignores it there: it constrains the items past an `items` array.
        s = compile_schema({**beside, "additionalItems": False})
        assert s.is_valid([1, 2])
        assert s.relation_to(compile_schema(beside)) == "subset"


class TestDraft7:
    def test_an_items_array_is_a_prefix_and_additional_items_its_tail(self):
        s = compile_schema(
            {
                "$schema": "http://json-schema.org/draft-07/schema#",
                "items": [{"type": "integer"}],
                "additionalItems": {"type": "string"},
            }
        )
        assert s.is_valid([1, "a", "b"])
        assert not s.is_valid([1, 2])

    def test_dependencies_split_by_kind(self):
        s = compile_schema(
            {
                "$schema": "http://json-schema.org/draft-07/schema#",
                "dependencies": {"a": ["b"], "c": {"required": ["d"]}},
            }
        )
        assert not s.is_valid({"a": 1})
        assert not s.is_valid({"c": 1})
        assert s.is_valid({"a": 1, "b": 2, "c": 3, "d": 4})

    def test_a_ref_overrides_its_siblings(self):
        s = compile_schema(
            {
                "$schema": "http://json-schema.org/draft-07/schema#",
                "definitions": {"i": {"type": "integer"}},
                "properties": {"x": {"$ref": "#/definitions/i", "maximum": 0}},
            }
        )
        assert s.is_valid({"x": 5})

    @pytest.mark.parametrize(
        "around",
        [
            lambda sub: sub,
            lambda sub: {"not": sub},
            lambda sub: {"oneOf": [sub, {"type": "null"}]},
            lambda sub: {"if": sub, "then": False},
            lambda sub: {"contains": sub},
            lambda sub: {"allOf": [sub, {"type": "string"}]},
        ],
    )
    @pytest.mark.parametrize(
        ("sub", "read"),
        [
            ({"$ref": "#/definitions/a", "maximum": 3}, {"$ref": "#/definitions/a"}),
            ({"type": "string", "maxContains": 1}, {"type": "string"}),
            (
                {"items": [{"type": "integer"}], "additionalItems": False, "maxContains": 1},
                {"prefixItems": [{"type": "integer"}], "items": False},
            ),
        ],
    )
    def test_a_keyword_the_draft_ignores_is_dropped_below_an_applicator(self, around, sub, read):
        definitions = {"definitions": {"a": {"type": "string"}}}
        assert upgrade({**definitions, **around(sub)}, 7) == {**definitions, **around(read)}

    def test_a_property_named_like_a_keyword_is_a_name(self):
        s = compile_schema(
            {
                "$schema": "http://json-schema.org/draft-07/schema#",
                "properties": {"items": {"type": "array"}, "dependencies": {"type": "string"}},
            }
        )
        assert s.is_valid({"items": [], "dependencies": "x"})
        assert not s.is_valid({"items": 1})

    def test_a_pointer_into_an_items_array_reaches_its_prefix_entry(self):
        # `upgrade` renames the array `prefixItems`; a reference written for draft 7 still
        # names its entry as `#/items/0`.
        s = compile_schema(
            {
                "$schema": "http://json-schema.org/draft-07/schema#",
                "items": [{"type": "string"}, {"properties": {"a": {"$ref": "#/items/0"}}}],
            }
        )
        assert s.is_valid(["x", {"a": "y"}])
        assert not s.is_valid(["x", {"a": 1}])

    @pytest.mark.parametrize(
        ("keywords", "value"),
        [
            ({"contains": {"const": 1}, "minContains": 2}, [1]),
            ({"prefixItems": [{"type": "string"}]}, [1]),
            ({"dependentRequired": {"a": ["b"]}}, {"a": 1}),
            ({"dependentSchemas": {"a": False}}, {"a": 1}),
        ],
    )
    def test_a_keyword_a_later_draft_added_asserts_nothing(self, keywords, value):
        schema = {"$schema": "http://json-schema.org/draft-07/schema#", **keywords}
        assert compile_schema(schema).is_valid(value)

    def test_a_ref_keeps_the_defs_beside_it(self):
        s = compile_schema(
            {
                "$schema": "http://json-schema.org/draft-07/schema#",
                "$defs": {"i": {"type": "integer"}},
                "$ref": "#/$defs/i",
            }
        )
        assert s.is_valid(1)
        assert not s.is_valid("a")


class TestOlderDrafts:
    D4 = "http://json-schema.org/draft-04/schema#"
    D6 = "http://json-schema.org/draft-06/schema#"

    def test_draft_04_exclusive_flags_move_onto_their_bound(self):
        s = compile_schema({"$schema": self.D4, "minimum": 1, "exclusiveMinimum": True})
        assert not s.is_valid(1)
        assert s.is_valid(2)
        assert compile_schema(
            {"$schema": self.D4, "maximum": 1, "exclusiveMaximum": False}
        ).is_valid(1)

    def test_draft_04_names_its_root_id_without_a_dollar(self):
        assert compile_schema(
            {"$schema": self.D4, "id": "http://x.example/s", "type": "string"}
        ).is_valid("a")

    @pytest.mark.parametrize(
        ("draft", "keywords", "value"),
        [
            (D4, {"const": 1}, 2),
            (D4, {"contains": {"const": 1}}, [2]),
            (D4, {"propertyNames": {"maxLength": 1}}, {"long": 1}),
            (D6, {"if": {"const": 1}, "then": False}, 1),
        ],
    )
    def test_a_keyword_the_draft_does_not_know_asserts_nothing(self, draft, keywords, value):
        assert compile_schema({"$schema": draft, **keywords}).is_valid(value)


class TestRecursiveReferences:
    D2019 = "https://json-schema.org/draft/2019-09/schema"

    def _tree(self, uri, leaf):
        return {
            "$schema": self.D2019,
            "$id": uri,
            "$recursiveAnchor": True,
            "anyOf": [leaf, {"type": "object", "additionalProperties": {"$recursiveRef": "#"}}],
        }

    def test_upgrade_keeps_every_keyword_beside_the_ones_it_rewrites_in_their_place(self):
        schema = {
            "$schema": _DRAFTS["7"],
            "type": "array",
            "$id": "http://e/x",
            "additionalItems": False,
            "items": [_STR],
            "dependencies": {"a": ["b"]},
            "title": "t",
        }
        upgraded = upgrade(schema, 7)
        assert isinstance(upgraded, dict)
        assert list(upgraded.items()) == [
            ("$schema", "https://json-schema.org/draft/2020-12/schema"),
            ("type", "array"),
            ("$id", "http://e/x"),
            ("prefixItems", [_STR]),
            ("items", False),
            ("dependentRequired", {"a": ["b"]}),
            ("title", "t"),
        ]
        alone = upgrade({"$schema": _DRAFTS["7"], "additionalItems": False, "maxItems": 3}, 7)
        assert alone == {"$schema": "https://json-schema.org/draft/2020-12/schema", "maxItems": 3}

    def test_upgrade_rewrites_only_the_keywords_a_draft_changed_or_that_hold_subschemas(
        self, monkeypatch
    ):
        # A keyword holding a value whose meaning no draft changed is copied where it stands,
        # and only the others are written anew, each once.
        rewritten: list[str] = []
        rewrite = schema_module._rewrite

        def counted(out, schema, key, value, draft):
            rewritten.append(key)
            rewrite(out, schema, key, value, draft)

        monkeypatch.setattr(schema_module, "_rewrite", counted)
        leaf = {"type": "string", "minLength": 1, "title": "s", "enum": [{"items": [1]}]}
        schema = {"type": "object", "description": "d", "properties": {"a": leaf}, "default": {}}
        assert upgrade(schema, 7) == schema
        assert rewritten == ["properties"]

    def test_upgrade_writes_the_recursion_as_a_dynamic_anchor_with_no_name(self):
        schema = {"$schema": self.D2019, "$recursiveAnchor": True, "items": {"$recursiveRef": "#"}}
        upgraded = upgrade(schema, 2019)
        assert upgraded == {
            "$schema": "https://json-schema.org/draft/2020-12/schema",
            "$dynamicAnchor": "",
            "items": {"$dynamicRef": "#"},
        }
        # The empty name is no draft 2020-12 anchor, but where `upgrade` writes it.
        with pytest.raises(Unsupported, match="dynamicAnchor"):
            compile_schema(json.loads(json.dumps(upgraded)))

    def test_a_recursive_ref_reaches_the_outermost_anchored_resource(self):
        outer = self._tree("http://example.com/outer.json", _STR)
        outer["$defs"] = {"inner": self._tree("inner.json", _INT)}
        outer["anyOf"] = [_STR, {"$ref": "inner.json"}]
        s = compile_schema(outer)
        assert s.is_valid({"a": {"b": "c"}})
        assert s.is_valid({"a": {"b": 1}})
        assert not s.is_valid({"a": {"b": None}})

    def test_a_recursive_ref_reaches_past_a_resource_without_the_anchor(self):
        # Draft 2019-09 reads the outermost schema in scope setting the anchor (section
        # 8.2.4.2.2); the `jsonschema` package stops at the first resource without it.
        between = {"$schema": self.D2019, "$id": "http://example.com/b", "$ref": "c"}
        outer = self._tree("http://example.com/a", _STR)
        outer["anyOf"] = [_STR, {"$ref": "b"}]
        inner = self._tree("http://example.com/c", _INT)
        documents = {"http://example.com/b": between, "http://example.com/c": inner}
        s = compile_schema(outer, documents=documents)
        assert s.is_valid({"a": "s"})
        assert not s.is_valid({"a": None})

    def test_a_recursive_ref_reads_the_scope_across_supplied_documents(self):
        tree = {
            "$schema": self.D2019,
            "$id": "http://example.com/tree",
            "$recursiveAnchor": True,
            "type": "object",
            "properties": {"data": True, "children": {"items": {"$recursiveRef": "#"}}},
        }
        strict = {
            "$schema": self.D2019,
            "$id": "http://example.com/strict",
            "$recursiveAnchor": True,
            "$ref": "tree",
            "unevaluatedProperties": False,
        }
        s = compile_schema(strict, documents={"http://example.com/tree": tree})
        assert s.is_valid({"children": [{"data": 1}]})
        assert not s.is_valid({"children": [{"daat": 1}]})

    def test_a_dynamic_reference_naming_no_fragment_reads_no_recursive_anchor(self):
        # Inside a scope a 2019-09 resource anchored, a `$dynamicRef` to an anchored root
        # names no anchor, the empty one included: it is the `$ref` it resolves as.
        tree = {
            "$schema": self.D2019,
            "$id": "http://example.com/tree",
            "$recursiveAnchor": True,
            "type": "object",
        }
        named = {
            "$schema": "https://json-schema.org/draft/2020-12/schema",
            "$id": "http://example.com/named",
            "$dynamicRef": "http://example.com/tree",
        }
        outer = {
            "$schema": self.D2019,
            "$id": "http://example.com/outer",
            "$recursiveAnchor": True,
            "properties": {"t": {"$ref": "named"}},
            "additionalProperties": False,
        }
        documents = {"http://example.com/tree": tree, "http://example.com/named": named}
        s = compile_schema(outer, documents=documents)
        assert s.is_valid({"t": {"other": 1}})
        assert not s.is_valid({"t": 1})

    def test_a_recursive_anchor_starting_no_resource_is_refused(self):
        schema = {"$schema": self.D2019, "properties": {"a": {"$recursiveAnchor": True}}}
        with pytest.raises(Unsupported, match="starts no resource"):
            compile_schema({**schema, "$recursiveAnchor": True})
        unset = {"$schema": self.D2019, "properties": {"a": {"$recursiveAnchor": False}}}
        assert compile_schema(unset).is_valid({"a": 1})


def test_an_unknown_keyword_is_an_annotation():
    s = compile_schema({"type": "string", "x-label": "id", "nullable": True})
    assert s.is_valid("a")
    assert not s.is_valid(None)


def test_a_nullable_number_keeps_its_non_integral_part():
    # The non-integral numbers inside `null | number` hold 0.5, met with the universe or not.
    nullable = compile_schema({"anyOf": [{"type": "null"}, {"type": "number"}]})
    number, integer = compile_schema({"type": "number"}), compile_schema({"type": "integer"})
    meet = intersection(number, complement(integer), nullable)
    assert meet.is_valid(0.5)
    assert not meet.is_empty()
    assert not intersection(meet, JSON).is_empty()


_HEADERS = {
    "type": "object",
    "patternProperties": {"^x-": {"type": "string"}},
    "additionalProperties": False,
}


def _nested_one_of(depth):
    schema = {"type": "integer"}
    for i in range(depth):
        branches = [{"minimum": i}, {"maximum": i + 3}, {"multipleOf": 2}, schema]
        schema = {"oneOf": branches}
    return schema


_DEFINED = {
    "$defs": {"word": {"type": "string", "maxLength": 3}, "pair": {"type": "array"}},
    "properties": {"a": {"$ref": "#/$defs/word"}, "b": {"$ref": "#/$defs/word"}},
    "oneOf": [{"required": ["a"]}, {"required": ["b"]}, {"$ref": "#/$defs/pair"}],
}


def _patterned(depth: int, leaf: int = 0) -> dict[str, Any]:
    """Return objects ``depth`` deep whose four patterns have each a value schema of its own.

    One key may match any two of them, so the keys split into sixteen cells a level.
    """
    if depth == 0:
        return {"type": "string", "maxLength": leaf}
    patterns = {c: _patterned(depth - 1, 4 * leaf + i) for i, c in enumerate("abcd")}
    return {"type": "object", "patternProperties": patterns, "additionalProperties": False}


class TestPastTheLimit:
    @pytest.mark.parametrize(
        ("schema", "options", "admitted", "refused"),
        [
            (
                # Past the limit by clauses, `t`'s patterns are predicates, and `b`'s
                # reaches `t` again, so it is compiled again at membership.
                {
                    "$defs": {
                        "t": {
                            "type": "object",
                            "patternProperties": {"a": _patterned(3), "b": {"$ref": "#/$defs/t"}},
                        }
                    },
                    "$ref": "#/$defs/t",
                },
                (False, False),
                [{"b": {}}, {"b": {"b": {}}}],
                [{"b": 1}],
            ),
            (
                # Past it by both, `t`'s `oneOf` is counted, and its second branch reaches `t`.
                {
                    "$defs": {
                        "t": {
                            "oneOf": [
                                _nested_one_of(6),
                                {"type": "object", "properties": {"next": {"$ref": "#/$defs/t"}}},
                            ]
                        }
                    },
                    "$ref": "#/$defs/t",
                },
                (False, True),
                [{}, {"next": {}}, {"next": {"next": {}}}],
                [{"next": "s"}],
            ),
        ],
        ids=["by clauses", "exactly"],
    )
    def test_a_set_compiled_again_at_membership_is_read_the_way_its_compiler_reads(
        self, schema, options, admitted, refused
    ):
        # Read the default way, each set compiled again is past valgebra's limit.
        compiler, s = compile_with_fallbacks(schema, schema)
        assert (compiler.by_clauses, compiler.by_predicate) == options
        assert [s.is_valid(v) for v in admitted] == [True] * len(admitted)
        assert [s.is_valid(v) for v in refused] == [False] * len(refused)

    def test_a_one_of_past_the_limit_is_counted_at_membership(self):
        import jsonschema  # noqa: PLC0415 - the second implementation, a test dependency

        schema = _nested_one_of(6)
        with pytest.raises(Unsupported, match="valgebra refuses"):
            Compiler(schema, by_clauses=False).compile(schema)
        compiled = compile_schema(schema)
        reference = jsonschema.Draft202012Validator(schema)
        values = [*range(-4, 12), 2.5, "a", None]
        assert [compiled.is_valid(v) for v in values] == [reference.is_valid(v) for v in values]

    @pytest.mark.parametrize(
        ("schema", "opaque"), [(_nested_one_of(3), {"oneOf"}), (_DEFINED, {"oneOf", "$ref"})]
    )
    def test_the_predicate_reading_admits_what_the_exact_one_does(self, schema, opaque):
        exact = Compiler(schema).compile(schema)
        counted = Compiler(schema, by_predicate=True)
        compiled = counted.compile(schema)
        values = [*range(-2, 8), 1.5, "ab", "abcd", [], [1], {}, {"a": "x"}, {"b": 1}, None]
        values += [{"a": "x", "b": "y"}, {"a": "toolong"}]
        assert [compiled.is_valid(v) for v in values] == [exact.is_valid(v) for v in values]
        assert counted.opaque == opaque

    def test_each_fallback_is_read_in_turn_with_every_option_the_caller_gives(self):
        # Inside the limit, a schema is read the first way.
        compiler, _ = compile_with_fallbacks(_patterned(1), _patterned(1))
        assert (compiler.by_clauses, compiler.by_predicate) == (True, False)
        # Past the limit by clauses alone, a schema is read with its keys by predicate.
        deep = _patterned(3)
        compiler, _ = compile_with_fallbacks(deep, deep)
        assert (compiler.by_clauses, compiler.by_predicate) == (False, False)
        # Past it by both, the last reading keeps the caller's documents, keywords and formats.
        root = {
            "anyOf": [_nested_one_of(6), {"type": "string", "format": "date"}],
            "$ref": "https://example.com/short",
            "x-new": True,
        }
        documents = {"https://example.com/short": {"maxLength": 10}}
        keywords = {"x-new": Keyword("string", lambda text, _: not text.startswith("1"))}
        compiler, s = compile_with_fallbacks(
            root, root, assert_format=True, documents=documents, keywords=keywords
        )
        assert (compiler.by_clauses, compiler.by_predicate) == (False, True)
        assert s.is_valid("2020-01-01")
        assert [s.is_valid(v) for v in ("2020-01-xx", "1999-01-01")] == [False, False]

    def test_the_first_way_is_the_first_fallbacks_lists(self, monkeypatch):
        """The first way reads a schema as the first row of `_FALLBACKS` says, which is not read
        from a compiler's defaults: a first row other than them is the first way read."""
        first = {"by_clauses": False, "by_predicate": True}
        monkeypatch.setattr(schema_module, "_FALLBACKS", (first,))
        compiler, s = compile_with_fallbacks({"type": "string"}, {"type": "string"})
        assert (compiler.by_clauses, compiler.by_predicate) == (False, True)
        assert s.is_valid("a")

    def test_each_fallback_reads_the_root_and_its_references_once(self, monkeypatch):
        """Each reading after the first keeps what the one before it read of the document: the
        root's nesting is checked once, a node's references listed once, and the targets that name
        others walked once, over all three."""
        counts = {"_check_nesting": 0, "_references": 0, "_read_cycles": 0}
        references, read_cycles = schema_module._references, Compiler._read_cycles
        check_nesting = schema_module._check_nesting

        def checked(*args):
            counts["_check_nesting"] += 1
            return check_nesting(*args)

        def listed(*args):
            counts["_references"] += 1
            return references(*args)

        def walked(self, *args):
            counts["_read_cycles"] += 1
            return read_cycles(self, *args)

        monkeypatch.setattr(schema_module, "_check_nesting", checked)
        monkeypatch.setattr(schema_module, "_references", listed)
        monkeypatch.setattr(Compiler, "_read_cycles", walked)
        node = {"type": "object", "properties": {"next": {"$ref": "#/$defs/link"}}}
        link = {"type": "object", "properties": {"back": {"$ref": "#/$defs/node"}}}
        # A key narrowed by a pattern reads `by_clauses`, so each of the three ways compiles.
        keyed = {"patternProperties": {"^a": {"type": "string"}}}
        root = {
            "$defs": {"node": node, "link": link, "leaf": {"type": "string"}},
            "allOf": [{"$ref": "#/$defs/node"}, {"$ref": "#/$defs/leaf"}, keyed, _nested_one_of(6)],
        }
        compiler, s = compile_with_fallbacks(root, root)
        assert (compiler.by_clauses, compiler.by_predicate) == (False, True)
        assert counts == {"_check_nesting": 1, "_references": 3, "_read_cycles": 1}
        leaf = root["$defs"]["leaf"]
        told = {(id(node), ""): True, (id(link), ""): True, (id(leaf), ""): False}
        assert compiler._recursive == told
        assert not s.is_valid({"next": 1})

    def test_a_way_the_refused_compile_cannot_tell_apart_is_passed_over(self, monkeypatch):
        """A compile refused past the limit that never read ``by_clauses`` compiles as it did
        with it off, so that way is passed over; one that read it is read that way."""
        ways = []
        compile_ = Compiler.compile

        def compiled(self, schema, *among):
            if schema is root:
                ways.append((self._by_clauses, self.by_predicate))
            return compile_(self, schema, *among)

        monkeypatch.setattr(Compiler, "compile", compiled)
        keyed = {"type": "object", "patternProperties": {"^a": {"type": "string"}}}
        for root, read in [
            (_nested_one_of(6), [(True, False), (False, True)]),
            ({"allOf": [keyed, _nested_one_of(6)]}, [(True, False), (False, False), (False, True)]),
        ]:
            ways.clear()
            compiler, _ = compile_with_fallbacks(root, root)
            assert ways == read
            assert (compiler._by_clauses, compiler.by_predicate) == (False, True)

    def test_a_compile_reads_by_clauses_only_where_it_chooses_the_reading(self):
        five = {"patternProperties": {f"^{c}": {"maxLength": n} for n, c in enumerate("abcde")}}
        for schema, read in [
            ({"patternProperties": {"^a": {"type": "string"}}}, True),
            (five, True),
            ({"propertyNames": {"enum": ["a", "b"]}}, True),
            ({"propertyNames": {"maxLength": 3}}, True),
            ({"propertyNames": {"format": "email"}}, True),
            ({"propertyNames": {"not": {"maxLength": 3}}}, False),
            ({"type": "string", "minLength": 2}, False),
        ]:
            compiler = Compiler(schema)
            assert not compiler.by_clauses_read
            compiler.compile(schema)
            assert bool(compiler.by_clauses_read) is read

    #: Definitions each reading compiles alike or apart: `plain` and `uses` read neither flag but
    #: for a reference, `keyed` splits its keys by a pattern, and `around` names it.
    _MIXED: ClassVar[dict[str, Any]] = {
        "$defs": {
            "plain": {"type": "object", "properties": {"a": {"uniqueItems": True}}},
            "uses": {"type": "array", "items": {"$ref": "#/$defs/plain"}},
            "keyed": {"type": "object", "patternProperties": {"^a": _STR, "b": _INT}},
            "around": {"anyOf": [{"$ref": "#/$defs/keyed"}, {"type": "null"}]},
            "pick": {"oneOf": [{"type": "string"}, {"maxLength": 2}]},
            "tree": {"type": "object", "properties": {"kids": {"items": {"$ref": "#/$defs/tree"}}}},
        },
        "type": "object",
        "x-note": 1,
        "properties": {
            name: {"$ref": f"#/$defs/{name}"}
            for name in ("plain", "uses", "keyed", "around", "pick", "tree")
        },
    }

    def test_a_reading_takes_over_each_set_it_would_build_alike(self, monkeypatch):
        compiled: list[str] = []
        names = {id(node): name for name, node in self._MIXED["$defs"].items()}
        compile_at = Compiler._compile_at

        def counted(self: Compiler, schema: object, base: str) -> Validator[Any]:
            compiled.append(names[id(schema)])
            return compile_at(self, schema, base)

        first = Compiler(self._MIXED)
        first.compile(self._MIXED)
        monkeypatch.setattr(Compiler, "_compile_at", counted)
        second = first.replace(by_clauses=False, by_predicate=False)
        second.compile(self._MIXED)
        assert compiled == ["keyed", "around"]
        # A reference is a predicate there, over the set itself where that set holds none.
        compiled.clear()
        third = second.replace(by_clauses=False, by_predicate=True)
        third.compile(self._MIXED)
        assert compiled == ["uses", "keyed", "around", "pick", "tree"]

    @pytest.mark.parametrize(
        "options",
        [
            {"by_clauses": True, "by_predicate": False},
            {"by_clauses": False, "by_predicate": False},
            {"by_clauses": False, "by_predicate": True},
        ],
    )
    def test_a_reading_handed_sets_is_the_one_read_anew(self, options):
        rng = random.Random(7)
        names = list(self._MIXED["$defs"])
        values = [
            {},
            {"a": [1, 1]},
            {"a": "s"},
            {"ab": 1},
            {"kids": [{"kids": 1}]},
            None,
            "ab",
            "abc",
        ]
        for _ in range(40):
            used = rng.sample(names, rng.randint(1, 4))
            root = {
                "$defs": self._MIXED["$defs"],
                "properties": {name: {"$ref": f"#/$defs/{name}"} for name in used},
                "additionalProperties": {"$ref": f"#/$defs/{rng.choice(names)}"},
                "x-note": 1,
            }
            first = Compiler(root)
            first.compile(root)
            again, anew = first.replace(**options), Compiler(root, **options)
            assert again._exact is first._exact
            s, fresh = again.compile(root), anew.compile(root)
            assert again.opaque == anew.opaque
            assert again.patterns == anew.patterns
            assert again.compiled == anew.compiled
            if not options["by_predicate"]:
                assert s == fresh
            for name in (*used, "other"):
                for value in values:
                    assert s.is_valid({name: value}) is fresh.is_valid({name: value})

    def test_a_reference_read_as_a_predicate_holds_json_values_alone(self):
        # The predicate is met with the JSON values, which is what a relation reads of it.
        root = {"$defs": {"t": {"type": "string", "minLength": 1}}, "$ref": "#/$defs/t"}
        first = Compiler(root)
        first.compile(root)
        for compiler in (
            first.replace(by_clauses=False, by_predicate=True),
            Compiler(root, by_clauses=False, by_predicate=True),
        ):
            s = compiler.compile(root)
            assert s.relation_to(JSON) == "subset"
            assert [s.is_valid(v) for v in ("a", "", 1)] == [True, False, False]
            with pytest.raises(ValidationError, match=r"expected a passing \$ref, got 1"):
                s.validate(1)

    def test_a_reference_read_as_a_predicate_is_one_however_its_set_was_built(self):
        # The set a compile before this one built is the set compiled anew, so the two
        # readings test it by one predicate, and each is below the other.
        root = {"$defs": {"t": {"type": "string", "maxLength": 3}}, "$ref": "#/$defs/t"}
        first = Compiler(root)
        first.compile(root)
        kept = first.replace(by_clauses=False, by_predicate=True).compile(root)
        anew = Compiler(root, by_clauses=False, by_predicate=True).compile(root)
        assert kept.relation_to(anew) == "subset"
        assert anew.relation_to(kept) == "subset"

    @pytest.mark.parametrize(("by_clauses", "by_predicate"), [(True, True), (False, False)])
    def test_a_reading_with_more_sets_takes_over_none(self, by_clauses, by_predicate):
        # Read by predicate, a set records what reading it as a set does not.
        root = self._MIXED
        refused = Compiler(root, by_clauses=False, by_predicate=True)
        refused.compile(root)
        again = refused.replace(by_clauses=by_clauses, by_predicate=by_predicate)
        assert again._done == again._alike == again._exact == {}
        anew = Compiler(root, by_clauses=by_clauses, by_predicate=by_predicate)
        again.compile(root)
        anew.compile(root)
        assert again.opaque == anew.opaque

    def test_a_reading_of_a_document_with_a_dynamic_scope_takes_over_no_set(self):
        root = {
            "$id": "http://e/r",
            "$dynamicAnchor": "n",
            "$defs": {
                "s": {
                    "$id": "s",
                    "$dynamicAnchor": "n",
                    "properties": {"in": {"$dynamicRef": "#n"}},
                },
                "t": _STR,
            },
            "properties": {"a": {"$ref": "s"}, "b": {"$ref": "#/$defs/t"}},
            "required": ["b"],
        }
        first = Compiler(root)
        first.compile(root)
        assert first._alike
        again = first.replace(by_clauses=False, by_predicate=False)
        assert again._done == again._alike == again._exact == {}
        s = again.compile(root)
        assert s.is_valid({"b": "x", "a": {"in": {"b": "x"}}})
        assert not s.is_valid({"b": "x", "a": {"in": {}}})

    def test_a_format_annotates_unless_asked_to_assert(self):
        _, s = compile_with_fallbacks({"format": "date"}, {"format": "date"})
        assert s.is_valid("x")


class TestKeys:
    def test_a_key_ending_in_a_question_mark_is_that_key(self):
        # valgebra's record literal reads a trailing `?` as "optional": a required key is
        # met with its presence, and an optional one escaped.
        asked = "in which school did you spend most of your education?"
        survey = compile_schema(
            {
                "type": "object",
                "properties": {asked: {"type": "string"}, "opt?": {"type": "integer"}},
                "required": [asked],
                "additionalProperties": False,
            }
        )
        assert survey.is_valid({asked: "x", "opt?": 1})
        assert not survey.is_valid({})
        assert not survey.is_valid({asked[:-1]: "x"})
        assert not survey.is_valid({asked: "x", "opt": 1})
        assert not survey.is_valid({asked: "x", "opt?": "1"})
        constant = compile_schema({"const": {"a?": 1}})
        assert constant.is_valid({"a?": 1})
        assert not constant.is_valid({"a": 1})
        assert not constant.is_valid({})
        depends = compile_schema({"dependentRequired": {"x": ["y?"]}})
        assert depends.is_valid({"x": 1, "y?": 1})
        assert not depends.is_valid({"x": 1, "y": 1})

    @pytest.mark.parametrize("key", ["a", "", "é", "?", "a?", "a??"])
    def test_a_required_key_is_named_whole_whatever_else_the_object_holds(self, key):
        carried, required = has(key), compile_schema({"type": "object", "required": [key]})
        for held in ({key: 1}, {key: None, "other": 1}, {f"{key}?": 1, key: 2}):
            assert carried.is_valid(held)
            assert required.is_valid(held)
        for lacking in ({}, {"other": 1}, {f"{key}?": 1}, {f"{key}b": 1}, [key], key):
            assert not carried.is_valid(lacking)
            assert not required.is_valid(lacking)
        with pytest.raises(ValidationError) as refused:
            required.validate({"other": 1})
        assert [(e["path"], e["code"]) for e in refused.value.errors] == [((key,), "missing_key")]
        assert required.relation_to(carried) == "subset"
        assert compile_schema({"type": "object"}).relation_to(carried) == "not_subset"

    def test_a_pattern_is_a_clause_a_relation_reads(self):
        headers = compile_schema(_HEADERS)
        strings = compile_schema({"type": "object", "additionalProperties": {"type": "string"}})
        assert headers.is_valid({"x-a": "s"})
        assert not headers.is_valid({"y": "s"})
        assert not headers.is_valid({"x-a": 1})
        assert headers.relation_to(strings) == "subset"
        assert strings.relation_to(headers) == "not_subset"

    @pytest.mark.parametrize(
        ("dropped", "value"),
        [("a", None), ("b", 1), ("xa", "s"), ("c?", None)],
        ids=[
            "a property",
            "a key no pattern matches",
            "a key a pattern matches",
            "a key ending in ?",
        ],
    )
    def test_a_required_key_beside_patterns_takes_the_schema_its_name_gives(self, dropped, value):
        schema = {
            "patternProperties": {"^x": {"type": "integer"}},
            "properties": {"a": {}},
            "required": ["a", "b", "xa", "c?"],
            "additionalProperties": {"type": "string"},
        }
        s = compile_schema(schema)
        held = {"a": 0, "b": "t", "xa": 1, "c?": "t"}
        assert s.is_valid(held)
        changed = {k: v for k, v in held.items() if k != dropped}
        if value is not None:
            changed[dropped] = value
        assert not s.is_valid(changed)

    def test_a_pattern_object_is_decided_inside_the_record_splitting_string_keys_by_it(self):
        # The cells key strings: the keys no pattern matches are the strings outside every
        # pattern, as a caller writes them beside the pattern's own keys.
        starts = Validator(Annotated[str, Regex("a(?s:.*)")])
        split = Validator({starts: str, intersection(str, complement(starts)): JSON})
        written = intersection(JSON, union(complement(OBJECT), split))
        compiled = compile_schema({"patternProperties": {"^a": {"type": "string"}}})
        assert compiled.relation_to(written) == "subset"

    def test_a_key_takes_every_pattern_it_matches(self):
        both = compile_schema(
            {
                "type": "object",
                "patternProperties": {"^a": {"type": "integer"}, "z$": {"minimum": 3}},
            }
        )
        assert both.is_valid({"az": 3})
        assert not both.is_valid({"az": 2}), "the two schemas are a conjunction"
        assert both.is_valid({"a": 2})

    def test_a_schema_past_valgebras_limit_reads_by_predicate(self):
        deep = _patterned(3)
        with pytest.raises(Unsupported, match="valgebra refuses"):
            Compiler(deep).compile(deep)
        compiled = compile_schema(deep)
        assert compiled.is_valid({"a": {"b": {"c": "six..."}}})
        assert not compiled.is_valid({"a": {"b": {"c": "seven.."}}})
        assert not compiled.is_valid({"e": 1})

    def test_patterns_of_one_value_schema_split_the_keys_once(self):
        # Four levels of four patterns, each of one value schema, are past the limit in cells
        # of each pattern's keys and inside it in those of the keys the four match.
        def level(depth):
            value = {"type": "string"} if depth == 0 else level(depth - 1)
            patterns = {f"^{c}": value for c in "abcd"}
            return {"type": "object", "patternProperties": patterns, "additionalProperties": False}

        compiler = Compiler(level(4))
        compiled = compiler.compile(compiler.root)
        assert compiler.opaque == set()
        assert compiled.is_valid({"a": {"b": {"c": {"d": {"a": "s"}}}}})
        assert not compiled.is_valid({"a": {"b": {"c": {"d": {"a": 1}}}}})
        assert not compiled.is_valid({"e": 1})
        merged = compile_schema(
            {"type": "object", "patternProperties": {"^[a-d]": _STR}, "additionalProperties": False}
        )
        assert merged.relation_to(compile_schema(level(0))) == "subset"
        assert compile_schema(level(0)).relation_to(merged) == "subset"

    @pytest.mark.parametrize(
        ("pattern", "opening"),
        [
            ("^a", "a"),
            ("^a$", "a\n"),
            ("^x-", "x-"),
            (r"^x\-y\.z", "x-y.z"),
            (r"^a\$b$", "a$b\n"),
            ("^table ", "table "),
            # A quantifier may leave out the character before it, and `+` may not.
            ("^ab*", "a"),
            ("^ab?c", "a"),
            ("^ab{2}", "a"),
            ("^ab+", "ab"),
            ("^a?", ""),
            # What follows the run may be anything with no bar, or one last group with some.
            (r"^a\d+$", "a"),
            ("^a[bc]", "a"),
            ("^a(b|c)$", "a"),
            ("^a(?:b|c)", "a"),
            ("^ab|c", ""),
            ("^a(b|c)|d", ""),
            ("^a(b|c)*$", ""),
            ("^(a|b)c", ""),
            # No anchor, or no run after it.
            ("a", ""),
            ("^", ""),
            (r"^\d", ""),
            (r"^a\|b", ""),
        ],
    )
    def test_the_text_a_pattern_opens_with_opens_every_key_it_matches(self, pattern, opening):
        assert schema_module._opening(pattern) == opening
        keys = ["", "a", "ab", "abb", "ac", "abc", "a$b", "x-", "x-y.z", "table a", "b", "c", "a1"]
        matched = [key for key in keys if re.search(pattern.replace("$", r"\Z"), key)]
        assert all(f"{key}\n".startswith(opening) for key in matched)

    @pytest.mark.parametrize(
        ("patterns", "apart"),
        [
            (["^a", "^b"], True),
            (["^a$", "^ab$", "^ab-"], True),
            (["^table ", "^tablespace ", "^tab$"], True),
            (["^a", "^ab"], False),
            (["^b", "^a$", "^a"], False),
            (["^a", "b"], False),
            (["^a"], True),
            (["a"], False),
        ],
    )
    def test_patterns_sharing_no_key_are_told_by_their_openings(self, patterns, apart):
        keyed = {"patternProperties": {p: {"maxLength": i} for i, p in enumerate(patterns)}}
        read = schema_module._patterns(Compiler(keyed), keyed)
        assert [part.openings for part in read] == [(schema_module._opening(p),) for p in patterns]
        texts = [text for part in read for text in part.openings]
        assert schema_module._none_opens_another(texts) is apart
        if apart:
            for a, b in itertools.combinations(read, 2):
                assert intersection(a.keys, b.keys).is_empty()

    def test_a_named_key_is_matched_against_the_patterns_whose_opening_it_has(self, monkeypatch):
        seen = []
        match = schema_module._Keyed.match
        monkeypatch.setattr(
            schema_module._Keyed, "match", lambda part, key: seen.append(key) or match(part, key)
        )
        keyed = {
            "patternProperties": {"^x-a$": {"type": "integer"}},
            "properties": {"x-a": {"minimum": 3}, "x-a\n": True, "y": True},
        }
        s = compile_schema(keyed)
        assert seen == ["x-a", "x-a\n", "y"]
        assert [s.is_valid({"x-a": v}) for v in (3, 2, "s")] == [True, False, False]
        assert s.is_valid({"x-a\n": "s", "y": "s"})

    def test_patterns_sharing_no_key_are_a_clause_each_and_one_for_every_other_key(self):
        # Nine patterns split 512 ways where any two may match one key; each of these is a clause
        # over the keys it matches, whatever the others are.
        words = [f"^{word} " for word in ("table", "view", "type", "index", "rule", "role")]
        keyed = {
            "type": "object",
            "patternProperties": {word: {"maxLength": i} for i, word in enumerate(words)},
            "additionalProperties": {"type": "null"},
        }
        starts = [patterns.search(word) for word in words]
        written = {start: compile_schema({"maxLength": i}) for i, start in enumerate(starts)} | {
            intersection(str, *map(complement, starts)): None
        }
        compiler = Compiler(keyed)
        assert compiler.compile(keyed) == Validator(written)
        assert compiler.opaque == set()

    def test_an_empty_clause_is_left_out_of_a_record_split_by_patterns(self):
        # A key under a schema of no value is one the record does not expect.
        s = compile_schema(
            {
                "type": "object",
                "patternProperties": {"^a": False, "^b": {"type": "null"}},
                "additionalProperties": False,
            }
        )
        assert s == Validator({patterns.search("^b"): None})

    def test_two_patterns_of_equal_schemas_are_one_set_of_keys(self):
        keyed = {"patternProperties": {"a": _INT, "b": dict(_INT)}}
        [read] = schema_module._patterns(Compiler(keyed), keyed)
        assert [read.keys.is_valid(key) for key in "abc"] == [True, True, False]

    def test_equal_schemas_of_several_patterns_are_one_set_of_keys(self):
        # The largest schema comes first, and the rest in the order written.
        big = {"type": "object", "properties": {"k": _STR}}
        keyed = {"patternProperties": {"a": _INT, "b": _STR, "c": dict(_INT), "d": big, "e": _INT}}
        read = schema_module._patterns(Compiler(keyed), keyed)
        assert [part.schema for part in read] == [big, _INT, _STR]
        assert [part.openings for part in read] == [("",), ("", "", ""), ("",)]
        assert [read[1].keys.is_valid(key) for key in "abcde"] == [True, False, True, False, True]

    @pytest.mark.parametrize("cells", [0, 4])
    @pytest.mark.parametrize(
        "patterns",
        [
            ["^a", "b$", "c", "^.$", "d|e", "^[a-c]+$"],
            ["^ab", "^b", "^c$", "^cc$", r"^d\?", "^z", "^q(q|z)?"],
        ],
        ids=["sharing keys", "apart"],
    )
    def test_a_key_takes_each_schema_the_keywords_give_it_by_records_and_by_cells(
        self, cells, patterns, monkeypatch
    ):
        # 60 schemas of three to six patterns, beside `properties`, `required` and, in four of
        # five, `additionalProperties`, on 40 objects each against the second implementation;
        # seed 5. A key ending in `?` is one the record literal does not write as required.
        monkeypatch.setattr(schema_module, "_CELLS_FROM", cells)
        rng = random.Random(5)
        subs = [True, False, _INT, _STR, {"minimum": 3}, {"type": ["integer", "string"]}]
        keys = ["a", "b", "c", "ab", "abc", "z", "q", "cc", "d", "dd", "a?", "q?"]
        for _ in range(60):
            chosen = rng.sample(patterns, rng.randint(3, 6))
            schema = {
                "type": "object",
                "patternProperties": {p: rng.choice(subs) for p in chosen},
                "properties": {k: rng.choice(subs) for k in rng.sample(keys, rng.randint(0, 2))},
                "required": rng.sample(keys, rng.randint(0, 2)),
            }
            if rng.random() < 0.8:
                schema["additionalProperties"] = rng.choice(subs)
            compiler = Compiler(schema)
            s, reference = compiler.compile(schema), jsonschema.Draft202012Validator(schema)
            assert compiler.opaque == set()
            for _ in range(40):
                value = {k: rng.choice([1, 5, "s", None]) for k in rng.sample(keys, 3)}
                value |= {k: 5 for k in schema["required"] if rng.random() < 0.8}
                assert s.is_valid(value) == reference.is_valid(value), (schema, value)

    @pytest.mark.parametrize("count", [5, 12])
    def test_a_relation_between_many_patterns_is_decided(self, count):
        def record(kind, *, names=count, closed=True):
            # `k0_` to `k11_`, each of a length of its own: a value schema a pattern.
            patterns = {f"^k{i}_": {"type": kind, "minLength": i} for i in range(names)}
            return compile_schema(
                {
                    "type": "object",
                    "patternProperties": patterns,
                    "additionalProperties": not closed,
                }
            )

        strings, wider = record("string"), record(["string", "null"])
        assert strings.relation_to(wider) == "subset"
        assert wider.relation_to(strings) == "not_subset"
        assert strings.relation_to(record("string", names=count - 1)) == "not_subset"
        assert record("string", names=count - 1).relation_to(strings) == "subset"
        assert strings.relation_to(record("string", closed=False)) == "subset"
        assert record("string", closed=False).relation_to(strings) == "not_subset"

    def test_a_failure_past_the_cells_is_named_at_its_key(self):
        schema = {
            "patternProperties": {f"^p{i}": {"minLength": i} for i in range(1, 7)},
            "properties": {"p1": {"maxLength": 3}},
            "additionalProperties": False,
        }
        for value, path, keyword, at in [
            ({"p3": "ab"}, "p3", "minLength", "/patternProperties/^p3/minLength"),
            ({"p1": "abcd"}, "p1", "maxLength", "/properties/p1/maxLength"),
            ({"q": 1}, "q", "additionalProperties", "/additionalProperties"),
        ]:
            compiler = Compiler(schema)
            with pytest.raises(ValidationError) as refused:
                compiler.compile(schema).validate(value)
            assert [e["path"] for e in refused.value.errors] == [(path,)]
            assert compiler.keywords_failed(value, (path,)) == [(keyword, at)]

    @pytest.mark.parametrize("additional", [True, False, _STR])
    def test_a_predicate_reads_properties_patterns_and_the_rest(self, additional):
        # `p0` takes its property's schema and its pattern's both, and a key neither names the
        # additional one.
        schema = {
            "patternProperties": {f"^p{i}": {"type": "integer"} for i in range(2)},
            "properties": {"a": {"type": "string"}, "p0": {"minimum": 3}},
            "required": ["a"],
            "additionalProperties": additional,
        }
        compiler = Compiler(schema, by_clauses=False)
        s = compiler.compile(schema)
        assert compiler.opaque == {"patternProperties"}
        assert s.is_valid({"a": "x", "p1": 1, "p0": 3})
        assert not s.is_valid({"p1": 1})
        assert not s.is_valid({"a": 1})
        assert not s.is_valid({"a": "x", "p0": 2})
        assert not s.is_valid({"a": "x", "p0": "y"})
        assert s.is_valid({"a": "x", "z": "s"}) == (additional is not False)
        assert s.is_valid({"a": "x", "z": 1}) == (additional is True)

    def test_a_pattern_read_by_predicate_is_recorded_by_the_text_valgebra_reads(self):
        # A failure is named by the schema's own text of a pattern, read back from here.
        compiler = Compiler({"patternProperties": {"^x": _INT}}, by_clauses=False)
        compiler.compile(compiler.root)
        assert compiler.patterns == {"x(?s:.*)": {"^x"}}


def _either(words: list[str]) -> str:
    """Join phrases with `or` before the last: `"mug", "bottle" or "box"`."""
    return words[0] if len(words) == 1 else f"{', '.join(words[:-1])} or {words[-1]}"


#: Input schemas of four robot skills, each keyword `admitted` words read at least once.
OBJECT_ID = {"type": "string", "pattern": "^obj_[0-9]{1,6}$", "description": "an id"}
METERS: dict[str, Any] = {
    "type": "object",
    "properties": {
        "unit": {"type": "string", "const": "m"},
        "value": {"type": "number", "minimum": 0.2, "maximum": 0.6},
    },
    "required": ["unit", "value"],
    "additionalProperties": False,
}
SKILLS: dict[str, dict[str, Any]] = {
    "detect_object": {
        "type": "object",
        "properties": {"label": {"type": "string", "enum": ["mug", "bottle", "box"]}},
        "required": ["label"],
        "additionalProperties": False,
    },
    "estimate_pose": {
        "type": "object",
        "properties": {"object_id": OBJECT_ID},
        "required": ["object_id"],
        "additionalProperties": False,
    },
    "say": {
        "type": "object",
        "properties": {
            "text": {"type": "string", "minLength": 1, "maxLength": 300, "description": "x"},
            "language": {"type": "string", "enum": ["it", "en"]},
        },
        "required": ["text", "language"],
        "additionalProperties": False,
    },
    "grasp": {
        "type": "object",
        "properties": {"pose_status": {"type": "string", "const": "ok"}, "distance": METERS},
        "required": ["pose_status", "distance"],
        "additionalProperties": False,
    },
}


class TestAdmitted:
    """What a schema admits is worded at the keyword that refuses a value, where it decides."""

    @pytest.mark.parametrize(
        ("skill", "arguments", "worded"),
        [
            ("detect_object", {"label": "cup"}, [("enum", ['"mug"', '"bottle"', '"box"'])]),
            (
                "estimate_pose",
                {"object_id": "mug"},
                [("pattern", ["a string matching ^obj_[0-9]{1,6}$"])],
            ),
            ("estimate_pose", {"object_id": 5}, [("type", ["a string matching ^obj_[0-9]{1,6}$"])]),
            (
                "say",
                {"text": "", "language": "it"},
                [("minLength", ["a string of 1 to 300 characters"])],
            ),
            (
                "grasp",
                {"pose_status": "pending", "distance": {"unit": "m", "value": 0.3}},
                [("const", ['"ok"'])],
            ),
            (
                "grasp",
                {"pose_status": "ok", "distance": {"unit": "cm", "value": 0.9}},
                [("const", ['"m"']), ("maximum", ["a number from 0.2 to 0.6"])],
            ),
            ("estimate_pose", ["obj_1"], [("type", ["an object"])]),
        ],
    )
    def test_a_refusal_is_worded_at_its_keyword(
        self, skill: str, arguments: object, worded: list[tuple[str, list[str]]]
    ):
        schema = SKILLS[skill]
        compiler = Compiler(schema)
        with pytest.raises(ValidationError) as refused:
            compiler.compile(schema).validate(arguments)
        found = []
        for failure in refused.value.errors:
            named = compiler.located(failure, arguments)
            location = named["keywordLocation"]
            assert isinstance(location, str)
            found.append((named["keyword"], admitted(compiler.at(location))))

        assert found == worded

    @pytest.mark.parametrize(
        ("schema", "words"),
        [
            (
                {"type": "number", "exclusiveMinimum": 0, "exclusiveMaximum": 5},
                "a number greater than 0 and less than 5",
            ),
            (
                {"type": "number", "minimum": 0, "exclusiveMaximum": 5},
                "a number at least 0 and less than 5",
            ),
            (
                {"type": "number", "exclusiveMinimum": 0, "maximum": 5},
                "a number greater than 0 and at most 5",
            ),
            ({"type": "number", "maximum": 5}, "a number of at most 5"),
            ({"type": "number", "exclusiveMaximum": 5}, "a number less than 5"),
            ({"type": "number", "multipleOf": 2}, "a number, a multiple of 2"),
        ],
    )
    def test_a_range_open_at_either_end_is_worded_by_each_bound(self, schema, words):
        assert admitted(schema) == [words]

    def test_the_phrases_join_into_whatever_words_a_caller_writes(self):
        # A caller joins them with "or", or writes "one of" before a list and "exactly" before one
        # value: the joining is the caller's, the phrases the schema's.
        label = admitted(SKILLS["detect_object"]["properties"]["label"])
        assert label is not None
        assert _either(label) == '"mug", "bottle" or "box"'
        assert "one of " + ", ".join(label) == 'one of "mug", "bottle", "box"'
        (status,) = admitted(SKILLS["grasp"]["properties"]["pose_status"]) or []
        assert f"exactly {status}" == 'exactly "ok"'
        assert admitted(METERS["properties"]["value"]) == ["a number from 0.2 to 0.6"]

    @pytest.mark.parametrize(
        ("schema", "words"),
        [
            ({"type": "integer", "minimum": 1, "maximum": 5}, ["an integer from 1 to 5"]),
            ({"type": "number", "exclusiveMinimum": 0}, ["a number greater than 0"]),
            (
                {"type": "integer", "minimum": 0, "multipleOf": 2},
                ["an integer of at least 0, a multiple of 2"],
            ),
            ({"type": "number", "maximum": 2**60}, ["a number of at most 1.152921504606847e+18"]),
            (
                {"type": "array", "minItems": 1, "items": {"type": "string"}},
                ["an array of at least 1 item"],
            ),
            ({"type": "string", "maxLength": 3}, ["a string of at most 3 characters"]),
            ({"type": "string", "minLength": 2, "maxLength": 2}, ["a string of 2 characters"]),
            (
                {"anyOf": [{"const": "a"}, {"type": "integer", "minimum": 3}]},
                ['"a"', "an integer of at least 3"],
            ),
            ({"type": ["string", "null"]}, ["a string", "null"]),
            ({"type": ["number", "null"], "minimum": 0}, ["a number of at least 0", "null"]),
            (
                {"type": ["string", "null"], "pattern": "^obj_[0-9]+$"},
                ["a string matching ^obj_[0-9]+$", "null"],
            ),
            (
                {"type": ["array", "null"], "items": {"type": "string"}, "minItems": 1},
                ["an array of at least 1 item", "null"],
            ),
            (
                {"anyOf": [{"const": "a"}, {"type": ["integer", "null"], "maximum": 3}]},
                ['"a"', "an integer of at most 3", "null"],
            ),
            ({"type": ["string", "null"], "not": {"const": "a"}}, None),
            ({"type": ["string", "null"], "format": "date"}, None),
            ({"type": "boolean", "description": "d"}, ["a boolean"]),
            ({"$ref": "#/$defs/x"}, None),
            ({"type": "string", "format": "date"}, None),
            ({"anyOf": [{"type": "string"}, {"not": {}}]}, None),
            ({"type": "array", "pattern": "^a"}, None),
            ({"type": "boolean", "minimum": 1}, None),
            (True, None),
        ],
    )
    def test_a_schema_is_worded_by_the_readers_or_not_at_all(
        self, schema: dict[str, Any], words: list[str] | None
    ):
        assert admitted(schema) == words


class TestBranches:
    """The sets of a union's branches are the union's, whatever stands beside its kinds."""

    #: One value of each keyword that reads one kind, and a `format` of each of two kinds.
    BESIDE: ClassVar[dict[str, list[object]]] = {
        "minimum": [0, 1.5],
        "exclusiveMaximum": [3],
        "multipleOf": [2],
        "minLength": [2],
        "maxLength": [1, 3],
        "pattern": ["^a", "b$"],
        "items": [{"type": "integer"}, False],
        "prefixItems": [[{"type": "string"}]],
        "contains": [{"const": 1}],
        "minItems": [1],
        "maxItems": [1],
        "uniqueItems": [True],
        "properties": [{"a": {"type": "integer"}}],
        "patternProperties": [{"^b": {"type": "null"}}],
        "additionalProperties": [False],
        "propertyNames": [{"pattern": "^[ab]"}],
        "required": [["a"]],
        "dependentRequired": [{"b": ["a"]}],
        "dependentSchemas": [{"b": {"required": ["a"]}}],
        "minProperties": [1],
        "maxProperties": [1],
        "format": ["date", "int32"],
        "title": ["t"],
    }
    VALUES: ClassVar[list[object]] = [
        *(None, True, False, 0, 1, 2, 3, -1, 1.0, 1.5, 0.5, 2**40),
        *("", "a", "ab", "b", "aab", "abcd", "2020-01-02"),
        *([], [1], [1, 1], ["a"], ["a", 1], [None, 2]),
        *({}, {"a": 1}, {"a": "x"}, {"b": None}, {"a": 1, "b": None}, {"b": 1}, {"c": 1}),
    ]

    def test_the_union_of_the_branches_is_the_schema(self):
        rng = random.Random("branches")
        split = decided = 0
        for _ in range(160):
            kinds = rng.sample(sorted(schema_module.KINDS), rng.randint(2, 4))
            names = rng.sample(sorted(self.BESIDE), rng.randint(0, 5))
            schema = {"type": kinds, **{name: rng.choice(self.BESIDE[name]) for name in names}}
            held = schema_module.branches(schema)
            assert held is not None
            assert [branch["type"] for branch in held if isinstance(branch, dict)] == kinds
            for asserted in (False, True):
                whole = compile_schema(schema, assert_format=asserted)
                parts = [compile_schema(branch, assert_format=asserted) for branch in held]
                for value in self.VALUES:
                    assert whole.is_valid(value) == any(part.is_valid(value) for part in parts)
                    split += any(part.is_valid(value) for part in parts)
                apart = union(*parts)
                answers = {whole.relation_to(apart), apart.relation_to(whole)}
                assert "not_subset" not in answers, schema
                decided += answers == {"subset"}
        assert split > 2000
        assert decided > 280

    @pytest.mark.parametrize(
        "schema",
        [
            {"type": ["string", "null"], "enum": ["a", None]},
            {"type": ["string", "null"], "x-own": 1},
            {"type": ["string", "null"], "$ref": "#/$defs/a"},
            {"type": ["string"]},
            {"type": ["string", "string"]},
            {"type": ["string", "text"]},
            {"anyOf": [{"type": "string"}, {"type": "null"}], "format": "date"},
            {"anyOf": [{"type": "string"}, 3]},
            {"anyOf": [{"type": "string"}]},
        ],
    )
    def test_any_other_schema_is_no_union(self, schema: dict[str, Any]):
        assert schema_module.branches(schema) is None


def test_a_reader_says_which_keyword_holds_which_value():
    with pytest.raises(Unsupported) as told:
        finite({"enum": 3})
    assert str(told.value) == "keyword 'enum' holds 3, as no schema may"


def test_the_cases_of_an_any_of_are_paired_no_further_than_the_bound():
    """Past it they are refused, so the rest of the pairs are not built first."""
    asked: list[int] = []

    class Evaluated:
        """What one case evaluates, which is inside no other's."""

        def within(self, other: object) -> bool:
            return other is self

        def __or__(self, other: object) -> "Evaluated":
            asked.append(1)
            return Evaluated()

    bound = schema_module._EVALUATION_CASES
    branches: Any = [[([], Evaluated()) for _ in range(bound // 2)] for _ in range(2)]
    with pytest.raises(Unsupported, match=f"reads more than {bound} cases"):
        schema_module._some_of(branches)
    assert len(asked) == bound


def test_a_scope_is_entered_only_where_a_dynamic_reference_reads_one(monkeypatch):
    entered: list[str] = []
    entering = Compiler._entering
    noted = lambda self, uri: entered.append(uri) or entering(self, uri)  # noqa: E731
    monkeypatch.setattr(Compiler, "_entering", noted)
    held = {
        "$dynamicAnchor": "n",
        # A reference to an anchor has every anchor of the document read, the dynamic one too.
        "allOf": [{"$ref": "#a"}],
        "$defs": {"a": {"$anchor": "a", "properties": {"a": _INT}}},
        "unevaluatedProperties": False,
    }
    assert not compile_schema(held).is_valid({"b": 1})
    assert entered == []


def test_what_a_branch_evaluates_is_read_against_its_own_base():
    documents = {
        f"http://e.com/{at}t": {"properties": {key: True}} for at, key in (("", "a"), ("s/", "b"))
    }
    held = {"$id": "s/", "$ref": "t"}
    for around in (
        {"if": True, "then": held},
        {"if": False, "else": held},
        {"dependentSchemas": {"b": held}},
    ):
        s = compile_schema(
            {"$id": "http://e.com/", "unevaluatedProperties": False, **around}, documents=documents
        )
        assert s.is_valid({"b": 1})
        assert not s.is_valid({"a": 1})


class TestAMalformedKeyword:
    """A keyword holding what no schema may is `Unsupported` in every reader, or is not read."""

    HELD: ClassVar[list[object]] = [
        *(None, True, -1, 3, 1.5, math.inf, math.nan, "", "ab", "#/a", "("),
        *([], [1], [None], [[1]], ["a", "a"], [{"a": 1}]),
        *({}, {"a": 1}, {"a": None}, {"a": [[1]]}, {"(": {}}),
    ]
    READERS: ClassVar[list[Callable[[Any], object]]] = [
        *(compile_schema, closed, upgrade, older, ignored_keywords),
        *(interval, length, admitted, schema_module.branches, constants, finite),
        lambda schema: renamed(schema, {"a": "b"}),
        lambda schema: read_tool({"name": "t", "inputSchema": schema}),
        *(lambda schema, draft=draft: compile_schema(upgrade(schema, draft)) for draft in (4, 7)),
    ]

    @staticmethod
    def _places(held: dict[str, object]) -> Iterable[dict[str, object]]:
        """Yield `held` alone, beside each kind, and inside each applicator `unevaluated*` reads."""
        yield held
        yield {"type": ["number", "null"], "minimum": 0, **held}
        yield from ({"type": kind, **held} for kind in ("integer", "string", "array", "object"))
        yield {"propertyNames": held}
        for keyword in ("unevaluatedProperties", "unevaluatedItems"):
            for around in (
                *({"allOf": [held]}, {"anyOf": [held, {}]}, {"oneOf": [held, {}]}),
                *({"if": held, "then": {}}, {"if": {}, "else": held}),
                *({"dependentSchemas": {"a": held}}, {"$ref": "#/$defs/d", "$defs": {"d": held}}),
                held,
            ):
                yield {keyword: False, **around}
                yield {**around, keyword: False}

    @pytest.mark.parametrize("at", range(4))
    def test_every_reader_refuses_it_as_unsupported_or_reads_past_it(self, at: int):
        # Any exception but `Unsupported` fails the test, as it takes down a caller that catches
        # the one the docs name.
        keywords = sorted({*schema_module._KEYWORDS, "definitions", "$recursiveRef", "x-own"})
        refused = read = 0
        for keyword in keywords[at::4]:
            for value in self.HELD:
                for schema in self._places({keyword: value}):
                    for reader in self.READERS:
                        try:
                            reader(schema)
                        except Unsupported:
                            refused += 1
                        else:
                            read += 1
        assert refused > 10_000
        assert read > 10_000

    @pytest.mark.parametrize("keyword", ["unevaluatedProperties", "unevaluatedItems"])
    def test_it_is_named_whichever_key_comes_first(self, keyword: str):
        held = {"unevaluatedProperties": "properties", "unevaluatedItems": "prefixItems"}[keyword]
        why = re.escape(f"keyword {held!r} holds None, as no schema may")
        for schema in (
            {keyword: False, "allOf": [{held: None}]},
            {"allOf": [{held: None}], keyword: False},
        ):
            with pytest.raises(Unsupported, match=why):
                compile_schema(schema)

    def test_an_error_of_a_keyword_a_caller_registers_is_its_own(self):
        kind: Any = ["number"]
        registered = {"x-own": Keyword(kind, lambda one, held: one == held)}
        schema = {"unevaluatedProperties": False, "anyOf": [{"x-own": 3}, {}]}
        with pytest.raises(TypeError, match="unhashable"):
            compile_schema(schema, keywords=registered)


class TestNodeBudget:
    """A listed value past valgebra's node budget is refused before it is built."""

    @pytest.mark.parametrize(
        ("schema", "refused"),
        [
            ({"enum": list(range(50_000))}, "its enum of 50000 values spans 100001 nodes or more"),
            (
                {"enum": list(range(100_000))},
                "its enum of 100000 values spans 100001 nodes or more",
            ),
            ({"const": list(range(60_000))}, "its const spans 100002 nodes or more"),
            # Two values are a union: one node over the numbers they hold.
            ({"enum": [[0.5] * 50_000] * 2}, "its enum of 2 values spans 100001 nodes or more"),
            # A string inside a value is a pattern of three, in an object as in an array.
            (
                {"const": {str(i): "x" for i in range(33_334)}},
                "its const spans 100002 nodes or more",
            ),
            # One that is no Unicode text is a constant of one.
            (
                {"const": ["\ud800"] * 100_001},
                "its const spans 100001 nodes or more",
            ),
        ],
    )
    def test_a_listed_value_past_the_budget_is_refused_unbuilt(
        self, schema: dict[str, Any], refused: str, monkeypatch: pytest.MonkeyPatch
    ):
        # An integer spells two nodes and the union one: 50,000 integers are 100,001, past
        # 100,000, which valgebra refused only after seconds of building them.
        built: list[object] = []
        monkeypatch.setattr(schema_module, "_constant", built.append)
        with pytest.raises(Unsupported, match=re.escape(refused)):
            compile_schema(schema)
        assert built == []

    def test_one_listed_value_at_the_budget_is_built(self, monkeypatch: pytest.MonkeyPatch):
        # One value is no union: the 100,000 fractions it holds span 100,000 nodes, the limit.
        built: list[object] = []
        monkeypatch.setattr(schema_module, "_constant", lambda value, _: built.append(value))
        value = [0.5] * 100_000
        compile_schema({"enum": [value]})
        assert built == [value]

    def test_the_strings_of_an_enum_are_one_pattern_however_many(self):
        # A hundred thousand strings are one pattern of three nodes; one inside an array is its own.
        listed = [f"w{i}" for i in range(100_000)]
        s = compile_schema({"enum": listed})
        assert s.is_valid("w99999")
        assert not s.is_valid("w100000")
        schema_module._within_budget([*listed, *([0.5] * 99_996)], union=True, what="its enum")
        with pytest.raises(Unsupported, match="100001 nodes or more"):
            schema_module._within_budget([*listed, *([0.5] * 99_997)], union=True, what="its enum")
        schema_module._within_budget([["x"] * 33_333], union=False, what="its const")

    def test_a_count_past_the_bound_is_read_exactly(self):
        # Counted at three nodes each, 50,000 fractions pass the limit; each spells one, so the
        # 50,001 nodes they span are held, and the bound refuses nothing the count holds.
        fractions = [i + 0.5 for i in range(50_000)]
        schema_module._within_budget(fractions, union=True, what="its enum of 50000 values")
        assert schema_module._bounded(["mug", "box"], union=True)
        assert schema_module._bounded([0.5] * 33_333, union=True)
        assert not schema_module._bounded([0.5] * 33_334, union=False)
        assert schema_module._bounded([[0.5] * 33_333], union=True)
        assert not schema_module._bounded([[0.5] * 33_334], union=False)
        with pytest.raises(Unsupported, match="100001 nodes or more"):
            schema_module._within_budget(list(range(50_000)), union=True, what="its enum")

    def test_a_listed_value_within_the_budget_compiles_as_before(self):
        # 49,999 integers are 99,999 nodes, which valgebra holds.
        validator = compile_schema({"enum": list(range(49_999))})
        assert validator.is_valid(49_998)
        assert validator.is_valid(1.0)
        assert not validator.is_valid(49_999)


def _tagged(constant: str | None = None, **asked: object) -> dict[str, Any]:
    """Return an object whose key ``on`` holds the constant given, or what the keywords ask."""
    tag = asked if constant is None else {**asked, "const": constant}
    return {"type": "object", "properties": {"on": tag}, "required": ["on"]}


#: What a property named ``anyOf`` asks by two keywords, of two lists of constants.
_ANY_OF = {"allOf": [{"const": "a"}], "$ref": "#/$defs/ab"}


def _named_any_of(other: dict[str, object]) -> dict[str, Any]:
    """Return an object with a property named ``anyOf``, and another."""
    return {"type": "object", "properties": {"anyOf": _ANY_OF, "n": other}}


class TestLocated:
    """A failure names the keyword that made it, as JSON Schema's output names an error."""

    def test_a_branch_is_checked_alone_where_that_tells_it(self, monkeypatch):
        making, asked = Compiler._making, []
        monkeypatch.setattr(Compiler, "_making", lambda *a: (asked.append(a[2]), making(*a))[1])
        text, null = {"type": "string"}, {"type": "null"}
        either = {"anyOf": [{"properties": {"a": text}}, {"properties": {"a": null}}]}
        listed = {"properties": {"a": {"anyOf": [text, null]}}}
        tagged = {"anyOf": [{"properties": {"t": {"const": t}, "a": text}} for t in "xyz"]}
        for schema, value, parts in (
            (either, {"a": 1}, ["anyOf/0", "anyOf/1"]),
            # The union refuses a scalar whole, and a tag leaves one branch to tell it by.
            (listed, {"a": 1}, []),
            (listed, {"a": [1]}, []),
            (tagged, {"t": "y", "a": 1}, []),
        ):
            compiler, failure = _failed(schema, value)
            asked.clear()
            assert "keyword" in compiler.located(failure, value)
            assert asked == parts
            # With no failure to tell a branch by, none is asked.
            asked.clear()
            assert compiler.keywords_failed(value, ("a",))
            assert asked == []

    def test_no_more_failures_are_read_of_a_branch_than_a_count_tells(self, monkeypatch):
        refusal, read = schema_module._refusal, []
        lists = [{"properties": {"a": {"items": {"type": kind}}}} for kind in ("string", "null")]
        compiler, value = Compiler({"anyOf": lists}), {"a": [1] * 200}
        with pytest.raises(ValidationError) as refused:
            compiler.compile(compiler.root).validate(value)
        monkeypatch.setattr(
            schema_module, "_refusal", lambda *a: (read.append(refusal(*a)), read[-1])[1]
        )
        assert compiler.located(refused.value.errors[0], value)["keyword"] == "type"
        assert [len(made) for made in read] == [schema_module._REPORTED] * 2

    @staticmethod
    def _located(schema: object, value: object) -> list[tuple[object, object, object]]:
        compiler = Compiler(schema)
        with pytest.raises(ValidationError) as refused:
            compiler.compile(schema).validate(value)
        return [
            (named["path"], named.get("keyword"), named.get("keywordLocation"))
            for named in (compiler.located(failure, value) for failure in refused.value.errors)
        ]

    def test_a_failure_in_the_schema_s_words_is_of_the_branch_that_made_it(self):
        """`reworded` names a pattern as the schema does, and both names tell one failure."""
        branches = [
            {
                "type": "object",
                "properties": {"k": {"type": "string", "pattern": pattern}, other: _INT},
                "required": ["k", other],
            }
            for pattern, other in (("^[a-f]{2}$", "n"), ("^[0-9]{3}$", "m"))
        ]
        compiler, value = Compiler({"oneOf": branches}), {"k": "zz", "m": 1}
        with pytest.raises(ValidationError) as refused:
            compiler.compile(compiler.root).validate(value)
        (made,) = refused.value.errors
        told = compiler.reworded(made)
        assert told["expected"] != made["expected"]
        where = "/oneOf/1/properties/k/pattern"
        for one in (made, told):
            assert compiler.located(one, value)["keywordLocation"] == where

    @pytest.mark.parametrize(
        ("schema", "value", "named"),
        [
            (
                {"type": "string", "pattern": "^[a-z]*$", "minLength": 2},
                "A",
                {"too_short": "minLength", "string_pattern_mismatch": "pattern"},
            ),
            (
                {"type": "string", "maxLength": 2, "pattern": "^[a-z]*$", "title": "t"},
                "ABC",
                {"too_long": "maxLength", "string_pattern_mismatch": "pattern"},
            ),
            ({"type": "string", "enum": ["ab"], "minLength": 2}, "x", {"too_short": "minLength"}),
            (
                {"type": "object", "properties": {"a": {"type": "null"}}, "minProperties": 2},
                {"b": 1},
                {"too_short": "minProperties"},
            ),
            (
                {"type": "array", "minItems": 3, "maxItems": 1},
                [2, 2],
                {"too_short": "minItems", "too_long": "maxItems"},
            ),
            (
                {
                    "type": "array",
                    "contains": {"type": "string"},
                    "prefixItems": [{"type": "integer"}] * 2,
                    "items": False,
                    "minItems": 2,
                },
                [1],
                {"list_length": "minItems"},
            ),
            ({"minItems": 2, "const": [1, 2]}, [1], {"list_length": "const"}),
            ({"minItems": 2, "enum": [[1, 2]]}, [1], {"list_length": "enum"}),
            # Unguarded by a `type` the two are one failure, named by the first.
            ({"maxLength": 2, "pattern": "^[a-z]*$"}, "ABC", {"union_error": "maxLength"}),
        ],
    )
    def test_two_keywords_of_a_kind_a_value_fails_are_each_named(self, schema, value, named):
        compiler = Compiler(schema)
        with pytest.raises(ValidationError) as refused:
            compiler.compile(schema).validate(value)
        found = {
            failure["code"]: compiler.located(failure, value)["keyword"]
            for failure in refused.value.errors
        }
        assert found == named

    @pytest.mark.parametrize(
        ("kind", "code", "beside", "value"),
        [
            ("boolean", "bool_type", "maxProperties", {"a": 1}),
            ("object", "dict_type", "maxItems", [1]),
            ("array", "list_type", "maxProperties", {"a": 1}),
            ("null", "none_type", "maxProperties", {"a": 1}),
            ("string", "string_type", "maxProperties", {"a": 1}),
        ],
    )
    def test_a_value_of_another_kind_is_named_by_the_type_in_whichever_schema_it_is(
        self, kind: str, code: str, beside: str, value: object
    ):
        schema = {"allOf": [{beside: 0}, {"type": kind}]}
        compiler = Compiler(schema)
        with pytest.raises(ValidationError) as refused:
            compiler.compile(schema).validate(value)
        failure = refused.value.errors[0]
        assert failure["code"] == code
        assert compiler.keywords_failed(value, ())[0] == (beside, f"/allOf/0/{beside}")
        assert compiler.located(failure, value)["keywordLocation"] == "/allOf/1/type"

    #: A robot arm's record: a joint behind a reference, a mode one of two branches.
    ARM: ClassVar[dict[str, Any]] = {
        "type": "object",
        "properties": {
            "pos": {"$ref": "#/$defs/joint"},
            "mode": {"anyOf": [{"const": "a"}, {"type": "integer", "minimum": 3}]},
            "grip": {"$ref": "#/$defs/hand"},
            "never": False,
        },
        "$defs": {
            "joint": {"type": "number", "minimum": -1.5, "maximum": 1.5},
            "hand": {"$ref": "#/$defs/joint"},
        },
    }

    @pytest.mark.parametrize(
        ("value", "location", "holding"),
        [
            ({"pos": 9.0}, "/properties/pos/$ref/maximum", ("$defs", "joint")),
            ({"mode": 1}, "/properties/mode/anyOf/1/minimum", None),
            ({"grip": 9.0}, "/properties/grip/$ref/$ref/maximum", ("$defs", "joint")),
        ],
    )
    def test_the_schema_at_a_location_is_the_one_its_keyword_sits_in(
        self, value: object, location: str, holding: tuple[str, str] | None
    ):
        # A plain pointer walk stops at `$ref`; `at` resolves it as evaluation did, and gives the
        # object a failing keyword sits in, as python-jsonschema's `ValidationError.schema` does.
        compiler = Compiler(self.ARM)
        ((path, _, _),) = self._located(self.ARM, value)
        assert isinstance(path, tuple)
        assert location in [where for _, where in compiler.keywords_failed(value, path)]
        expected = (
            self.ARM["properties"]["mode"]["anyOf"][1]
            if holding is None
            else self.ARM[holding[0]][holding[1]]
        )
        assert compiler.at(location) is expected

    @pytest.mark.parametrize(
        ("schema", "value"),
        [
            ({"if": {"type": "string"}, "else": {"minimum": 5}}, 3),
            ({"oneOf": [{"type": "string"}, {"minimum": 5}]}, 3),
            ({"dependentSchemas": {"a": {"maxProperties": 1}}}, {"a": 1, "b": 2}),
            ({"prefixItems": [{"type": "null"}], "items": False}, [None, 1]),
            ({"properties": {"a": False, "b": {"allOf": [{"maximum": 0}]}}}, {"a": 1, "b": 1}),
            ({"$defs": {"n": {"type": "integer"}}, "items": {"$ref": "#/$defs/n"}}, ["x"]),
        ],
    )
    def test_every_location_a_failure_is_named_at_reads_back_to_its_keyword(
        self, schema: dict[str, Any], value: object
    ):
        compiler = Compiler(schema)
        with pytest.raises(ValidationError) as refused:
            compiler.compile(schema).validate(value)
        for failure in refused.value.errors:
            path = failure["path"]
            assert isinstance(path, tuple)
            for keyword, where in compiler.keywords_failed(value, path):
                held = compiler.at(where)
                assert held is False or (isinstance(held, dict) and keyword in held)

    @pytest.mark.parametrize(
        ("schema", "value"),
        [
            ({"properties": {"a": {}}, "additionalProperties": False}, {"a": 1, "b": 2}),
            ({"prefixItems": [{}], "items": False}, [1, 2]),
            ({"not": {"type": "integer"}}, 1),
            ({"contains": {"type": "string"}}, [1]),
            ({"properties": {"a": {}}, "unevaluatedProperties": False}, {"a": 1, "b": 2}),
        ],
    )
    def test_a_location_ending_on_a_keyword_holding_a_subschema_gives_the_object_holding_it(
        self, schema: dict[str, Any], value: object
    ):
        # A failure's location names the validating keyword (draft 2020-12, section 12.3.1),
        # so `at` gives the object it sits in, as python-jsonschema gives the failure's schema,
        # and not the subschema the keyword holds.
        compiler = Compiler(schema)
        with pytest.raises(ValidationError) as refused:
            compiler.compile(schema).validate(value)
        location = compiler.located(refused.value.errors[0], value)["keywordLocation"]
        assert isinstance(location, str)
        assert compiler.at(location) is schema
        (reference,) = jsonschema.Draft202012Validator(schema).iter_errors(value)
        assert reference.schema is schema

    @pytest.mark.parametrize(
        ("code", "named"),
        [
            ("recursion_limit", None),
            ("recursion_loop", None),
            ("mutated_during_validation", None),
            ("json_invalid", None),
            ("int_type", ("type", "/properties/a/type")),
        ],
    )
    def test_a_failure_no_schema_makes_is_named_by_no_keyword(
        self, code: str, named: tuple[str, str] | None
    ):
        # The four codes are valgebra's walk's and parser's, made by no schema: a keyword read
        # on the value again, `a`'s `type` here, did not make the failure, and is not named.
        schema = {"properties": {"a": {"type": "integer"}}}
        failure = {"code": code, "path": ("a",), "message": "", "expected": ""}
        found = Compiler(schema).located(failure, {"a": "x"})
        if named is None:
            assert found == failure
        else:
            assert (found["keyword"], found["keywordLocation"]) == named

    def test_a_document_refused_or_nested_past_the_bound_is_located_without_a_search(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        # A document the parser refused, and a value past the walk's depth bound, reach
        # `located` as valgebra reports them, and no keyword is searched for either.
        nested = {
            "$defs": {"n": {"type": "object", "properties": {"x": {"$ref": "#/$defs/n"}}}},
            "$ref": "#/$defs/n",
        }
        compiler = Compiler(nested)
        validator = compiler.compile(nested)
        deep: dict[str, object] = {}
        node = deep
        for _ in range(400):
            node["x"] = node = {}
        refused = []
        for check in (lambda: validator.validate_json(b'{"x": '), lambda: validator.validate(deep)):
            with pytest.raises(ValidationError) as caught:
                check()
            refused.append(caught.value.errors[0])
        assert [failure["code"] for failure in refused] == ["json_invalid", "recursion_limit"]

        def searched(*_: object) -> list[tuple[str, str]]:
            raise AssertionError

        monkeypatch.setattr(Compiler, "keywords_failed", searched)
        for failure in refused:
            assert compiler.located(failure, deep) == dict(failure)

    def test_a_location_ending_on_a_reference_or_a_member_gives_the_subschema_it_names(self):
        # A location ending on `$ref` names the schema the reference resolves to, as evaluation
        # reads it; one ending on a member of a map or a list of subschemas names that member.
        schema = {
            "$defs": {"no": False},
            "properties": {"x": {"$ref": "#/$defs/no"}},
            "allOf": [{"minimum": 0}, False],
        }
        compiler = Compiler(schema)
        assert compiler.at("/properties/x/$ref") is False
        assert compiler.at("/properties/x") is schema["properties"]["x"]
        assert compiler.at("/allOf/1") is False
        assert compiler.at("/allOf/0/minimum") is schema["allOf"][0]

    def test_a_location_ending_on_a_subschema_gives_it_and_one_naming_nothing_is_refused(self):
        compiler = Compiler(self.ARM)
        assert compiler.at("/properties/never") is False
        assert compiler.at("") is self.ARM
        nowhere = (
            "/properties/hand",
            "/$defs/joint/maximum/x",
            "/anyOf/0",
            "/properties/mode/anyOf/2",
            "/properties/mode/anyOf/x",
            "/0",
            "properties",
        )
        for location in nowhere:
            with pytest.raises(Unsupported, match=r"is no JSON Pointer|names nothing"):
                compiler.at(location)

    def test_a_location_through_a_reference_no_schema_may_hold_is_refused(self):
        # Compiled, the shape check refuses the schema; walked, its `$ref` is refused alike.
        with pytest.raises(Unsupported, match=re.escape("keyword '$ref' holds 3, as no schema")):
            Compiler({"$ref": 3}).at("/$ref/type")

    def test_a_root_false_is_named_by_no_keyword(self):
        # No applicator holds the root, so its failure is one no keyword made.
        compiler = Compiler(False)
        with pytest.raises(ValidationError) as refused:
            compiler.compile(False).validate(1)
        (failure,) = refused.value.errors
        assert "keyword" not in compiler.located(failure, 1)
        assert compiler.keywords_failed(1, ()) == []

    @pytest.mark.parametrize(
        ("reference", "value", "absolute"),
        [
            ("#/default/x", {"p": "ab"}, "http://e/r#/default/x/maxLength"),
            ("#/default/y/x", {"p": "ab"}, "http://e/r#/default/y/x/maxLength"),
            ("#/examples/0/x", {"p": "ab"}, "http://e/r#/examples/0/x/maxLength"),
        ],
        ids=["in a value", "under an $id in a value", "under an $id in a listed value"],
    )
    def test_a_reference_into_a_value_is_located_in_the_resource_around_the_value(
        self, reference: str, value: object, absolute: str
    ):
        # A reference may name an object no keyword reads as a schema, and the location is
        # written as any other's (draft 2020-12, section 12.3.2); an `$id` inside such a value
        # is a value, so the resource is the one around it.
        # Each object its own: one object at two places is placed by its identity once.
        schema = {
            "$id": "http://e/r",
            "default": {"x": {"maxLength": 1}, "y": {"$id": "http://e/c", "x": {"maxLength": 1}}},
            "examples": [{"$id": "http://e/c", "x": {"maxLength": 1}}],
            "properties": {"p": {"$ref": reference}},
        }
        located = self._located_dict(schema, value)
        assert located["keywordLocation"] == "/properties/p/$ref/maxLength"
        assert located["absoluteKeywordLocation"] == absolute

    @pytest.mark.parametrize("keyword", ["items", "allOf"])
    def test_a_reference_into_a_resource_a_subschema_starts_is_located_from_it(self, keyword):
        # A subschema under `items`, or listed under `allOf`, starts the resource its `$id` names.
        resource = {"$id": "http://e/a", "$defs": {"s": {"maxLength": 1}}}
        schema = {
            "$id": "http://e/r",
            keyword: resource if keyword == "items" else [resource],
            "properties": {"p": {"$ref": "http://e/a#/$defs/s"}},
        }
        located = self._located_dict(schema, {"p": "ab"})
        assert located["absoluteKeywordLocation"] == "http://e/a#/$defs/s/maxLength"

    def test_a_reference_into_a_content_schema_is_located_from_the_resource_it_starts(self):
        # `contentSchema` holds a schema, though one that applies to no value of the document.
        schema = {
            "$id": "http://e/r",
            "contentSchema": {"$id": "http://e/a", "$defs": {"s": {"maxLength": 1}}},
            "properties": {"p": {"$ref": "#/contentSchema/$defs/s"}},
        }
        located = self._located_dict(schema, {"p": "ab"})
        assert located["absoluteKeywordLocation"] == "http://e/a#/$defs/s/maxLength"
        assert Compiler(schema).at("/contentSchema/$defs/s/maxLength") == {"maxLength": 1}

    def test_a_location_inside_an_embedded_resource_is_located_from_its_root(self):
        # No reference leads into `pos`: the walk passes its `$id`, and the pointer starts there.
        schema = {
            "$id": "https://example.com/arm",
            "properties": {"pos": {"$id": "joint", "maximum": 1.5}},
        }
        located = self._located_dict(schema, {"pos": 2})
        assert located["keywordLocation"] == "/properties/pos/maximum"
        assert located["absoluteKeywordLocation"] == "https://example.com/joint#/maximum"

    def test_a_location_in_a_supplied_document_holds_no_pointer_the_walk_did_not_read(self):
        # The compiled document places no schema object of a supplied one: a location
        # ending there gains no absolute URI, or the document's own and its pointer, never a
        # pointer from nowhere.
        documents = {"https://example.com/other": {"properties": {"a": {"maximum": 1}}}}
        schema = {"$id": "https://example.com/root", "properties": {"x": {"$ref": "other"}}}
        compiler = Compiler(schema, documents=documents)
        value = {"x": {"a": 2}}
        with pytest.raises(ValidationError) as refused:
            compiler.compile(schema).validate(value)
        (failure,) = refused.value.errors
        located = compiler.located(failure, value)
        assert located["keywordLocation"] == "/properties/x/$ref/properties/a/maximum"
        assert located.get("absoluteKeywordLocation") in (
            None,
            "https://example.com/other#/properties/a/maximum",
        )
        assert compiler.at("/properties/x/$ref/properties/a/maximum") == {"maximum": 1}

    def test_a_schema_reaching_itself_in_place_is_read_once_a_walk(self):
        # Compiled, it is refused: the reference leads back with no property between. The
        # readings asked of the document directly visit each schema object once.
        schema = {
            "allOf": [{"$ref": "#"}],
            "type": "object",
            "properties": {"a": {"type": "string"}},
        }
        with pytest.raises(Unsupported, match="reaches itself"):
            compile_schema(schema)
        compiler = Compiler(schema)
        assert compiler.keywords_failed(1, ()) == [("type", "/type")]
        assert compiler.below(("a",)).is_equivalent(compile_schema({"type": "string"}))

    def test_a_schema_object_two_keywords_hold_is_read_once_at_a_value(self):
        # One object under both, as a program that builds its schema writes it, on the first
        # step and after a chain of one.
        text = {"type": "string"}
        both = {"properties": {"a": text}, "patternProperties": {"^a": text}}
        assert Compiler(both).keywords_failed({"a": 1}, ("a",)) == [("type", "/properties/a/type")]
        chain = {"properties": {"b": both}}
        assert Compiler(chain).keywords_failed({"b": {"a": 1}}, ("b", "a")) == [
            ("type", "/properties/b/properties/a/type")
        ]

    def test_a_mapping_is_walked_as_the_object_it_holds(self):
        # A caller's own reading of a document, no `dict`, reads as JSON's object at each step.
        value = MappingProxyType({"a": MappingProxyType({"b": 1})})
        schema = {"properties": {"a": {"properties": {"b": {"type": "string"}}}}}
        assert Compiler(schema).keywords_failed(value, ("a", "b")) == [
            ("type", "/properties/a/properties/b/type")
        ]
        tagged = {
            "oneOf": [
                {"required": ["k"], "properties": {"k": {"const": k}, "v": {"type": held}}}
                for k, held in (("s", "string"), ("i", "integer"))
            ]
        }
        assert Compiler(tagged).keywords_failed(MappingProxyType({"k": "i", "v": "x"}), ("v",)) == [
            ("type", "/oneOf/1/properties/v/type")
        ]

    def test_each_keyword_that_holds_false_at_a_key_is_named(self):
        never = {"properties": {"a": False}, "patternProperties": {"^a": False, "a/": False}}
        assert Compiler(never).keywords_failed({"a": 1}, ("a",)) == [
            ("properties", "/properties/a"),
            ("patternProperties", "/patternProperties/^a"),
        ]
        assert Compiler(never).keywords_failed({"a/": 1}, ("a/",)) == [
            ("patternProperties", "/patternProperties/^a"),
            ("patternProperties", "/patternProperties/a~1"),
        ]
        assert Compiler(False).keywords_failed(1, ()) == []

    def test_no_code_names_a_keyword_that_refuses_no_value_of_its_own(self):
        # So the keywords of a code are asked with no look at the others.
        named = frozenset().union(*schema_module._OF_CODE.values())
        assert named.isdisjoint(schema_module._REFUSING_NONE)

    def test_a_keyword_the_compiler_refuses_is_named_by_no_failure(self):
        # Compiled, the schema is refused; asked directly, the walk names each keyword that
        # compiles and refuses the value, and passes over the one refused.
        schema = {"type": "string", "pattern": "(a)\\1"}
        with pytest.raises(Unsupported, match="backreference"):
            compile_schema(schema)
        assert Compiler(schema).keywords_failed(1, ()) == [("type", "/type")]

    def test_a_boolean_schema_on_the_way_to_a_path_names_no_keyword_below_it(self):
        # `false` refuses the field whole, where valgebra reports the failure; a path below
        # it reaches no schema object.
        compiler = Compiler({"properties": {"a": False}})
        value = {"a": {"b": 1}}
        assert compiler.keywords_failed(value, ("a", "b")) == []
        assert compiler.keywords_failed(value, ("a",)) == [("properties", "/properties/a")]

    @pytest.mark.parametrize(
        ("schema", "value", "named"),
        [
            ({"allOf": [True, False]}, 1, [("allOf", "/allOf/1")]),
            ({"$defs": {"no": False}, "$ref": "#/$defs/no"}, 1, [("$ref", "/$ref")]),
            (
                {"$defs": {"s": {"type": "string"}}, "anyOf": [False, {"$ref": "#/$defs/s"}]},
                1,
                [("anyOf", "/anyOf"), ("anyOf", "/anyOf/0"), ("type", "/anyOf/1/$ref/type")],
            ),
            (
                {"$defs": {"s": {"type": "string"}}, "if": {"$ref": "#/$defs/s"}, "then": False},
                "a",
                [("then", "/then")],
            ),
            (
                {"$defs": {"s": {"maxLength": 1}}, "if": True, "then": {"$ref": "#/$defs/s"}},
                "ab",
                [("maxLength", "/then/$ref/maxLength")],
            ),
            (
                {
                    "$defs": {"s": {"required": ["b"]}},
                    "dependentSchemas": {"a": False, "c": {"$ref": "#/$defs/s"}},
                },
                {"a": 1, "c": 2},
                [
                    ("dependentSchemas", "/dependentSchemas/a"),
                    ("required", "/dependentSchemas/c/$ref/required"),
                ],
            ),
            (
                {
                    "$defs": {"s": {"required": ["b"]}},
                    "dependencies": {"a": False, "c": {"$ref": "#/$defs/s"}, "d": ["e"]},
                },
                {"a": 1, "c": 2},
                [
                    ("dependencies", "/dependencies/a"),
                    ("required", "/dependencies/c/$ref/required"),
                ],
            ),
            (
                {"dependencies": {"c": {"required": ["b"]}, "d": ["e"]}},
                {"c": 1, "d": 2},
                [("dependencies", "/dependencies"), ("required", "/dependencies/c/required")],
            ),
        ],
        ids=[
            *("allOf", "$ref", "anyOf", "if", "then", "dependentSchemas"),
            *("dependencies", "dependencies of both kinds"),
        ],
    )
    def test_a_subschema_applied_in_place_is_named_by_its_applicator_and_read_at_its_base(
        self, schema: dict[str, Any], value: object, named: list[tuple[str, str]]
    ):
        # A `false` applied in place is named by the keyword applying it; a reference inside
        # an applied subschema resolves against the base URI around it.
        assert Compiler(schema).keywords_failed(value, ()) == named

    def test_a_name_or_an_item_refused_for_its_step_is_named_by_its_keyword(self):
        names = {"$defs": {"n": {"maxLength": 1}}, "propertyNames": {"$ref": "#/$defs/n"}}
        assert Compiler(names).keywords_failed({"ab": 1}, ("ab",)) == [
            ("propertyNames", "/propertyNames")
        ]
        items = {"prefixItems": [True], "unevaluatedItems": False}
        assert Compiler(items).keywords_failed([1, 2], (1,)) == [
            ("unevaluatedItems", "/unevaluatedItems")
        ]

    @pytest.mark.parametrize(
        ("schema", "value", "path", "named"),
        [
            ({"const": {"a": 1}}, {"a": 2}, "a", ["/const"]),
            ({"const": {"a": 1}}, {}, "a", ["/const"]),
            ({"const": {"a": 1}}, {"a": 1, "b": 1}, "b", ["/const"]),
            ({"enum": [{"a": 1}, {"a": 3}]}, {"a": 2}, "a", ["/enum"]),
            ({"items": {"const": {"a": [1]}}}, [{"a": [2]}], (0, "a", 0), ["/items/const"]),
            (
                {"unevaluatedProperties": {"unevaluatedProperties": False}},
                {"a": {"b": 1}},
                "ab",
                ["/unevaluatedProperties"],
            ),
            ({"unevaluatedItems": {"required": ["k"]}}, [{}], (0, "k"), ["/unevaluatedItems"]),
            # Each that refuses the value it is a part of, in the order the schemas apply.
            (
                {"allOf": [{"const": {"a": 1}}, {"enum": [{}]}]},
                {"a": 2},
                "a",
                ["0/const", "1/enum"],
            ),
            # The nearest value refused whole, and none where a keyword reads the part itself.
            (
                {"const": {"a": {"b": 1}}, "properties": {"a": {"const": {"b": 1}}}},
                {"a": {"b": 2}},
                "ab",
                ["/properties/a/const"],
            ),
            (
                {"const": {"a": 1}, "properties": {"a": {"type": "string"}}},
                {"a": 2},
                "a",
                ["/properties/a/type"],
            ),
            # A constant that holds made no failure, nor does a schema of no keyword.
            ({"const": {"a": 1}, "maxProperties": 0}, {"a": 1}, "a", []),
            ({"properties": {"a": True}}, {"a": {"b": 1}}, "ab", []),
        ],
    )
    def test_a_part_of_a_value_read_whole_is_named_by_the_keyword_reading_it(
        self, schema: dict[str, Any], value: object, path: Sequence[object], named: list[str]
    ):
        # valgebra's path enters a constant and a value left unevaluated, where no keyword is.
        failed = [where for _, where in Compiler(schema).keywords_failed(value, path)]
        assert failed == [f"/allOf/{at}" if at[0] != "/" else at for at in named]
        for keyword, where in Compiler(schema).keywords_failed(value, path):
            assert where.endswith(f"/{keyword}")

    def test_a_step_neither_a_key_nor_an_index_reaches_no_subschema(self):
        # No JSON object holds a key that is no string, and valgebra's path names a key by
        # its text; a caller's own path holding one reads no keyword.
        compiler = Compiler({"additionalProperties": False})
        assert compiler.keywords_failed({None: 1}, (None,)) == []

    def test_a_location_in_a_resource_with_an_absolute_uri_is_located_there_too(self):
        # A failure past a reference into a resource with an absolute `$id` carries the
        # dereferenced location, its canonical URI and a fragment (draft 2020-12, 12.3.2).
        joint = {"$id": "joint", "maximum": 1.5}
        schema = {
            "$id": "https://example.com/arm",
            "properties": {"pos": {"$ref": "joint"}, "a%b": {"maximum": 0}},
            "$defs": {"joint": joint},
        }
        compiler = Compiler(schema)
        with pytest.raises(ValidationError) as refused:
            compiler.compile(schema).validate({"pos": 2, "a%b": 1})
        located = {
            failure["path"]: compiler.located(failure, {"pos": 2, "a%b": 1})
            for failure in refused.value.errors
        }
        assert located[("pos",)]["keywordLocation"] == "/properties/pos/$ref/maximum"
        assert located[("pos",)]["absoluteKeywordLocation"] == "https://example.com/joint#/maximum"
        assert located[("a%b",)]["absoluteKeywordLocation"] == (
            "https://example.com/arm#/properties/a%25b/maximum"
        )
        assert "absoluteKeywordLocation" not in self._located_dict(self.ARM, {"pos": 9.0})

    def test_a_location_is_walked_once_a_compiler(self, monkeypatch: pytest.MonkeyPatch):
        # `located` and `at` read one walk of a location: what it reads is fixed for the
        # compiler's life.
        schema = {
            "$id": "https://example.com/arm",
            "properties": {"pos": {"$ref": "joint"}},
            "$defs": {"joint": {"$id": "joint", "maximum": 1.5}},
        }
        compiler = Compiler(schema)
        with pytest.raises(ValidationError) as refused:
            compiler.compile(schema).validate({"pos": 2})
        walks: list[str] = []
        walk = Compiler._walk

        def counted(self: Compiler, location: str) -> tuple[object, str | None, bool]:
            walks.append(location)
            return walk(self, location)

        monkeypatch.setattr(Compiler, "_walk", counted)
        failure = refused.value.errors[0]
        first, second = (compiler.located(failure, {"pos": 2}) for _ in range(2))
        assert first == second
        assert first["absoluteKeywordLocation"] == "https://example.com/joint#/maximum"
        assert compiler.at("/properties/pos/$ref/maximum") == {"$id": "joint", "maximum": 1.5}
        assert walks == ["/properties/pos/$ref/maximum"]

    def test_a_compiler_keeps_the_locations_its_document_bounds(self):
        # A location entering a reference's target twice runs through a recursion as deep as
        # a value goes, so it is walked again rather than kept: the locations a compiler keeps
        # are as many as the document's paths, whatever values its failures came from.
        node = {
            "properties": {
                "and": {"items": {"$ref": "#/$defs/node"}},
                "or": {"items": {"$ref": "#/$defs/node"}},
                "v": {"type": "integer"},
            },
        }
        schema = {"properties": {"f": {"$ref": "#/$defs/node"}}, "$defs": {"node": node}}
        compiler = Compiler(schema)
        once = "/properties/f/$ref/properties/v/type"
        assert compiler.at(once) == {"type": "integer"}
        for path in itertools.product(("and", "or"), repeat=6):
            steps = "".join(f"/properties/{name}/items/$ref" for name in path)
            assert compiler.at(f"/properties/f/$ref{steps}/properties/v/type") == {
                "type": "integer"
            }
        assert list(compiler._walks) == [once]

    def test_a_failure_is_named_by_asking_the_keywords_its_code_is_of_first(self):
        schema = {"type": "string", "title": "t", "$id": "u:x", "pattern": "^a", "maxLength": 2}
        for value, named in (("b", "pattern"), ("aaa", "maxLength"), (1, "type")):
            compiler = Compiler(schema)
            with pytest.raises(ValidationError) as refused:
                compiler.compile(schema).validate(value)
            assert compiler.located(refused.value.errors[0], value)["keyword"] == named
            assert {part for _, part, _ in compiler._parted} == {named}
        # Every keyword is asked where all are to be named, but one that refuses nothing.
        compiler = Compiler(schema)
        failed = compiler.keywords_failed("bbb", ())
        assert failed == [("pattern", "/pattern"), ("maxLength", "/maxLength")]
        assert {part for _, part, _ in compiler._parted} == {"type", "pattern", "maxLength"}

    def test_a_schema_that_is_true_is_named_by_no_applicator(self):
        schema = {"properties": {"a": True}, "patternProperties": {"^a": False}}
        failed = Compiler(schema).keywords_failed({"a": 1}, ("a",))
        assert failed == [("patternProperties", "/patternProperties/^a")]

    def test_a_failure_no_keyword_of_its_code_made_is_named_by_the_first_that_refuses(self):
        schema = {"type": "object", "propertyNames": {"pattern": "^a"}, "pattern": "^b"}
        compiler = Compiler(schema)
        failure = {"code": "string_pattern_mismatch", "path": ("b",)}
        assert compiler.located(failure, {"b": 1})["keyword"] == "propertyNames"

    def test_the_keywords_that_refuse_a_value_come_before_the_ones_that_refuse_its_name(self):
        named = {"propertyNames": {"maxLength": 0}, "additionalProperties": {"type": "string"}}
        assert Compiler(named).keywords_failed({"b": 1}, ("b",)) == [
            ("type", "/additionalProperties/type"),
            ("propertyNames", "/propertyNames"),
        ]

    def test_a_failure_of_a_code_another_keyword_makes_is_named_by_the_one_that_refuses(self):
        compiler = Compiler({"type": "array", "contains": {"type": "integer"}})
        with pytest.raises(ValidationError) as refused:
            compiler.compile(compiler.root).validate(["a"])
        found = compiler.located(refused.value.errors[0], ["a"])
        assert found["code"] == "unexpected_match"
        assert found["keywordLocation"] == "/contains"

    def test_one_keyword_of_two_schemas_is_asked_of_each(self):
        schema = {"allOf": [{"contains": {"type": "string"}}, {"contains": {"type": "integer"}}]}
        assert Compiler(schema).keywords_failed([1], ()) == [("contains", "/allOf/0/contains")]

    def test_a_relative_identifier_on_the_path_is_resolved_against_the_one_around_it(self):
        schema = {
            "$id": "http://e/a/",
            "$defs": {"c": {"$id": "http://e/a/b/c", "type": "integer"}},
            "properties": {"x": {"$id": "b/", "$ref": "c"}},
        }
        failed = Compiler(schema).keywords_failed({"x": "s"}, ("x",))
        assert failed == [("type", "/properties/x/$ref/type")]

    @pytest.mark.parametrize(
        ("schema", "value", "step", "named"),
        [
            (
                {"propertyNames": {"maxLength": 0}, "unevaluatedProperties": False},
                {"b": 1},
                "b",
                ["propertyNames", "unevaluatedProperties"],
            ),
            ({"const": ["a"], "unevaluatedItems": False}, ["b"], 0, ["unevaluatedItems"]),
        ],
        ids=["a key", "an item"],
    )
    def test_a_part_left_unevaluated_is_named_by_the_keyword_that_refuses_it(
        self, schema, value, step, named
    ):
        failed = Compiler(schema).keywords_failed(value, (step,))
        assert failed == [(keyword, f"/{keyword}") for keyword in named]

    @pytest.mark.parametrize(
        ("beside", "named"),
        [
            ({}, True),
            ({"allOf": [{"$ref": "#/$defs/a"}]}, True),
            ({"allOf": [True]}, True),
            ({"not": {"properties": {"x": {"type": "string"}}, "required": ["x"]}}, True),
            ({"allOf": [{"patternProperties": {"^y": True}}]}, True),
            ({"$ref": "#/$defs/b"}, True),
            # Each of these evaluates the key, or may.
            ({"properties": {"a": {"type": "integer"}, "x": True}}, False),
            ({"$ref": "#/$defs/x"}, False),
            ({"$dynamicRef": "#/$defs/x"}, False),
            ({"allOf": [{"unevaluatedProperties": True}]}, False),
            ({"allOf": [{"additionalProperties": True}]}, False),
            ({"allOf": [{"patternProperties": {"^x": True}}]}, False),
            ({"anyOf": [{"$ref": "#/$defs/x"}, {"required": ["z"]}]}, False),
            ({"oneOf": [{"$ref": "#/$defs/x"}, {"required": ["z"]}]}, False),
            ({"if": {"$ref": "#/$defs/x"}}, False),
            ({"if": {"required": ["x"]}, "then": {"$ref": "#/$defs/x"}}, False),
            ({"if": {"required": ["z"]}, "else": {"$ref": "#/$defs/x"}}, False),
            ({"dependentSchemas": {"x": {"$ref": "#/$defs/x"}}}, False),
        ],
    )
    def test_a_key_nothing_evaluates_is_named_whatever_else_the_object_fails(self, beside, named):
        schema = {
            "properties": {"a": {"type": "integer"}},
            "unevaluatedProperties": False,
            "$defs": {
                "a": {"properties": {"a": {"type": "integer"}}, "required": ["a"]},
                "x": {"properties": {"x": {"type": "integer"}}},
                "b": {"allOf": [{"properties": {"a": True}}]},
            },
            **beside,
        }
        compiler = Compiler(schema)
        found = [("unevaluatedProperties", "/unevaluatedProperties")] if named else []
        assert compiler.keywords_failed({"a": "s", "x": 2}, ("x",)) == found
        # And the package names it beside an object that fails by it alone.
        package = jsonschema.Draft202012Validator(schema)
        alone = [error.validator for error in package.iter_errors({"a": 1, "x": 2})]
        assert alone == (["unevaluatedProperties"] if named else [])

    @pytest.mark.parametrize(
        ("beside", "named"),
        [
            ({}, True),
            ({"allOf": [{"prefixItems": [True]}]}, True),
            ({"allOf": [{"prefixItems": [True, True]}]}, False),
            ({"allOf": [{"items": True}]}, False),
            ({"allOf": [{"unevaluatedItems": True}]}, False),
            ({"contains": {"type": "integer"}}, False),
        ],
    )
    def test_an_item_nothing_evaluates_is_named_whatever_else_the_array_fails(self, beside, named):
        schema = {"prefixItems": [{"type": "string"}], "unevaluatedItems": False, **beside}
        found = [("unevaluatedItems", "/unevaluatedItems")] if named else []
        assert Compiler(schema).keywords_failed([1, 2], (1,)) == found

    def test_a_reference_in_place_is_followed_once_from_each_resource(self):
        ring = {"allOf": [{"$ref": "#/$defs/b"}]}
        schema = {"unevaluatedProperties": False, "$defs": {"a": ring, "b": {"$ref": "#/$defs/a"}}}
        compiler = Compiler(schema)
        assert not compiler._may_evaluate({"$ref": "#/$defs/a"}, "", "x")
        held = {
            "$id": "http://e/a/",
            "allOf": [{"$id": "b/", "$ref": "c"}],
            "unevaluatedProperties": False,
            "$defs": {"c": {"$id": "b/c", "properties": {"x": True}}},
        }
        assert Compiler(held)._may_evaluate(held, "http://e/a/", "x")

    def test_a_key_that_is_missing_is_named_by_the_object_that_lacks_it_alone(self):
        schema = {"required": ["k"], "properties": {"a": {"required": ["k"]}}}
        failed = Compiler(schema).keywords_failed({"a": {}}, ("a", "k"))
        assert failed == [("required", "/properties/a/required")]

    def test_a_failure_inside_a_constant_is_located_at_it(self):
        schema = {"properties": {"a": {"const": {"b": 1}}}}
        compiler = Compiler(schema)
        with pytest.raises(ValidationError) as refused:
            compiler.compile(schema).validate({"a": {"b": 2}})
        found = compiler.located(refused.value.errors[0], {"a": {"b": 2}})
        assert found["path"] == ("a", "b")
        assert found["keywordLocation"] == "/properties/a/const"

    def test_a_failure_is_named_by_one_walk_of_the_schemas_on_its_path(self, monkeypatch):
        schema = {"type": "integer"}
        value: object = "x"
        for _ in range(5):
            schema, value = {"type": "object", "properties": {"a": schema}}, {"a": value}
        entered = []
        children = Compiler._children_at
        monkeypatch.setattr(
            Compiler, "_children_at", lambda *read: entered.append(read[2]) or children(*read)
        )
        compiler = Compiler(schema)
        assert compiler.keywords_failed(value, ("a",) * 5)[0][0] == "type"
        assert entered == ["a"] * 5
        # A part of a value read whole is named from the same walk.
        entered.clear()
        whole = Compiler({"properties": {"a": {"const": {"b": 1}}}})
        assert whole.keywords_failed({"a": {"b": 2}}, ("a", "b")) == [
            ("const", "/properties/a/const")
        ]
        assert entered == ["a", "b"]

    @pytest.mark.parametrize("tagged", [True, False], ids=["tags", "no-tags"])
    def test_a_failure_deep_in_a_recursion_reads_as_many_schemas_a_level(self, monkeypatch, tagged):
        # Every branch refuses the value at each level and holds a reference to them all, so a
        # walk of each branch would read three times as many at each level as at the one above. A
        # level is the union, and each branch told and its reference back to the union.
        def node(place: int) -> dict[str, Any]:
            own = {"k": {"const": f"k{place}"}} if tagged else {f"o{place}": {"type": "string"}}
            fields = {**own, "next": {"$ref": "#"}, "v": {"type": "integer"}}
            return {"type": "object", "properties": fields}

        read = []
        children = Compiler._children_at
        monkeypatch.setattr(
            Compiler, "_children_at", lambda *asked: read.append(asked[2]) or children(*asked)
        )
        compiler = Compiler({"anyOf": [node(0), node(1), node(2)]})
        counts = []
        for depth in (4, 8, 12):
            value: dict[str, Any] = {"k": "k1", "v": "x"}
            for _ in range(depth):
                value = {"k": "k1", "next": value}
            read.clear()
            path = ("next",) * depth + ("v",)
            assert compiler.keywords_failed(value, path)[0][0] == "type"
            counts.append(len(read))
        assert counts[1] - counts[0] == counts[2] - counts[1] == (12 if tagged else 28)

    @pytest.mark.parametrize("keyword", ["anyOf", "oneOf"])
    @pytest.mark.parametrize("turned", [False, True], ids=["first", "last"])
    def test_a_failure_of_a_tagged_union_is_named_by_the_branch_of_its_tag(self, keyword, turned):
        # A turn past its bound is under the bound a walk has, whichever branch stands first.
        turn = {"properties": {"type": {"const": "turn"}, "speed": {"maximum": 0.3}}}
        walk = {"properties": {"type": {"enum": ["walk", "run"]}, "speed": {"maximum": 1.5}}}
        spelled = {
            "each": ([turn, walk], "", ""),
            "a reference": ([{"$ref": "#/$defs/t"}, {"$ref": "#/$defs/w"}], "/$ref", "/$ref"),
            "a conjunction": ([{"allOf": [turn]}, {"allOf": [{}, walk]}], "/allOf/0", "/allOf/1"),
            "a union": (
                [{"anyOf": [turn, {"properties": {"type": {"const": "stop"}}}]}, walk],
                "/anyOf/0",
                "",
            ),
        }
        places = (1, 0) if turned else (0, 1)
        for branches, *inside in spelled.values():
            placed = branches[::-1] if turned else branches
            schema = {"$defs": {"t": turn, "w": walk}, "type": "object", keyword: placed}
            for at, tag, under in zip(places, ("turn", "walk"), inside, strict=True):
                value = {"type": tag, "speed": 9}
                compiler, failure = _failed(schema, value)
                assert failure["path"] == ("speed",)
                location = f"/{keyword}/{at}{under}/properties/speed/maximum"
                assert compiler.located(failure, value)["keywordLocation"] == location
                assert compiler.keywords_failed(value, ("speed",)) == [("maximum", location)]

    def test_a_tag_no_branch_holds_is_named_by_each(self):
        kinds = [{"properties": {"type": {"const": kind}, "n": {"type": "null"}}} for kind in "ab"]
        compiler = Compiler({"type": "object", "oneOf": kinds})
        refusing = [("const", f"/oneOf/{at}/properties/type/const") for at in range(2)]
        assert compiler.keywords_failed({"type": "c"}, ("type",)) == refusing
        assert compiler.keywords_failed({"type": "a", "n": 1}, ("type",)) == refusing[1:]
        nulls = [("type", f"/oneOf/{at}/properties/n/type") for at in range(2)]
        assert compiler.keywords_failed({"type": "c", "n": 1}, ("n",)) == nulls
        assert compiler.keywords_failed({"n": 1}, ("n",)) == nulls
        assert compiler.keywords_failed({"type": "b", "n": 1}, ("n",)) == nulls[1:]

    @pytest.mark.parametrize(
        ("schema", "value", "union"),
        [
            ({"oneOf": [_tagged("a"), _tagged("b")]}, {"on": "x"}, "/oneOf"),
            ({"anyOf": [_tagged("a"), _tagged("b"), _tagged("c")]}, {"on": "x"}, "/anyOf"),
            # A tag listed by an `enum`, beside a `type` that refuses it first, or of another kind.
            ({"oneOf": [_tagged(enum=["a", "b"]), _tagged("b")]}, {"on": "x"}, "/oneOf"),
            (
                {"oneOf": [_tagged("a", type="string"), _tagged("b", type="string")]},
                {"on": 7},
                "/oneOf",
            ),
            # A tag listed by the words of a `pattern`.
            (
                {"oneOf": [_tagged(type="string", pattern="^(a|b)$"), _tagged("c")]},
                {"on": "x"},
                "/oneOf",
            ),
            # Below a path, under a reference, in an `allOf` and in a union of unions.
            (
                {"items": {"properties": {"e": {"oneOf": [_tagged("a"), _tagged("b")]}}}},
                [{"e": {"on": "x"}}],
                "/items/properties/e/oneOf",
            ),
            (
                {"oneOf": [{"$ref": "#/$defs/A"}, _tagged("b")], "$defs": {"A": _tagged("a")}},
                {"on": "x"},
                "/oneOf",
            ),
            ({"oneOf": [{"allOf": [_tagged("a")]}, _tagged("b")]}, {"on": "x"}, "/oneOf"),
            (
                {"oneOf": [{"anyOf": [_tagged("a"), _tagged("b")]}, _tagged("c")]},
                {"on": "x"},
                "/oneOf",
            ),
            (
                {"properties": {"on": {"oneOf": [{"const": "a"}, {"const": "b"}]}}},
                {"on": "x"},
                "/properties/on/oneOf",
            ),
        ],
    )
    def test_a_tag_of_no_branch_is_located_at_the_union(self, schema, value, union):
        """Each branch asks for one tag and the union for any, so its own keyword refuses it."""
        compiler, failure = _failed(schema, value)
        told = compiler.located(failure, value)
        assert (told["keyword"], told["keywordLocation"]) == (union.rpartition("/")[2], union)

    @pytest.mark.parametrize(
        ("schema", "value", "location"),
        [
            # The one branch left by the report, and what every branch asks alike.
            (
                {"oneOf": [_tagged("a"), _tagged(type="integer")]},
                {"on": "x"},
                "/oneOf/1/properties/on/type",
            ),
            (
                {"oneOf": [_tagged("a"), {**_tagged("a"), "required": ["on", "at"]}]},
                {"on": "x"},
                "/oneOf/0/properties/on/const",
            ),
            (
                {"anyOf": [_tagged("a"), {**_tagged(enum=["a"]), "required": ["on", "at"]}]},
                {"on": "x"},
                "/anyOf/0/properties/on/const",
            ),
            # A union no `type` confines to objects is reported by its first branch alone.
            (
                {"oneOf": [{"properties": {"on": {"const": one}}} for one in "ab"]},
                {"on": "x"},
                "/oneOf/0/properties/on/const",
            ),
            # Two tags that disagree, whose value the other branches' constants hold.
            (
                {
                    "oneOf": [
                        {"type": "object", "properties": {"on": {"const": on}, "k": {"const": k}}}
                        for on, k in (("a", 1), ("b", 2), ("c", 2))
                    ]
                },
                {"on": "a", "k": 2},
                "/oneOf/0/properties/k/const",
            ),
            # The constants of the whole object, which list no tag of it.
            (
                {"oneOf": [{"const": {"on": "a"}}, {"const": {"on": "b"}}]},
                {"on": "x"},
                "/oneOf/0/const",
            ),
            # The tag's own schema, which lists every tag the union below it does.
            (
                {"properties": {"on": {"enum": ["a", "b"], "anyOf": [{"const": c} for c in "ab"]}}},
                {"on": "x"},
                "/properties/on/enum",
            ),
            # No union: an `allOf`, a property named as one, whatever stands below it.
            (
                {"properties": {"on": {"allOf": [{"const": "a"}, {"const": "b"}]}}},
                {"on": "x"},
                "/properties/on/allOf/0/const",
            ),
            (
                {
                    "$defs": {"ab": {"enum": ["a", "b"]}},
                    "oneOf": [_named_any_of({"const": 1}), _named_any_of({"const": 2})],
                },
                {"anyOf": "x"},
                "/oneOf/0/properties/anyOf/allOf/0/const",
            ),
            (
                {
                    "$defs": {"t": {"allOf": [{"const": "a"}, {"enum": ["a", "b"]}]}},
                    "oneOf": [
                        {**_tagged(**{"$ref": "#/$defs/t"}), "maxProperties": n} for n in (1, 2)
                    ],
                },
                {"on": "x"},
                "/oneOf/0/properties/on/$ref/allOf/0/const",
            ),
            # An `allOf` inside the one branch that is told.
            (
                {
                    "anyOf": [
                        {"properties": {"on": {"allOf": [{"const": "a"}, {"enum": ["a", "b"]}]}}},
                        {"type": "null"},
                    ]
                },
                {"on": "x"},
                "/anyOf/0/properties/on/allOf/0/const",
            ),
        ],
    )
    def test_a_constant_of_one_branch_is_located_in_it(self, schema, value, location):
        compiler, failure = _failed(schema, value)
        told = compiler.located(failure, value)
        assert told["keywordLocation"] == location

    def test_a_constant_that_holds_the_value_is_of_no_union_that_refuses_it(self):
        """The other branch fails elsewhere, so what refuses the value is one constant, `"a"`."""
        both = {"allOf": [{"const": "a"}, {"const": "b"}]}
        long = {"type": "string", "minLength": 2}
        asked = ((long, {"type": "integer"}), ({"const": "c"}, both), (long, {"const": "a"}))
        branches = [
            {"type": "object", "properties": {"q": q, "p": p}, "required": ["q"]} for q, p in asked
        ]
        schema, value = {"anyOf": branches}, {"p": "b"}
        compiler = Compiler(schema)
        with pytest.raises(ValidationError) as refused:
            compiler.compile(schema).validate(value)
        told = {one["path"]: one for one in compiler.failures(refused.value, value)}
        assert told[("p",)]["keywordLocation"] == "/anyOf/1/properties/p/allOf/0/const"

    def test_a_tag_of_no_branch_is_worded_by_its_tags(self):
        schema = {"$id": "https://a.test/u", "anyOf": [_tagged("a"), _tagged("b")]}
        value = {"on": "x"}
        compiler, failure = _failed(schema, value)
        told = compiler.located(failure, value)
        assert told["absoluteKeywordLocation"] == "https://a.test/u#/anyOf"
        assert compiler.at("/anyOf") is schema
        assert admitted({"anyOf": schema["anyOf"]}) is None
        assert compiler.reworded(told)["expected"] == "one of: the literal 'a', the literal 'b'"
        # One object among other kinds is told from them by its kind.
        assert admitted({"anyOf": [_tagged("a"), {"type": "null"}]}) == ["an object", "null"]

    def test_a_tag_is_what_an_object_and_its_branches_list_for_it(self):
        # `b` is listed beside a union whose branches list `a` and `c` alone.
        kind = {"properties": {"kind": {"enum": ["a", "b", "c"]}, "n": {"type": "null"}}}
        inner = [{"properties": {"kind": {"const": one}}} for one in "ac"]
        other = {"properties": {"kind": {"const": "b"}, "n": {"type": "null"}}}
        compiler = Compiler({"anyOf": [{**kind, "anyOf": inner}, other]})
        for held, at in (("a", 0), ("b", 1), ("c", 0)):
            failed = compiler.keywords_failed({"kind": held, "n": 1}, ("n",))
            assert failed == [("type", f"/anyOf/{at}/properties/n/type")]
        # What the object lists narrows what they do: it holds `c`, and no `a`.
        kind["properties"]["kind"] = {"enum": ["b", "c"]}
        other["properties"]["kind"] = {"const": "a"}
        compiler = Compiler({"anyOf": [{**kind, "anyOf": inner}, other]})
        for held, at in (("a", 1), ("c", 0)):
            failed = compiler.keywords_failed({"kind": held, "n": 1}, ("n",))
            assert failed == [("type", f"/anyOf/{at}/properties/n/type")]
        # A key one inner branch leaves free is no tag of theirs.
        for free in ([inner[0], {}], [{}, inner[0]]):
            several = Compiler(
                {"anyOf": [{"properties": {"n": {"type": "null"}}, "anyOf": free}, other]}
            )
            assert len(several.keywords_failed({"kind": "b", "n": 1}, ("n",))) == 2

    def test_a_key_named_as_the_tag_further_in_is_told_by_the_tag(self):
        body = {"properties": {"kind": {"type": "null"}}}
        kinds = [{"properties": {"kind": {"const": one}, "body": body}} for one in "ab"]
        value = {"kind": "b", "body": {"kind": 1}}
        failed = Compiler({"anyOf": kinds}).keywords_failed(value, ("body", "kind"))
        assert failed == [("type", "/anyOf/1/properties/body/properties/kind/type")]

    def test_two_tags_that_disagree_leave_the_branch_to_its_report(self):
        def one(kind: str, size: int) -> dict[str, Any]:
            fields = {"kind": {"const": kind}, "size": {"const": size}, "n": {"type": "null"}}
            return {"properties": fields}

        compiler = Compiler({"type": "object", "anyOf": [one("a", 1), one("b", 2), one("c", 3)]})
        nulls = [("type", f"/anyOf/{at}/properties/n/type") for at in range(3)]
        for kind, size, told in (("a", 1, nulls[:1]), ("c", 9, nulls[2:]), ("z", 2, nulls[1:2])):
            value = {"kind": kind, "size": size, "n": 0}
            assert compiler.keywords_failed(value, ("n",)) == told
        assert compiler.keywords_failed({"kind": "a", "size": 2, "n": 0}, ("n",)) == nulls

    def test_the_values_a_schema_lists_are_read_off_its_text_as_off_its_outline(self):
        rng = random.Random("listed")
        held = [
            *({"const": "a"}, {"const": 1}, {"enum": ["a", "b", 1.0]}, {"enum": []}, {"const": []}),
            *({"type": "string", "pattern": "^(a|b)$"}, {"type": "string", "pattern": "a"}, True),
            *(
                {"type": "string"},
                {"$ref": "https://e.example/#/$defs/b"},
                {"$ref": "https://e.example/#/$defs/free"},
                False,
                {},
            ),
            *({"allOf": [{"const": "a"}]}, {"anyOf": [{"const": "a"}, {"const": "b"}]}),
            *(
                {"oneOf": [{"const": True}, {"type": "null"}]},
                {"$ref": "https://e.example/#/$defs/b", "const": "a"},
            ),
        ]
        defs: dict[str, Any] = {"b": {"enum": ["b", "c"]}, "free": {}}
        one = "https://e.example/#/$defs/o"
        defs["o"] = {"properties": {"k": {"const": "a"}}}
        inner = {"$id": "x", "$defs": {"in": {"const": "in"}}, "properties": {}}
        inner["properties"]["k"] = {"$ref": "#/$defs/in"}
        listing = 0
        for _ in range(600):
            keys = rng.sample("klmn", rng.randrange(4))
            beside = rng.choice(({}, {}, {"required": keys}, {"$ref": one}, inner))
            fields = {"properties": {key: rng.choice(held) for key in keys}, **beside}
            branch = rng.choice((fields, fields, fields, True, False, {"$ref": one}, {}))
            compiler = Compiler({"$id": "https://e.example/", "$defs": defs, "anyOf": [branch]})
            listed = compiler._listed_at(branch, compiler._root_base)
            assert listed == compiler._tags(compiler.outline(branch, compiler._root_base))
            listing += bool(listed)
        assert listing > 200

    @pytest.mark.parametrize("keyword", ["anyOf", "oneOf"])
    def test_a_branch_the_tag_names_is_compiled_and_no_other(self, monkeypatch, keyword):
        compile_at, compiled = Compiler._compile_at, []
        monkeypatch.setattr(
            Compiler, "_compile_at", lambda c, s, b: (compiled.append(s), compile_at(c, s, b))[1]
        )
        kinds = [
            {"properties": {"kind": {"const": one}, "n": {"type": "null"}, "o": {}}}
            for one in range(schema_module._ASKED_ALONE + 1)
        ]
        compiler = Compiler({"type": "object", keyword: kinds})
        null = {"type": "null"}
        failing = [("type", f"/{keyword}/1/properties/n/type")]
        for _ in range(2):
            assert compiler.keywords_failed({"kind": 1, "n": 1}, ("n",)) == failing
            assert compiled == [kinds[1], null]
        assert compiler.keywords_failed({"kind": 1, "n": None}, ("n",)) == []
        # With no tag to tell one, a few branches compiled already are each asked, and else the
        # union of them all is, compiled once.
        few = Compiler({"type": "object", keyword: kinds[1:]})
        few.keywords_failed({"n": 1}, ("n",))
        assert compiled[2:] == [{"anyOf": kinds[1:]}, *[null] * 4]
        compiled.clear()
        for asked, wholes in ((kinds[1:], 0), (kinds, 1)):
            compiler = Compiler({"type": "object", keyword: asked})
            for one in asked:
                kind = one["properties"]["kind"]["const"]
                assert compiler.keywords_failed({"kind": kind, "n": 1}, ("n",))
            compiled.clear()
            for _ in range(2):
                assert len(compiler.keywords_failed({"n": 1}, ("n",))) == len(asked)
                assert compiler.keywords_failed({"n": None}, ("n",)) == []
            assert compiled == [{"anyOf": asked}] * wholes
        # Asked one by one, a branch that holds leaves the failures of the others out.
        last = {**kinds[1], "properties": {**kinds[1]["properties"], "n": {"type": "string"}}}
        compiler = Compiler({"type": "object", keyword: [kinds[0], last]})
        for kind in (0, 1):
            assert compiler.keywords_failed({"kind": kind, "n": 1}, ("n",))
        for value in (None, "a"):
            assert compiler.keywords_failed({"n": value}, ("n",)) == []
        assert len(compiler.keywords_failed({"n": 1}, ("n",))) == 2

    def test_the_tags_of_a_union_are_read_once_and_a_union_compiled_is_asked(self, monkeypatch):
        listed_at, holds, listed, asked = Compiler._listed_at, Compiler._holds, [], []
        monkeypatch.setattr(
            Compiler, "_listed_at", lambda c, s, b: (listed.append(s), listed_at(c, s, b))[1]
        )
        monkeypatch.setattr(Compiler, "_holds", lambda *a: (asked.append(a[2]), holds(*a))[1])
        null = {"type": "null"}
        kinds = [{"properties": {"kind": {"const": one}, "n": null}} for one in "ab"]
        compiler = Compiler({"type": "object", "anyOf": kinds})
        for _ in range(2):
            assert compiler.keywords_failed({"kind": "a", "n": 1}, ("n",))
        assert listed == kinds
        # Neither branch is kept, then both are and the union is: it is asked, being one check.
        for kind in ("", "b", ""):
            asked.clear()
            assert compiler.keywords_failed({"kind": kind, "n": 1}, ("n",))
        assert asked[0] == "a branch of anyOf"

    def test_a_branch_no_schema_may_be_tells_no_tag(self):
        # Compiled, each is refused; asked directly, the walk passes the union over.
        good = {"properties": {"kind": {"const": "a"}, "n": {"type": "null"}}}
        for bad in ({"properties": 3}, {"properties": {"kind": 3}}, {"$ref": "#/nowhere"}):
            compiler = Compiler({"type": "object", "anyOf": [good, bad]})
            assert compiler.keywords_failed({"kind": "a", "n": 1}, ("n",)) == []

    def test_a_key_some_branches_leave_free_is_no_tag(self):
        free = {"properties": {"n": {"type": "null"}}}
        kinds = [{"properties": {"type": {"const": "a"}, "n": {"type": "null"}}}, free]
        compiler = Compiler({"type": "object", "anyOf": kinds})
        assert compiler.keywords_failed({"type": "c", "n": 1}, ("n",)) == [
            ("type", f"/anyOf/{at}/properties/n/type") for at in range(2)
        ]

    def test_a_failure_of_a_union_with_no_tag_is_named_by_the_branch_that_makes_it(self):
        # Each branch refuses the key, and the report is of the one whose own refusal it is.
        texts = {"properties": {"a": {"type": "string"}, "b": {"type": "integer"}}}
        lists = {"properties": {"a": {"type": "array"}, "c": {"type": "integer"}}}
        value = {"a": 3, "b": "x"}
        for branches, at in (([texts, lists], 1), ([lists, texts], 0)):
            compiler, failure = _failed({"type": "object", "anyOf": branches}, value)
            assert (failure["path"], failure["code"]) == (("a",), "list_type")
            assert compiler.located(failure, value)["keywordLocation"] == (
                f"/anyOf/{at}/properties/a/type"
            )
            # A failure in the schema's words is of the branch it was of before.
            assert compiler.located(compiler.reworded(failure), value)["keywordLocation"] == (
                f"/anyOf/{at}/properties/a/type"
            )
            # One a caller kept without the set it names is told by its path and its code.
            bare = {key: held for key, held in failure.items() if key != "expected"}
            assert compiler.located(bare, value)["keyword"] == "type"

    @pytest.mark.parametrize(
        ("schema", "value", "said"),
        [
            ({"uniqueItems": True}, ["a", "a"], "uniqueItems"),
            ({"multipleOf": 0.1}, 0.25, "multipleOf"),
            ({"multipleOf": 2**60}, 3, "multipleOf"),
            ({"contains": _INT, "minContains": 2}, [1, "a"], "contains"),
            ({"propertyNames": {"not": {"pattern": "a"}}}, {"a": 1}, "propertyNames"),
            ({"format": "email"}, "a@", "format 'email'"),
            ({"x-even": True}, 3, "x-even"),
        ],
        ids=lambda case: case if isinstance(case, str) else "",
    )
    def test_a_predicate_is_named_by_the_keyword_it_reads(self, schema, value, said):
        even = Keyword("number", lambda number, _: number % 2 == 0)
        compiler = Compiler(schema, assert_format=True, keywords={"x-even": even})
        with pytest.raises(ValidationError) as refused:
            compiler.compile(schema).validate(value)
        assert f"a passing {said}" in str(refused.value)
        assert "<" not in str(refused.value).replace("<=", "")

    def test_a_predicate_past_valgebras_limit_is_named_by_the_keyword_it_reads(self):
        fields = {"patternProperties": {"^a": _INT}}
        either = {"oneOf": [_INT, {"minimum": 2}]}
        for schema, value, keyword, options in (
            (fields, {"a": "x"}, "patternProperties", {"by_clauses": False, "by_predicate": False}),
            (either, 3, "oneOf", {"by_clauses": True, "by_predicate": True}),
        ):
            compiler = Compiler(schema).replace(**options)
            with pytest.raises(ValidationError, match=f"a passing {keyword}"):
                compiler.compile(compiler.root).validate(value)

    def test_a_definition_is_checked_by_one_predicate_whichever_reading_built_it(self):
        named = {"$ref": "#/$defs/n", "$defs": {"n": {"maxLength": 41}}}
        read = Compiler(named)
        read.compile(named)
        flags = {"by_clauses": False, "by_predicate": True}
        fresh, again = (one.replace(**flags).compile(named) for one in (Compiler(named), read))
        assert fresh.relation_to(again) == "subset"

    def test_a_compiler_compiles_each_part_it_asks_a_value_of_once(self):
        # A failure is named by asking the value of parts of each schema object, one keyword
        # beside those it depends on, an `if`, the branches of an `anyOf` and each: as many as the
        # document has keywords, whatever values its failures came from. Kept for each value, a
        # part grew a held compiler with every failure it named.
        schema = {
            "properties": {
                "t": {"oneOf": [{"const": 1}, {"type": "array", "items": {"minimum": 0}}]},
                "u": {"if": {"type": "string"}, "then": {"minLength": 3}, "else": {"minimum": 0}},
                "w": {"prefixItems": [{}], "items": {"type": "null"}},
            },
            "patternProperties": {"^x-": {"multipleOf": 2}},
            "additionalProperties": {"type": "string"},
            "propertyNames": {"maxLength": 6},
        }
        compiler = Compiler(schema)
        validator = compiler.compile(schema)

        def named(n: int) -> list[object]:
            values: list[dict[str, Any]] = [
                {"t": [-n]},
                {"t": f"{n}"},
                {"u": -n},
                {"u": "ab"[: n % 3]},
                {"w": [n, n]},
                {f"x-{n}": 2 * n + 1},
                {f"n{n}": n},
                {f"longer{n}": "a"},
            ]
            found = []
            for value in values:
                with pytest.raises(ValidationError) as refused:
                    validator.validate(value)
                found += [compiler.located(f, value).get("keyword") for f in refused.value.errors]
            return found

        first = named(1)
        assert None not in first
        # A part no keyword names has a name no keyword is.
        parts = {part for _, part, _ in compiler._parted}
        assert parts - set(SUPPORTED) == {"a branch of oneOf", "oneOf/0", "oneOf/1", "a name"}
        kept = compiler.compiled, len(compiler._shaped), len(compiler._parted)
        for n in range(2, 40):
            assert named(n) == first
        assert (compiler.compiled, len(compiler._shaped), len(compiler._parted)) == kept

    def test_a_part_the_compiler_refuses_is_refused_for_every_value(self):
        # `$ref` names nothing under the `if`, so no branch is picked and none is named, for the
        # first value asked and for those after it.
        schema = {"if": {"$ref": "#/$defs/none"}, "then": {"minimum": 3}, "maximum": 1}
        compiler = Compiler(schema)
        failure = {"path": (), "code": "union_error", "message": "m"}
        for value in (2, 5, 2):
            assert compiler.located(failure, value)["keywordLocation"] == "/maximum"
        assert compiler._parted[id(schema), "if", ""] is None

    def test_a_part_is_asked_as_the_base_around_it_reads_it(self):
        # Two resources hold one object, whose `if` names each one's own `$defs`.
        shared = {"if": {"$ref": "#/$defs/t"}, "then": {"minimum": 9}, "else": {"maximum": 0}}
        schema = {
            "properties": {
                name: {
                    "$id": f"https://example.com/{name}",
                    "$defs": {"t": {"type": kind}},
                    "properties": {"v": shared},
                }
                for name, kind in (("one", "integer"), ("two", "string"))
            }
        }
        value = {"one": {"v": 5}, "two": {"v": 5}}
        assert self._located(schema, value) == [
            (("one", "v"), "minimum", "/properties/one/properties/v/then/minimum"),
            (("two", "v"), "maximum", "/properties/two/properties/v/else/maximum"),
        ]

    def test_each_part_of_one_object_is_asked_apart(self):
        # What stands beside `additionalProperties` admits the value, and what stands beside
        # `unevaluatedProperties`, that keyword among it, does not.
        schema: dict[str, Any] = {
            "properties": {"a": {}},
            "additionalProperties": {"type": "string"},
            "unevaluatedProperties": False,
        }
        assert Compiler(schema).keywords_failed({"b": 1}, ()) == [
            ("additionalProperties", "/additionalProperties")
        ]
        # An `if` every name meets, beside a `propertyNames` one does not.
        schema = {"if": {"required": ["a"]}, "propertyNames": {"maxLength": 2}}
        assert Compiler(schema).keywords_failed({"abc": 1}, ("abc",)) == [
            ("propertyNames", "/propertyNames")
        ]

    def test_a_part_of_one_object_is_asked_apart_from_that_part_of_another(self):
        def failed(objects: list[dict[str, Any]], value: dict[str, Any]) -> list[list[str]]:
            compiler = Compiler({"properties": dict(zip("ab", objects, strict=True))})
            return [[k for k, _ in compiler.keywords_failed(value, (name,))] for name in "ab"]

        kinds = [{"type": "string"}, {"type": "integer"}]
        # The branches of `a` admit the value of `b`, whose own refuse it.
        either = [{"anyOf": [kind, {"type": "null"}]} for kind in kinds]
        assert failed(either, {"a": 1.5, "b": "x"}) == [["anyOf", "type", "type"]] * 2
        # What stands beside the keyword in `a` refuses the value of `b`, whose own admits it.
        closed = [{"properties": {"k": kind}, "additionalProperties": kinds[0]} for kind in kinds]
        value = {"a": {"k": "x", "z": 1}, "b": {"k": 1, "z": 1}}
        assert failed(closed, value) == [["additionalProperties"]] * 2

    def test_a_part_that_reads_the_dynamic_scope_is_kept_as_any_other(self):
        # The first compile of the `if` stops at its `$dynamicRef`, and starts again.
        schema = {
            "$id": "https://example.com/r",
            "$dynamicAnchor": "n",
            "if": {"properties": {"v": {"$dynamicRef": "#n"}}},
            "then": {"maxProperties": 0},
            "$defs": {"o": {"$id": "o", "$dynamicAnchor": "n", "type": "integer"}},
        }
        compiler = Compiler(schema)
        failure = {"path": (), "code": "union_error", "message": "m"}
        assert compiler.located(failure, {"a": 1})["keywordLocation"] == "/then/maxProperties"
        assert (id(schema), "if", schema["$id"]) in compiler._parted
        assert len(compiler._parted) == 2

    def test_a_read_of_the_places_stopped_halfway_keeps_none(self, monkeypatch: pytest.MonkeyPatch):
        # The map of places is kept whole or not at all: a read stopped inside it, by a
        # signal or another thread asking first, leaves the next `located` a map to read.
        schema = {
            "$id": "https://example.com/s",
            "properties": {"y": {"$ref": "#/$defs/d0"}},
            "$defs": {f"d{i}": {"properties": {"x": {"type": "integer"}}} for i in range(50)},
        }
        compiler = Compiler(schema)
        with pytest.raises(ValidationError) as refused:
            compiler.compile(schema).validate({"y": {"x": "a"}})
        escaped, calls = schema_module._escaped, itertools.count()

        def stopped(key: str) -> str:
            if next(calls) == 20:
                raise KeyboardInterrupt
            return escaped(key)

        monkeypatch.setattr(schema_module, "_escaped", stopped)
        with pytest.raises(KeyboardInterrupt):
            compiler.at("/properties/y/$ref/properties/x/type")
        monkeypatch.undo()
        located = compiler.located(refused.value.errors[0], {"y": {"x": "a"}})
        assert located["absoluteKeywordLocation"] == (
            "https://example.com/s#/$defs/d0/properties/x/type"
        )

    @staticmethod
    def _located_dict(schema: object, value: object) -> dict[str, object]:
        compiler = Compiler(schema)
        with pytest.raises(ValidationError) as refused:
            compiler.compile(schema).validate(value)
        return compiler.located(refused.value.errors[0], value)

    @pytest.mark.parametrize("name", sorted(schema_module._OVER_STRINGS))
    def test_a_format_s_set_is_built_once(self, name: str):
        # Every compiler asserting the format holds the set its pattern or its function builds.
        first = Compiler({}, assert_format=True)._format(name)
        assert Compiler({}, assert_format=True)._format(name) == first
        if name in schema_module.PREDICATES:
            assert schema_module._asked(name) is schema_module._asked(name)
        else:
            built = Validator(Annotated[str, schema_module.Regex(schema_module.LANGUAGES[name])])
            assert schema_module.written(name) == built
            assert schema_module.written(name) is schema_module.written(name)

    def test_a_format_is_named_where_the_compiler_asserts_it(self):
        # Asserted, `format` refuses as any keyword does; read as an annotation, it refuses
        # nothing and names nothing.
        schema = {"type": "object", "properties": {"at": {"type": "string", "format": "date"}}}
        asserted = Compiler(schema, assert_format=True)
        assert asserted.keywords_failed({"at": "soon"}, ("at",)) == [
            ("format", "/properties/at/format")
        ]
        assert Compiler(schema).keywords_failed({"at": "soon"}, ("at",)) == []

    def test_a_location_is_a_json_pointer_a_walk_reads_back(self):
        # A pointer escapes `~` and `/` alone (RFC 6901, section 3), where a URI fragment also
        # percent-encodes: read as a fragment, `/properties/%41` would name the key `A`.
        name = "a%41/b~c"
        schema = {"properties": {name: {"maximum": 1}}}
        ((path, keyword, where),) = self._located(schema, {name: 2})
        assert (path, keyword, where) == ((name,), "maximum", "/properties/a%41~1b~0c/maximum")
        node: object = schema
        assert isinstance(where, str)
        for token in where.split("/")[1:]:
            assert isinstance(node, dict)
            node = node[token.replace("~1", "/").replace("~0", "~")]
        assert node == 1

    def test_a_bound_names_itself(self):
        assert self._located({"type": "integer", "minimum": 1}, 0) == [((), "minimum", "/minimum")]

    def test_a_value_of_the_wrong_kind_is_named_by_the_kind(self):
        # NaN is no JSON value, so every keyword refuses it; `type` pins the kind and is named.
        number = {"minimum": 0, "maximum": 100, "type": "number"}
        assert self._located(number, math.nan) == [((), "type", "/type")]
        assert self._located(number, "x") == [((), "type", "/type")]

    def test_a_listed_value_missed_is_named_by_the_list(self):
        assert self._located({"enum": ["a", "b"]}, "c") == [((), "enum", "/enum")]

    def test_a_location_runs_through_each_reference(self):
        schema = {
            "properties": {"a": {"$ref": "#/$defs/A"}},
            "$defs": {"A": {"type": "string", "maxLength": 2}},
        }
        assert self._located(schema, {"a": "xyz"}) == [
            (("a",), "maxLength", "/properties/a/$ref/maxLength")
        ]

    def test_an_element_is_named_by_its_place(self):
        schema = {"prefixItems": [{"type": "integer"}], "items": {"type": "string"}}
        assert self._located(schema, [1, 2, "c"]) == [((1,), "type", "/items/type")]

    def test_every_keyword_refusing_is_listed_and_a_path_no_keyword_reaches_names_none(self):
        compiler = Compiler({"type": "integer", "minimum": 1, "maximum": 0})
        assert compiler.keywords_failed(5, ()) == [("maximum", "/maximum")]
        assert compiler.keywords_failed(-1, ()) == [("minimum", "/minimum")]
        failure = {"path": ("nowhere",), "code": "int_type"}
        assert compiler.located(failure, 5) == failure

    @pytest.mark.parametrize(
        ("schema", "value", "refusing"),
        [
            # An `if` asserts nothing, and the branch it does not pick applies to nothing.
            ({"if": {"type": "string"}, "else": {"minimum": 5}}, 3, ["/else/minimum"]),
            (
                {"if": {"minimum": 0}, "then": {"maximum": 2}, "else": {"maximum": -5}},
                3,
                ["/then/maximum"],
            ),
            # A branch of an `anyOf` that holds fails nothing, beside the keyword that does.
            (
                {"anyOf": [{"type": "string"}, {"type": "integer"}], "$ref": "#/$defs/A"},
                3,
                ["/$ref/minimum"],
            ),
            # A `oneOf` two branches hold fails by itself, and the third by nothing.
            (
                {"oneOf": [{"type": "null"}, {"type": "integer"}, {"minimum": 0}]},
                3,
                ["/oneOf"],
            ),
            (
                {"oneOf": [{"type": "null"}, {"minimum": 5}]},
                3,
                ["/oneOf", "/oneOf/0/type", "/oneOf/1/minimum"],
            ),
            # A dependent schema applies where the object holds its key.
            (
                {"dependentSchemas": {"b": {"maxProperties": 0}}, "minProperties": 2},
                {"a": 1},
                ["/minProperties"],
            ),
            (
                {"dependentSchemas": {"a": {"maxProperties": 0}}},
                {"a": 1},
                ["/dependentSchemas/a/maxProperties"],
            ),
            # A keyword is named by its own refusal, and not by one it is read beside.
            (
                {
                    "properties": {"a": {"minimum": 5}},
                    "additionalProperties": False,
                    "minProperties": 2,
                },
                {"a": 3},
                ["/minProperties", "/properties"],
            ),
            ({"prefixItems": [{"type": "null"}], "items": False}, [1], ["/prefixItems"]),
        ],
    )
    def test_a_failure_is_named_by_the_keywords_that_fail(self, schema, value, refusing):
        compiler = Compiler({**schema, "$defs": {"A": {"minimum": 5}}})
        assert [where for _, where in compiler.keywords_failed(value, ())] == refusing

    def test_a_dependent_key_is_asked_for_by_the_key_the_object_holds(self):
        compiler = Compiler({"dependentRequired": {"b": ["a"]}, "required": ["a"]})
        assert compiler.keywords_failed({}, ("a",)) == [("required", "/required")]
        assert compiler.keywords_failed({"b": 1}, ("a",)) == [
            ("required", "/required"),
            ("dependentRequired", "/dependentRequired"),
        ]
        asked = Compiler({"dependencies": {"b": ["a"], "c": ["a"], "d": {"required": ["a"]}}})
        assert asked.keywords_failed({"b": 1, "c": 1}, ("a",)) == [
            ("dependencies", "/dependencies")
        ]

    def test_a_reference_is_resolved_against_the_base_around_it(self):
        inner = {"$id": "http://x/a", "$ref": "#/$defs/S", "$defs": {"S": {"minimum": 5}}}
        compiler = Compiler({"properties": {"a": inner}})
        assert compiler.keywords_failed({"a": 3}, ("a",)) == [
            ("minimum", "/properties/a/$ref/minimum")
        ]

    @pytest.mark.parametrize(
        ("schema", "value", "path", "keyword", "where"),
        [
            ({"required": ["a"]}, {}, ("a",), "required", "/required"),
            (
                {"dependentRequired": {"b": ["a"]}},
                {"b": 1},
                ("a",),
                "dependentRequired",
                "/dependentRequired",
            ),
            (
                {"propertyNames": {"enum": ["a"]}},
                {"b": 1},
                ("b",),
                "propertyNames",
                "/propertyNames",
            ),
            (
                {"additionalProperties": False},
                {"b": 1},
                ("b",),
                "additionalProperties",
                "/additionalProperties",
            ),
            (
                {"unevaluatedProperties": False},
                {"b": 1},
                ("b",),
                "unevaluatedProperties",
                "/unevaluatedProperties",
            ),
            ({"properties": {"a": False}}, {"a": 1}, ("a",), "properties", "/properties/a"),
            ({"items": {"type": "string"}, "minItems": 2}, [1], (), "minItems", "/minItems"),
        ],
    )
    def test_a_key_or_an_item_refused_is_named_by_the_keyword_refusing_it(
        self, schema, value, path, keyword, where
    ):
        assert (path, keyword, where) in self._located(schema, value)


#: A limit on ``speed`` that ``mode`` picks.
_BY_MODE: dict[str, Any] = {
    "if": {"properties": {"mode": {"const": "fast"}}, "required": ["mode"]},
    "then": {"properties": {"speed": {"maximum": 1.5}}},
    "else": {"properties": {"speed": {"maximum": 0.5}, "why": {"type": "string"}}},
}


def _told(schema: object, value: object, **limit: int) -> list[tuple[object, object]]:
    """Return the path and the location of each failure of ``value``, `Compiler.failures` read."""
    compiler = Compiler(schema)
    with pytest.raises(ValidationError) as refused:
        compiler.compile(schema).validate(value)
    found = compiler.failures(refused.value, value, **limit)
    return [(one["path"], one.get("keywordLocation")) for one in found]


class TestARepeatedItem:
    """A failure of `uniqueItems` names the two places, whichever value repeats."""

    @pytest.mark.parametrize(
        ("schema", "value", "at", "told"),
        [
            (_UNIQUE_LIST, [1, 1], (), "[1, 1], whose items 0 and 1 are equal"),
            (_UNIQUE_LIST, [1, 2, 1.0], (), "[1, 2, 1.0], whose items 0 and 2 are equal"),
            (_UNIQUE_LIST, [True, 1, True], (), "[True, 1, True], whose items 0 and 2 are equal"),
            (_UNIQUE_LIST, [3, 5, 5, 3], (), "[3, 5, 5, 3], whose items 1 and 2 are equal"),
            (_UNIQUE, [{"a": 1}, {"a": 1.0}], (), "[{'a': 1}, {'a': 1.0}], whose items 0 and 1"),
            # The first value of the items is left out of the set, and the second is not.
            ({**_UNIQUE_LIST, "items": {"enum": ["l", "r"]}}, ["l", "l"], (), "['l', 'l'], whose"),
            ({**_UNIQUE_LIST, "items": {"enum": ["l", "r"]}}, ["r", "r"], (), "['r', 'r'], whose"),
            ({"properties": {"x": _UNIQUE_LIST}}, {"x": [3, 4, 3]}, ("x",), "[3, 4, 3], whose"),
            ({"items": _UNIQUE}, [[], [0, 0]], (1,), "[0, 0], whose items 0 and 1 are equal"),
        ],
    )
    def test_it_is_told_in_the_schema_s_words(self, schema, value, at, told):
        compiler = Compiler(schema)
        with pytest.raises(ValidationError) as refused:
            compiler.compile(schema).validate(value)
        (failure,) = compiler.failures(refused.value, value)
        assert failure == compiler.located(refused.value.errors[0], value)
        assert failure["keyword"] == "uniqueItems"
        assert (failure["path"], failure["code"]) == (at, "predicate_failed")
        assert failure["expected"] == "a list that repeats no item"
        message = failure["message"]
        assert isinstance(message, str)
        assert f"expected a list that repeats no item, got {told}" in message
        assert message.endswith(" are equal [predicate_failed]")
        first, second = failure["repeated"]  # ty: ignore[not-iterable]
        items = functools.reduce(operator.getitem, at, value)
        assert first < second
        assert json_key(items[first]) == json_key(items[second])
        # Told again, it is told the same.
        assert compiler.located(failure, value) == failure

    def test_a_union_around_it_keeps_what_else_it_expects(self):
        schema = {"if": {"type": "array"}, "then": _UNIQUE}
        compiler = Compiler(schema)
        with pytest.raises(ValidationError) as refused:
            compiler.compile(schema).validate([1, 1])
        reported = refused.value.errors[0]
        located = compiler.located(reported, [1, 1])
        assert located["repeated"] == (0, 1)
        assert (located["message"], located["code"]) == (reported["message"], reported["code"])

    def test_a_value_that_refuses_to_be_read_is_told_as_valgebra_tells_it(self):
        class Unhashable(str):
            __slots__ = ()
            __hash__ = None

        value = [Unhashable("a"), Unhashable("a")]
        compiler = Compiler(_UNIQUE_LIST)
        with pytest.raises(ValidationError) as refused:
            compiler.compile(_UNIQUE_LIST).validate(value)
        located = compiler.located(refused.value.errors[0], value)
        assert located["keyword"] == "uniqueItems"
        assert "repeated" not in located
        assert located["message"] == refused.value.errors[0]["message"]


class TestFailures:
    @pytest.mark.parametrize(
        ("value", "failing"),
        [
            ({"mode": "slow", "speed": 0.8}, ["/else/properties/speed/maximum"]),
            ({"speed": 0.8}, ["/else/properties/speed/maximum"]),
            ({"mode": "slow", "speed": 9}, ["/else/properties/speed/maximum"]),
            ({"mode": "fast", "speed": 9}, ["/then/properties/speed/maximum"]),
            (
                {"mode": "slow", "speed": 9, "why": 1},
                ["/else/properties/speed/maximum", "/else/properties/why/type"],
            ),
        ],
    )
    def test_a_conditional_is_told_by_the_side_its_if_picks(self, value, failing):
        for schema in (_BY_MODE, {"type": "object", **_BY_MODE}):
            assert [at for _, at in _told(schema, value)] == failing
        # The other side is told by valgebra, whose nearest branch asks for the other mode.
        assert compile_schema(_BY_MODE).is_valid({"mode": "fast", "speed": 0.8})

    def test_a_conditional_inside_a_side_is_told_by_its_own_side(self):
        inner = {"if": {"required": ["a"]}, "then": False, "else": _BY_MODE}
        speed = "/else/else/properties/speed/maximum"
        assert _told(inner, {"mode": "slow", "speed": 1}) == [(("speed",), speed)]
        assert _told(inner, {"mode": "slow", "a": 1}) == [((), "/then")]

    def test_each_conditional_of_a_conjunction_is_told(self):
        by_arm = {
            "if": {"properties": {"arm": {"const": "left"}}, "required": ["arm"]},
            "then": {"properties": {"grip": {"maximum": 1}}},
            "else": {"properties": {"grip": {"maximum": 9}}},
        }
        schema = {"allOf": [_BY_MODE, by_arm], "required": ["id"], "maxProperties": 4}
        value = {"mode": "slow", "speed": 1, "arm": "right", "grip": 10}
        assert sorted(_told(schema, value)) == [
            (("grip",), "/allOf/1/else/properties/grip/maximum"),
            (("id",), "/required"),
            (("speed",), "/allOf/0/else/properties/speed/maximum"),
        ]

    def test_a_conditional_beside_one_whose_side_holds_is_told_by_its_own(self):
        by_arm = {"if": {"required": ["arm"]}, "else": {"maxProperties": 9}}
        schema = {"allOf": [by_arm, _BY_MODE]}
        speed = "/allOf/1/else/properties/speed/maximum"
        assert _told(schema, {"mode": "slow", "speed": 0.8}) == [(("speed",), speed)]

    def test_a_reference_in_a_side_or_a_branch_is_read_in_its_resource(self):
        limits = {"slow": {"maximum": 0.5}, "word": {"type": "string"}}
        side = {"properties": {"speed": {"$ref": "#/$defs/slow"}}}
        by_mode = {"$id": "https://a.example/mode", "$defs": limits, **_BY_MODE, "else": side}
        speed = "/$ref/else/properties/speed/$ref/maximum"
        # The root's own `slow` holds the value.
        schema = {"$defs": {"slow": True, "m": by_mode}, "$ref": "#/$defs/m"}
        assert _told(schema, {"mode": "slow", "speed": 0.8}) == [(("speed",), speed)]
        words = {"properties": {"a": {"type": "null"}, "b": {"$ref": "#/$defs/word"}}}
        either = {"$id": "https://a.example/e", "$defs": limits, "anyOf": [{"type": "null"}, words]}
        schema = {"$defs": {"word": True, "e": either}, "$ref": "#/$defs/e"}
        word = "/$ref/anyOf/1/properties/b/$ref/type"
        assert _told(schema, {"a": None, "b": 1}) == [(("b",), word)]

    def test_a_conditional_that_holds_tells_nothing(self):
        schema = {"allOf": [_BY_MODE, {"properties": {"arm": {"type": "null"}}}]}
        value = {"mode": "slow", "speed": 0, "arm": 1}
        assert _told(schema, value) == [(("arm",), "/allOf/1/properties/arm/type")]

    @pytest.mark.parametrize("key", ["a", "a b", "a.b", "", "k" * 90, "\n", "\u00e9", "0"])
    def test_a_message_of_a_side_reads_as_one_from_the_root(self, key):
        def under(side: dict[str, Any]) -> dict[str, Any]:
            deep = {"properties": {"x": {"additionalProperties": {"items": side}}}}
            return {"properties": {key: deep}, "type": "object"}

        # A value of the side itself, one under a name, and one under a subscript.
        side = {"maxProperties": 2, "properties": {"speed": {"type": "null"}, "s t": {"items": {}}}}
        side["properties"]["s t"] = {"type": "null"}
        schema = under({**_BY_MODE, "else": side})
        for held in ({"speed": 1}, {"s t": 1}, {"a": 1, "b": 2, "c": 3}):
            value = {key: {"x": {key: [{}, held]}}}
            compiler = Compiler(schema)
            with pytest.raises(ValidationError) as refused:
                compiler.compile(schema).validate(value)
            with pytest.raises(ValidationError) as alone:
                compile_schema(under(side)).validate(value)
            (told,) = compiler.failures(refused.value, value)
            (failure,) = alone.value.errors
            assert {name: told[name] for name in failure} == failure

    def test_a_branch_is_told_by_every_failure_of_the_report(self):
        # Each branch requires the key that is missing, so one failure alone is of the first.
        first = {"properties": {"a": {"type": "string"}, "b": {"type": "null"}}, "required": ["c"]}
        last = {"properties": {"a": {"type": "string"}, "b": {"type": "string"}}, "required": ["c"]}
        schema = {"type": "object", "anyOf": [first, last]}
        value = {"a": "x", "b": "x"}
        compiler, failure = _failed(schema, value)
        assert failure["path"] == ("c",)
        assert compiler.located(failure, value)["keywordLocation"] == "/anyOf/0/required"
        assert _told(schema, value) == [(("c",), "/anyOf/1/required")]

    def test_a_failure_no_branch_makes_is_told_beside_the_union(self):
        # The union refuses the value too, and one of its branches holds it where two do.
        nulls = {"properties": {"b": {"type": "null"}}}
        texts = {"properties": {"b": {"type": "string"}}}
        for keyword, branches, held in (
            ("anyOf", [nulls, texts], 1),
            ("oneOf", [{"minProperties": 1}, nulls, texts, {"required": ["a"]}], "x"),
        ):
            schema = {"properties": {"a": {"type": "null"}}, keyword: branches}
            compiler, value = Compiler(schema), {"a": 1, "b": held}
            with pytest.raises(ValidationError) as refused:
                compiler.compile(schema).validate(value)
            assert (("a",), "/properties/a/type") in _told(schema, value)
            for failure in refused.value.errors:
                if failure["path"] == ("a",):
                    located = compiler.located(failure, value)
                    assert located["keywordLocation"] == "/properties/a/type"

    def test_no_more_is_read_of_a_side_than_is_asked(self, monkeypatch):
        refusal, read = schema_module._refusal, []
        sites, walked = Compiler._sites, []

        def reading(values, value, limit=None):
            read.append((limit, refusal(values, value, limit)))
            return read[-1][1]

        side = {"properties": {"speed": {"maximum": 0.5}, "at": {"items": {"type": "null"}}}}
        schema = {**_BY_MODE, "else": {"if": {"required": ["mode"]}, "then": side}}
        value = {"mode": "slow", "speed": 1, "at": [1] * 9}
        compiler = Compiler(schema)
        with pytest.raises(ValidationError) as refused:
            compiler.compile(schema).validate(value)
        monkeypatch.setattr(schema_module, "_refusal", reading)
        for limit, told in ((None, 10), (2, 2), (1, 1)):
            read.clear()
            assert len(compiler.failures(refused.value, value, limit=limit)) == told
            # The side of each of the two conditionals is asked for its report once.
            assert [(asked, len(made)) for asked, made in read] == [(limit, told)] * 2
        several = {"allOf": [{"required": ["x"]}, {"required": ["y"]}], "required": ["z"]}
        compiler = Compiler(several)
        with pytest.raises(ValidationError) as refused:
            compiler.compile(several).validate({})
        monkeypatch.setattr(Compiler, "_sites", lambda *a: (walked.append(a[2]), sites(*a))[1])
        assert len(refused.value.errors) == 3
        assert len(compiler.failures(refused.value, {}, limit=2)) == len(walked) == 2

    def test_a_side_failed_twice_is_asked_for_its_report_once(self, monkeypatch):
        refusal, read = schema_module._refusal, []
        nulls = {"properties": {key: {"type": "null"} for key in "abc"}}
        fast = {"properties": {"mode": {"const": "fast"}, "gear": {"const": 5}}}
        schema = {"if": fast, "else": nulls}
        value = {"mode": "slow", "gear": 1, "a": 2, "b": 2, "c": 2}
        compiler = Compiler(schema)
        with pytest.raises(ValidationError) as refused:
            compiler.compile(schema).validate(value)
        monkeypatch.setattr(schema_module, "_refusal", lambda *a: (read.append(a), refusal(*a))[1])
        told = compiler.failures(refused.value, value)
        assert [one["keywordLocation"] for one in told] == [
            f"/else/properties/{key}/type" for key in "abc"
        ]
        assert len(refused.value.errors) == 3
        assert len(read) == 1

    def test_each_failure_is_told_once_and_as_many_as_asked(self):
        value = [{"mode": "slow", "speed": at, "why": 1} for at in (1, 2, 3)]
        each = [
            ((at, key), f"/items/else/properties/{key}/{keyword}")
            for at in range(3)
            for key, keyword in (("speed", "maximum"), ("why", "type"))
        ]
        assert _told({"items": _BY_MODE}, value) == each
        for limit in (1, 2, 3):
            assert _told({"items": _BY_MODE}, value, limit=limit) == each[:limit]

    def test_a_failure_no_schema_makes_is_kept_as_it_is(self):
        value: list[object] = []
        value.append(value)
        compiler = Compiler({"items": _BY_MODE})
        with pytest.raises(ValidationError) as refused:
            compiler.compile(compiler.root).validate(value)
        assert compiler.failures(refused.value, value) == [*refused.value.errors]


class TestLength:
    """A sized schema that is a length range alone reads as one, beside `interval`."""

    @pytest.mark.parametrize(
        ("schema", "expected"),
        [
            ({"type": "string", "minLength": 2, "maxLength": 5}, Length("string", 2, 5)),
            ({"type": "array", "maxItems": 3}, Length("array", 0, 3)),
            ({"type": "object", "minProperties": 1.0}, Length("object", 1, None)),
            ({"type": "string", "description": "a name"}, Length("string", 0, None)),
        ],
    )
    def test_a_kind_and_its_length_bounds_are_a_length(self, schema, expected):
        assert length(schema) == expected

    @pytest.mark.parametrize(
        "schema",
        [
            {"type": "string", "minLength": 2, "pattern": "^a"},
            {"type": ["string", "null"], "maxLength": 2},
            {"type": "array", "minLength": 2},
            {"type": "string", "maxLength": -1},
            {"type": "integer", "minimum": 0},
            True,
        ],
    )
    def test_anything_else_is_no_length(self, schema):
        assert length(schema) is None

    def test_a_length_holds_what_the_schema_holds(self):
        schema = {"type": "string", "minLength": 2, "maxLength": 3}
        read = length(schema)
        assert read is not None
        compiled = compile_schema(schema)
        for text in ("", "a", "ab", "abc", "abcd", "\U0001f600\U0001f600"):
            within = read.least <= len(text) <= (read.most if read.most is not None else len(text))
            assert compiled.is_valid(text) == within, text


class TestInterval:
    """A numeric schema that is a range alone reads as its kind, its bounds and its step."""

    @pytest.mark.parametrize(
        ("schema", "expected"),
        [
            ({"type": "integer", "minimum": 3, "exclusiveMinimum": 2}, Interval(True, Fraction(3))),
            (
                {"type": "integer", "minimum": 3, "exclusiveMinimum": 3},
                Interval(True, Fraction(3), low_open=True),
            ),
            (
                {"type": "number", "maximum": 3, "exclusiveMaximum": 4},
                Interval(False, high=Fraction(3)),
            ),
            (
                {"type": "number", "exclusiveMaximum": 3, "maximum": 3},
                Interval(False, high=Fraction(3), high_open=True),
            ),
            ({"type": "integer", "multipleOf": 2.0}, Interval(True, step=2)),
            ({"type": "integer", "multipleOf": 1}, Interval(True, step=1)),
        ],
    )
    def test_the_tighter_bound_of_each_side_is_the_ranges(self, schema, expected):
        assert interval(schema) == expected

    @pytest.mark.parametrize(
        "schema",
        [
            True,
            {"type": "string"},
            {"type": ["integer", "null"]},
            {"type": "integer", "minimum": 0, "pattern": "^1"},
            {"type": "integer", "minimum": True},
            {"type": "integer", "maximum": "5"},
            {"type": "number", "maximum": math.inf},
            {"type": "number", "multipleOf": 0.5},
            {"type": "integer", "multipleOf": 0},
        ],
    )
    def test_anything_else_is_no_interval(self, schema):
        assert interval(schema) is None


#: Each order bound, the bound written and the order a number within it holds.
ORDER_BOUNDS: dict[str, tuple[float, Callable[[Any, Any], bool]]] = {
    "minimum": (1, operator.ge),
    "exclusiveMinimum": (1, operator.gt),
    "maximum": (4, operator.le),
    "exclusiveMaximum": (4, operator.lt),
}

#: Values on each side of both bounds, a number past every bound, and one of each other kind.
AROUND_THE_BOUNDS = [
    *(0, 1, 1.0, 1.5, 2, 4, 4.0, 4.5, 5, -(10**30), 10**30, math.inf, -math.inf, math.nan),
    *(True, False, None, "x", [], {}),
]


class TestOrderBounds:
    """The order bounds of one object are one set: the numbers within every one of them."""

    @pytest.mark.parametrize("typed", [False, True])
    @pytest.mark.parametrize(
        "keys", [keys for n in range(1, 5) for keys in itertools.combinations(ORDER_BOUNDS, n)]
    )
    def test_a_number_lies_within_every_bound_the_object_writes(self, keys, typed):
        schema: dict[str, Any] = {key: ORDER_BOUNDS[key][0] for key in keys}
        compiled = compile_schema({**schema, "type": "number"} if typed else schema)
        for value in AROUND_THE_BOUNDS:
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                expected = all(ORDER_BOUNDS[key][1](value, ORDER_BOUNDS[key][0]) for key in keys)
            else:
                expected = not typed
            assert compiled.is_valid(value) == expected, value

    @pytest.mark.parametrize("bound", [sys.float_info.max, 10**309])
    def test_a_number_below_the_numbers_under_a_bound_is_refuted(self, bound):
        # The kind beside the bounds offers `inf`, which refutes it where an integer past a
        # bound of more than 1,024 bits is one valgebra does not build.
        under = compile_schema({"type": "number", "minimum": -bound, "maximum": bound})
        number = compile_schema({"type": "number"})
        assert number.relation_to(under) == "not_subset"
        assert under.relation_to(number) == "subset"

    @pytest.mark.parametrize(
        ("narrow", "wide"),
        [
            ({"type": "integer", "minimum": 2**121 + 1}, {"type": "integer", "minimum": 2**121}),
            ({"type": "number", "maximum": 1e100}, {"type": "number", "maximum": 1e200}),
            ({"maximum": 1e100}, {"maximum": 1e101}),
            ({"type": "integer", "maximum": 1e100}, {"type": "number", "maximum": 1e100}),
            ({"type": "integer", "maximum": sys.float_info.max}, {"type": "integer"}),
        ],
    )
    def test_two_bounds_past_2_to_the_120_are_decided_both_ways(self, narrow, wide):
        assert compile_schema(narrow).relation_to(compile_schema(wide)) == "subset"
        assert compile_schema(wide).relation_to(compile_schema(narrow)) == "not_subset"


@pytest.mark.parametrize(
    ("schema", "values"),
    [
        ({"const": json.loads("1e400")}, [math.inf]),
        ({"enum": [-math.inf, 1, math.inf], "maximum": 1}, [-math.inf, 1, 1.0]),
    ],
)
def test_an_infinity_a_schema_lists_is_a_value_it_admits(schema, values):
    # An infinity stands for a number past the float range, so a cell holding one is not
    # empty: the list holds each value the compiled set admits.
    listed = finite(schema)
    assert _spelled_as(listed) == _spelled_as(values)
    assert all(compile_schema(schema).is_valid(value) for value in values)


def test_a_field_evaluated_through_a_dynamic_reference_is_no_unevaluated_one():
    # `$dynamicRef` evaluates the fields its target reads, as `$ref` does (draft 2020-12,
    # section 11.3): beside either, `unevaluatedProperties` refuses no field `properties`
    # there names, and the failure is the count's alone.
    target = {"$defs": {"n": {"$dynamicAnchor": "n", "properties": {"a": {}}}}}
    for reference in ({"$dynamicRef": "#n"}, {"$ref": "#/$defs/n"}):
        schema = {**target, **reference, "unevaluatedProperties": False, "minProperties": 2}
        assert Compiler(schema).keywords_failed({"a": 1}, ()) == [
            ("minProperties", "/minProperties")
        ]
        assert Compiler(schema).keywords_failed({"a": 1, "b": 2}, ()) == [
            ("unevaluatedProperties", "/unevaluatedProperties")
        ]


@pytest.mark.parametrize(
    ("value", "spelled"),
    [
        (math.nan, []),
        (math.inf, [math.inf]),
        (0, [0, 0.0, -0.0]),
        (1, [1, 1.0]),
        (2.5, [2.5]),
        (True, [True]),
        ("a", ["a"]),
    ],
)
def test_a_listed_value_is_spelled_as_each_python_value_membership_can_admit(value, spelled):
    # `finite` keeps only the spellings the compiled set admits, and no set admits NaN, nor
    # `-0.0` beside a number other than zero, so a spelling too many never shows there: the
    # call names the speller directly.
    assert _spelled_as(schema_module._spelled(value)) == _spelled_as(spelled)


@pytest.mark.parametrize("zero", [0, 0.0, -0.0], ids=["int", "float", "negative"])
def test_a_listed_zero_is_every_spelling_of_zero_whichever_is_listed(zero):
    # `-0.0` is the JSON number zero, as `0` and `0.0` are, and the compiled set admits each.
    listed = finite({"const": zero})
    assert listed is not None
    assert sorted(repr(value) for value in listed) == ["-0.0", "0", "0.0"]
    assert all(compile_schema({"const": zero}).is_valid(value) for value in listed)


class TestBaseOfASubschema:
    """A subschema compiles, and a reference it holds resolves, under the base it sits under."""

    INNER: ClassVar[dict[str, Any]] = {
        "$id": "inner",
        "type": "object",
        "required": ["a"],
        "properties": {"a": {"$ref": "#/$defs/x"}},
        "$defs": {"x": {"type": "string"}},
    }
    ROOT: ClassVar[dict[str, Any]] = {
        "$ref": "inner",
        "$defs": {"x": {"type": "integer"}, "inner": INNER},
    }

    def test_a_property_of_an_embedded_resource_reads_that_resource_s_defs(self):
        # The property's `#/$defs/x` is the resource's string, as the whole root reads it, and
        # not the root's integer (draft 2020-12, section 8.2.1).
        compiler = Compiler(self.ROOT)
        held = compiler.compile(self.INNER["properties"]["a"])
        assert held.is_valid("s")
        assert not held.is_valid(1)
        assert compile_schema(self.ROOT).is_valid({"a": "s"})
        assert not compile_schema(self.ROOT).is_valid({"a": 1})
        body = compiler.compile_body(self.INNER["properties"]["a"])
        assert body.is_valid("s")
        assert not body.is_valid(1)
        whole, _ = compiler.compile_with_body(self.INNER["properties"]["a"])
        assert whole.is_valid("s")

    def test_a_subschema_of_a_root_with_an_absolute_id_reads_the_root_s_defs(self):
        root = {
            "$id": "https://example.com/tool",
            "type": "object",
            "properties": {"a": {"$ref": "#/$defs/x"}},
            "$defs": {"x": {"type": "string"}},
        }
        held = Compiler(root).compile(root["properties"]["a"])
        assert held.is_valid("s")
        assert not held.is_valid(1)

    def test_a_relative_id_is_resolved_once_against_the_base_around_it(self):
        # `sub/inner` under `https://example.com/a/root` is `https://example.com/a/sub/inner`;
        # resolved against itself again it would be `.../a/sub/sub/inner`, a resource the
        # document does not hold.
        resource = {
            "$id": "sub/inner",
            "properties": {"b": {"$ref": "#/$defs/y"}},
            "$defs": {"y": {"type": "boolean"}},
        }
        root = {"$id": "https://example.com/a/root", "$defs": {"r": resource}, "$ref": "sub/inner"}
        held = Compiler(root).compile(resource)
        assert held.is_valid({"b": True})
        assert not held.is_valid({"b": 1})

    def test_a_reference_resolves_against_the_schema_object_holding_it(self):
        compiler = Compiler(self.ROOT)
        holder = self.INNER["properties"]["a"]
        assert compiler.resolve("#/$defs/x", within=holder) == {"type": "string"}
        assert compiler.resolve("#/$defs/x", within=self.INNER) == {"type": "string"}
        # From the root, and from an object the document does not hold, the root's.
        assert compiler.resolve("#/$defs/x") == {"type": "integer"}
        assert compiler.resolve("#/$defs/x", within=self.ROOT) == {"type": "integer"}
        assert compiler.resolve("#/$defs/x", within={"$ref": "#/$defs/x"}) == {"type": "integer"}

    def test_an_object_held_under_two_bases_reads_from_the_root_s(self):
        # One object placed in two resources has no one base around it, and reads as any
        # object the document does not hold.
        shared = {"$ref": "#/$defs/x"}
        root = {
            "$defs": {
                "x": {"type": "integer"},
                "r": {"$id": "r", "$defs": {"x": {"type": "string"}}, "properties": {"a": shared}},
            },
            "properties": {"a": shared},
        }
        held = Compiler(root).compile(shared)
        assert held.is_valid(1)
        assert not held.is_valid("s")


class TestPlaceOfASubschema:
    """A subschema is placed where a keyword holding subschemas holds it, and nowhere else."""

    #: A keyword holding subschemas, and whether it holds one, a map of them or a list of them.
    HOLDING: ClassVar[list[tuple[str, str]]] = [
        *[
            (keyword, "one")
            for keyword in (
                "additionalProperties",
                "contains",
                "contentSchema",
                "else",
                "if",
                "items",
                "not",
                "propertyNames",
                "then",
                "unevaluatedItems",
                "unevaluatedProperties",
            )
        ],
        *[
            (keyword, "map")
            for keyword in (
                "$defs",
                "definitions",
                "dependentSchemas",
                "patternProperties",
                "properties",
            )
        ],
        *[(keyword, "list") for keyword in ("allOf", "anyOf", "oneOf", "prefixItems")],
    ]

    @staticmethod
    def _held(kind: str, sub: object) -> object:
        return {"one": sub, "map": {"k": sub}, "list": [sub]}[kind]

    @staticmethod
    def _inside(resource: dict[str, Any]) -> Compiler:
        """Return a compiler of a root holding ``resource``, whose ``#/$defs/x`` is a string."""
        resource.setdefault("$defs", {})["x"] = {"type": "string"}
        return Compiler({"$defs": {"x": {"type": "integer"}, "inner": resource}})

    @pytest.mark.parametrize(("keyword", "kind"), HOLDING)
    def test_a_subschema_under_any_keyword_of_an_embedded_resource_reads_its_defs(
        self, keyword, kind
    ):
        # The subschema's `#/$defs/x` is its resource's string, compiled or resolved, and not
        # the root's integer.
        sub = {"$ref": "#/$defs/x"}
        compiler = self._inside({"$id": "inner", keyword: self._held(kind, sub)})
        held = compiler.compile(sub)
        assert held.is_valid("s")
        assert not held.is_valid(1)
        assert compiler.resolve("#/$defs/x", within=sub) == {"type": "string"}

    @pytest.mark.parametrize(
        ("keyword", "kind"),
        [("const", "map"), ("default", "map"), ("enum", "list"), ("examples", "list")],
    )
    def test_an_object_under_a_keyword_holding_no_subschema_reads_from_the_root_s_base(
        self, keyword, kind
    ):
        # A value of `default` is no subschema whatever it holds, as an `$id` inside an `enum`
        # names nothing: it reads from the root's base, as an object the document does not hold.
        sub = {"$ref": "#/$defs/x"}
        compiler = self._inside({"$id": "inner", keyword: self._held(kind, sub)})
        held = compiler.compile(sub)
        assert held.is_valid(1)
        assert not held.is_valid("s")
        assert compiler.resolve("#/$defs/x", within=sub) == {"type": "integer"}

    def test_a_subschema_is_placed_whatever_booleans_and_lists_stand_after_it(self):
        # The walk passes a boolean subschema by and goes on, and a list of them adds to what it
        # has left to place: the property, met before both, is placed too.
        sub = {"$ref": "#/$defs/x"}
        compiler = self._inside(
            {"$id": "inner", "properties": {"a": sub}, "prefixItems": [True], "items": False}
        )
        held = compiler.compile(sub)
        assert held.is_valid("s")
        assert not held.is_valid(1)

    @pytest.mark.parametrize("first", ["properties", "$defs"])
    def test_an_object_held_under_two_bases_reads_from_the_root_s_whichever_is_met_first(
        self, first
    ):
        # The root's keys are walked in either order: the object has no one base around it
        # whichever placement the walk meets first.
        shared = {"$ref": "#/$defs/x"}
        keywords = {
            "properties": {"a": shared},
            "$defs": {
                "x": {"type": "integer"},
                "r": {"$id": "r", "$defs": {"x": {"type": "string"}}, "properties": {"a": shared}},
            },
        }
        root = {first: keywords[first], **keywords}
        held = Compiler(root).compile(shared)
        assert held.is_valid(1)
        assert not held.is_valid("s")

    @pytest.mark.parametrize(
        ("outside", "admitted", "refused"),
        [
            (lambda sub: {"allOf": [sub]}, 1, "s"),
            (lambda sub: {"not": sub}, "s", 1),
            (lambda sub: {"oneOf": [sub]}, 1, "s"),
            (lambda sub: {"if": sub, "then": False}, "s", 1),
        ],
        ids=["allOf", "not", "oneOf", "if"],
    )
    def test_a_subschema_of_an_object_the_document_does_not_hold_reads_under_its_bases(
        self, outside, admitted, refused
    ):
        # A compile under way reads each subschema under its own bases: the object around this
        # one reads from the root's base, so its `#/$defs/x` is the root's integer, though the
        # document holds it inside the embedded resource too. `allOf` compiles it, `not` reads
        # its body and `oneOf` and `if` both.
        sub = {"$ref": "#/$defs/x"}
        compiler = self._inside({"$id": "inner", "properties": {"a": sub}})
        compiled = compiler.compile(outside(sub))
        assert compiled.is_valid(admitted)
        assert not compiled.is_valid(refused)

    @pytest.mark.parametrize(
        "pointer", ["/$defs/x", "/$defs/a~1b", "/$defs/l/allOf/1", "/$defs/o/not"]
    )
    def test_a_location_past_a_reference_into_its_own_resource_carries_the_target_s_pointer(
        self, pointer
    ):
        # The target declares no `$id`: its place is the root's URI and the pointer to it from
        # the root, each keyword, key and index on the way (draft 2020-12, section 12.3.2).
        root = {
            "$id": "https://example.com/arm",
            "properties": {"pos": {"$ref": f"#{pointer}"}},
            "$defs": {
                "x": {"maximum": 1},
                "a/b": {"maximum": 1},
                "l": {"allOf": [{}, {"maximum": 1}]},
                "o": {"not": {"maximum": 1}},
            },
        }
        compiler = Compiler(root)
        with pytest.raises(ValidationError) as refused:
            compiler.compile(root).validate({"pos": 2})
        located = compiler.located(refused.value.errors[0], {"pos": 2})
        assert located["keywordLocation"] == "/properties/pos/$ref/maximum"
        assert located["absoluteKeywordLocation"] == f"https://example.com/arm#{pointer}/maximum"

    def test_a_root_s_relative_id_is_resolved_once_against_the_empty_base(self):
        # `tools/root.json` resolved against itself again is `tools/tools/root.json`, a document
        # the compiler does not hold: the root, and a subschema of it asked alone, read their
        # `#/$defs/x` from the root's own URI.
        root = {
            "$id": "tools/root.json",
            "properties": {"a": {"$ref": "#/$defs/x"}},
            "$defs": {"x": {"type": "string"}},
        }
        compiler = Compiler(root)
        assert compiler.compile(root).is_valid({"a": "s"})
        assert not compiler.compile(root).is_valid({"a": 1})
        held = compiler.compile(root["properties"]["a"])
        assert held.is_valid("s")
        assert not held.is_valid(1)


@pytest.mark.parametrize("reference", ["#/$defs/a", "#a"])
def test_a_document_supplied_at_the_empty_uri_is_not_read_for_a_root_declaring_no_id(reference):
    # A root declaring no `$id` names the empty URI: a pointer from it reads the root before any
    # reference builds the index of resources, and an anchor, which builds it, reads it after.
    root = {"$ref": reference, "$defs": {"a": {"$anchor": "a", "type": "string"}}}
    other = {"$defs": {"a": {"$anchor": "a", "type": "integer"}}}
    compiled = compile_schema(root, documents={"": other})
    assert compiled.is_valid("s")
    assert not compiled.is_valid(1)


def test_the_set_compile_with_body_returns_holds_json_values_alone_where_its_body_does_not():
    # `minimum` guards past the JSON values, admitting every value that is no number, a tuple
    # among them: the set is met with the JSON values, as `compile` meets it, and the body is
    # not. A `oneOf` reads its branch's set so.
    whole, body = Compiler({}).compile_with_body({"minimum": 1})
    assert not whole.is_valid((1,))
    assert body.is_valid((1,))
    assert whole.is_valid(2)
    assert not compile_schema({"oneOf": [{"minimum": 1}]}).is_valid((1,))


@pytest.mark.parametrize("name", ["minimum", "maximum", "title", "dependencies"])
def test_a_keyword_draft_2020_12_defines_is_not_registered_whatever_it_is_there(name):
    # `minimum` has a handler, `maximum` and `dependencies` are read in a group, and `title` is
    # an annotation.
    with pytest.raises(ValueError, match=f"^'{name}': a keyword draft 2020-12 defines is not"):
        Compiler({}, keywords={name: schema_module.Keyword("number", lambda *_: True)})


def test_the_refusal_of_keywords_draft_2020_12_defines_names_each_of_them():
    keywords = {
        name: schema_module.Keyword("number", lambda *_: True)
        for name in ("title", "x-unit", "maximum")
    }
    with pytest.raises(ValueError, match=r"^'maximum', 'title': a keyword draft 2020-12 defines"):
        Compiler({}, keywords=keywords)


class TestUnplacedUnderAnAbsoluteRoot:
    """Under a root declaring an absolute `$id`, an object with no one place reads the root's."""

    ROOT: ClassVar[dict[str, Any]] = {
        "$id": "https://example.com/root",
        "$defs": {"x": {"type": "string"}},
    }

    def test_an_object_the_document_does_not_hold_reads_under_the_root_s_base(self):
        # Read from the empty base, `#/$defs/x` would name a document the compiler does not hold.
        compiler = Compiler(self.ROOT)
        loose = {"$ref": "#/$defs/x"}
        assert compiler.compile(loose).is_valid("s")
        assert not compiler.compile(loose).is_valid(1)
        assert compiler.resolve("#/$defs/x", within=loose) == {"type": "string"}

    @pytest.mark.parametrize("first", ["properties", "$defs"])
    def test_an_object_held_under_two_bases_reads_the_root_s_in_either_key_order(self, first):
        # The walk meets the shared object in the root's key order; with no one base of its own
        # it reads the root's whichever it meets first, compiled or resolved within.
        shared = {"$ref": "#/$defs/x"}
        resource = {"$id": "r", "$defs": {"x": {"type": "string"}}, "properties": {"a": shared}}
        parts = {
            "properties": {"a": shared},
            "$defs": {"x": {"type": "integer"}, "r": resource},
        }
        root = {
            "$id": "https://example.com/root",
            **dict(sorted(parts.items(), key=lambda kv: kv[0] != first)),
        }
        compiler = Compiler(root)
        assert compiler.compile(shared).is_valid(1)
        assert not compiler.compile(shared).is_valid("s")
        assert compiler.resolve("#/$defs/x", within=shared) == {"type": "integer"}


class TestPlacesAndArounds:
    """The two walks place every subschema, under every keyword holding one, and the bases."""

    def test_a_property_of_a_resource_with_a_relative_id_reads_its_resolved_base(self):
        # `sub/inner` resolves against the root's URI to `https://example.com/a/sub/inner`, the
        # base around the resource's own properties; read from no base it would be `sub/inner`,
        # a document the compiler does not hold.
        resource = {
            "$id": "sub/inner",
            "properties": {"b": {"$ref": "#/$defs/y"}},
            "$defs": {"y": {"type": "boolean"}},
        }
        root = {"$id": "https://example.com/a/root", "$defs": {"r": resource}, "$ref": "sub/inner"}
        compiler = Compiler(root)
        held = compiler.compile(resource["properties"]["b"])
        assert held.is_valid(True)
        assert not held.is_valid(1)
        assert compiler.resolve("#/$defs/y", within=resource["properties"]["b"]) == {
            "type": "boolean"
        }

    def test_a_root_with_a_relative_id_resolves_within_itself_from_its_own_uri(self):
        # Asked within the root, a reference reads the root's base once resolved, not its `$id`
        # resolved against itself again, `tools/tools/root.json`.
        root = {"$id": "tools/root.json", "$defs": {"x": {"type": "string"}}}
        assert Compiler(root).resolve("#/$defs/x", within=root) == {"type": "string"}

    @pytest.mark.parametrize(
        ("pointer", "defs"),
        [
            ("/$defs/t/prefixItems/1", {"t": {"prefixItems": [{}, {"maximum": 1}]}}),
            ("/$defs/p/properties/k", {"p": {"properties": {"k": {"maximum": 1}, "j": True}}}),
            ("/$defs/q/allOf/0", {"q": {"allOf": [{"maximum": 1}, True]}}),
        ],
        ids=["prefixItems", "a-map-before-a-boolean", "a-list-before-a-boolean"],
    )
    def test_a_location_inside_a_resource_names_the_pointer_under_each_keyword(self, pointer, defs):
        # Each keyword holding subschemas is walked, a boolean after the object in it, which the
        # walk meets first, changing nothing: past the reference, the failure's absolute
        # location is the resource's URI and the pointer to the keyword (draft 2020-12, section
        # 12.3.2).
        resource = {"$id": "https://example.com/r", "$defs": defs}
        root = {
            "$id": "https://example.com/root",
            "$defs": {"r": resource, "w": {"enum": [1]}},
            "properties": {"pos": {"$ref": f"https://example.com/r#{pointer}"}},
        }
        compiler = Compiler(root)
        with pytest.raises(ValidationError) as refused:
            compiler.compile(root).validate({"pos": 2})
        located = compiler.located(refused.value.errors[0], {"pos": 2})
        assert located["absoluteKeywordLocation"] == f"https://example.com/r#{pointer}/maximum"


def _recursive_count(**counts: int) -> dict[str, Any]:
    """Return the schema of a node, each of its nodes below under a counted ``contains``."""
    node = {"$ref": "#/$defs/n", "required": ["ok"]}
    kids = {"type": "array", "contains": node, **counts}
    return {
        "$ref": "#/$defs/n",
        "$defs": {"n": {"type": "object", "properties": {"kids": kids}}},
    }


def test_a_test_is_asked_once_of_a_value_while_another_runs():
    """The answers live as long as the first test that runs, and are by identity."""
    asked: list[object] = []
    answers = {"inner": True}

    def inner(value: object) -> bool:
        asked.append(value)
        return answers["inner"]

    once = schema_module._asked_once(inner)
    part, equal = [1], [1]

    def outer(value: list[object]) -> bool:
        return all(once(one) for one in (*value, *value))

    around = schema_module._asked_once(outer)
    assert around([part, equal])
    assert [id(one) for one in asked] == [id(part), id(equal)]
    # Nothing is kept past it: the next check asks again, and may be answered otherwise.
    asked.clear()
    answers["inner"] = False
    assert not around([part])
    assert asked == [part]
    # Outside every other test it is the first itself, asked at each call.
    asked.clear()
    assert not once(part)
    assert not once(part)
    assert asked == [part, part]


def test_the_answers_kept_are_of_one_test_and_of_one_value():
    """A value a test makes on the way takes the identity of the one freed before it."""
    small, even = (
        schema_module._asked_once(t) for t in (lambda n: n[0] < 3, lambda n: n[0] % 2 == 0)
    )
    part = [4]
    asked = schema_module._asked_once(lambda _: small(part) is False and even(part) is True)
    assert asked(None)
    answers: list[bool] = []
    schema_module._asked_once(lambda _: answers.extend(even([n]) for n in range(8)) or True)(None)
    assert answers == [n % 2 == 0 for n in range(8)]


def test_the_answers_kept_end_with_the_test_that_raises():
    def raises(value: object) -> bool:
        raise ValueError(value)

    once = schema_module._asked_once(raises)
    for _ in range(2):
        with pytest.raises(ValueError, match="1"):
            once(1)
        assert schema_module._ANSWERS == {}
    assert getattr(once, "__qualname__", "") == raises.__qualname__
    # One with no name of its own is asked under the name of what asks it.
    assert schema_module._asked_once(functools.partial(operator.eq, 1))(1)


def _tree(below: object, depth: int) -> object:
    """Return ``below`` under ``depth`` levels of a tree whose nodes hold a list of nodes."""
    for _ in range(depth):
        below = {"nodes": [below]}
    return below


@pytest.mark.parametrize(
    ("leaf", "value"),
    [
        ({"x-seen": True}, "a"),
        ({"type": "array", "uniqueItems": True, "items": {"x-seen": True}}, ["a", "a"]),
        ({"type": "array", "contains": {"x-seen": True}, "maxContains": 1}, ["b", "b"]),
        ({"type": "array", "contains": {"x-seen": True}, "minContains": 2}, ["a"]),
    ],
)
def test_a_tree_is_asked_no_more_of_a_leaf_for_standing_deeper(leaf, value):
    """Three branches hold a node, two of them its children, and none is walked twice."""
    asked: list[object] = []
    seen = Keyword("string", lambda text, _: asked.append(text) or text != "a")
    nodes = {"type": "array", "items": {"$ref": "#/$defs/node"}}
    branches = [
        {"type": "object", "properties": {"nodes": nodes}, "required": ["nodes"]},
        {"type": "object", "properties": {"nodes": nodes, "x": _INT}, "required": ["nodes"]},
        {"type": "object", "properties": {"leaf": leaf}, "required": ["leaf"]},
    ]
    schema = {"$ref": "#/$defs/node", "$defs": {"node": {"anyOf": branches}}}
    s = compile_schema(schema, keywords={"x-seen": seen})
    counts = set()
    for depth in (1, 4, 12):
        asked.clear()
        assert not s.is_valid(_tree({"leaf": value}, depth))
        counts.add(len(asked))
    assert len(counts) == 1
    assert max(counts) <= 6


@pytest.mark.parametrize("bounds", [{"maxContains": 3}, {"minContains": 2}, {"minContains": 1}])
def test_a_count_of_the_schema_it_stands_in_asks_a_level_once(bounds):
    asked: list[object] = []
    seen = Keyword("string", lambda text, _: asked.append(text) or True)
    node = {"properties": {"v": {"x-seen": True}, "nodes": {"contains": {"$ref": "#"}, **bounds}}}
    s = compile_schema({"type": "object", **node}, keywords={"x-seen": seen})
    counts = []
    for depth in (2, 4, 8):
        value: object = {"v": "a"}
        for _ in range(depth):
            value = {"v": "a", "nodes": [value, value]}
        asked.clear()
        assert s.is_valid(value)
        counts.append(len(asked))
    assert counts[2] - counts[1] == 2 * (counts[1] - counts[0])
    assert counts[2] <= 2 * 9


def test_the_answers_kept_are_their_thread_s():
    """A test another thread asks while one runs is the first of its own thread."""
    kept: list[object] = []
    once = schema_module._asked_once(
        lambda _: kept.append(schema_module._ANSWERS[threading.get_ident()]) or True
    )

    def beside(_: object) -> bool:
        other = threading.Thread(target=once, args=(1,))
        other.start()
        other.join()
        return once(1)

    assert schema_module._asked_once(beside)(1)
    assert len(kept) == 2
    assert kept[0] is not kept[1]


def test_a_test_that_keeps_answers_is_freed_with_the_set_that_holds_it():
    """It holds itself nowhere, so no collection is waited for."""
    held = schema_module._asked_once(lambda _: True)
    left = weakref.ref(held)
    assert held(1)
    del held
    assert sys.implementation.name != "cpython" or left() is None


@pytest.fixture
def kept(monkeypatch) -> list[str]:
    """Return what keeps its answers, a set's own test or another, as each is made."""
    made: list[str] = []
    asked_once = schema_module._asked_once

    def noted(test: Callable[[Any], bool]) -> Callable[[Any], bool]:
        made.append("a set" if "_in_it" in repr(test) else "a test")
        return asked_once(test)

    monkeypatch.setattr(schema_module, "_asked_once", noted)
    return made


def _counting(schema: object) -> dict[str, Any]:
    return {"contains": schema, "minContains": 3}


#: Definitions whose sets have no test, one, and two and three inside each other.
_COUNTS = {
    "plain": {"items": {"type": "object", "properties": {"a": _INT}}},
    "one": _counting(_STR),
    "two": _counting(_counting(_STR)),
    "three": _counting({"$ref": "#/$defs/two"}),
}


@pytest.mark.parametrize(
    ("schema", "deep"),
    [
        (_COUNTS["plain"], 0),
        (_COUNTS["one"], 1),
        (_COUNTS["two"], 2),
        (_COUNTS["three"], 3),
        ({"allOf": [_COUNTS["two"], _COUNTS["one"], _COUNTS["plain"]]}, 2),
        *(({"$ref": f"#/$defs/{name}"}, deep) for deep, name in enumerate(_COUNTS)),
        # Read again from what the compile kept of the reference.
        ({"allOf": [{"$ref": "#/$defs/two"}, {"items": {"$ref": "#/$defs/two"}}]}, 2),
        ({"allOf": [{"$ref": "#/$defs/two"}, {"$ref": "#/$defs/plain"}]}, 2),
    ],
)
def test_a_test_keeps_answers_where_two_stand_inside_each_other_below_it(schema, deep, kept):
    """Around fewer it asks as often as keywords are written, and pays nothing to keep them."""
    compiler = Compiler({"$defs": _COUNTS})
    built = compiler.compile(schema)
    assert compiler._deep == deep
    made = len(kept)
    assert made == max(0, deep - 2)
    compiler.shared(schema_module._counted, [schema], 2)
    assert compiler._deep == deep + 1
    assert (len(kept) > made) == (deep > 1)
    # A reading handed the sets is told as much of each.
    compiler = compiler.replace(by_clauses=False, by_predicate=False)
    assert compiler.compile(schema) == built
    assert compiler._deep == deep


def test_a_reference_asked_as_a_predicate_keeps_answers_around_two_tests(kept):
    """Its own test is one more, whether its set is built now or by the reading before."""
    for handed in (False, True):
        for deep, name in enumerate(_COUNTS):
            compiler = Compiler({"$defs": _COUNTS}, by_predicate=not handed)
            if handed:
                compiler.compile({"$ref": f"#/$defs/{name}"})
                compiler = compiler.replace(by_clauses=False, by_predicate=True)
            kept.clear()
            compiler.compile({"$ref": f"#/$defs/{name}"})
            # The reference inside `three` is a test as well.
            inside = name == "three"
            assert compiler._deep == deep + 1 + inside
            assert kept.count("a set") == (deep > 1) + inside


@pytest.mark.parametrize("least", [0, 1, 2, 3, 3.0, 4])
@pytest.mark.parametrize(
    "written",
    [
        {"prefixItems": [_INT, _INT, _INT]},
        {"prefixItems": [_INT, _INT, _INT], "items": {"type": "string"}},
        {"allOf": [{"prefixItems": [_INT, _INT, _INT]}], "unevaluatedItems": {"type": "string"}},
    ],
)
def test_a_prefix_beside_a_least_length_is_the_set_of_the_two(written, least):
    """Beside one that refuses each shorter array the prefix is one list, and the set the same."""
    beside = compile_schema({"type": "array", **written, "minItems": least})
    apart = compile_schema({"type": "array", "allOf": [written, {"minItems": least}]})
    lists = [[*items] for n in range(6) for items in itertools.product((1, "a"), repeat=n)]
    assert [*map(beside.is_valid, lists)] == [*map(apart.is_valid, lists)]
    assert beside.relation_to(apart) == apart.relation_to(beside) == "subset"


@pytest.mark.parametrize("keyword", ["items", "unevaluatedItems"])
def test_an_array_shorter_than_its_prefix_is_told_by_its_length(keyword):
    schema = {"type": "array", "prefixItems": [_INT, _INT, _INT], keyword: False}

    def told(least: int) -> list[tuple[object, object]]:
        compiler = Compiler({**schema, "minItems": least})
        with pytest.raises(ValidationError) as refused:
            compiler.compile(compiler.root).validate([1])
        return [(one["keyword"], one["code"]) for one in compiler.failures(refused.value, [1])]

    assert told(3) == [("minItems", "list_length")]
    # Two lengths are left of four, and none is told as the one the array lacks.
    assert told(2) == [("minItems", "too_short")]


def test_a_fixed_array_is_one_list():
    fixed = {"type": "array", "prefixItems": [_INT, _INT], "items": False, "minItems": 2}
    assert "union" not in repr(compile_schema(fixed))
    assert "union" in repr(compile_schema({**fixed, "minItems": 1}))
    left = {**fixed, "unevaluatedItems": False}
    del left["items"]
    assert "union([]" not in repr(compile_schema(left))


def test_a_set_of_unevaluated_read_again_is_as_many_tests_deep():
    """It is the set the first reading built, so a test around it keeps its answers."""
    held = {"$ref": "#", "unevaluatedItems": _COUNTS["two"]}
    compiler = Compiler({"contains": held, "prefixItems": [_INT]})
    compiler.compile(compiler.root)
    [(key, (_, needs))] = [one for one in compiler._scoped.items() if len(one[0]) == 3]
    assert not needs
    assert compiler._tested[key] == compiler._deep == 2
    # Told by the set kept, and by nothing beside it.
    compiler._tested = {key: 7}
    compiler._deep = 0
    compiler.compile(held)
    assert compiler._deep == 7
    compiler._tested = {}
    compiler._deep = 0
    compiler.compile(held)
    assert compiler._deep == 0


def test_each_set_kept_is_as_many_tests_deep_as_its_own_schema_says():
    """What is read before it is not counted as its own, and is still what stands beside it."""
    compiler = Compiler({"$defs": _COUNTS})
    compiler.compile(
        {"allOf": [_COUNTS["two"], {"$ref": "#/$defs/plain"}, {"$ref": "#/$defs/one"}]}
    )
    assert compiler._deep == 2
    assert [*compiler._tested.values()] == [1]
    # A set of its own under a keyword whose reading leads back to it, and is begun again.
    held = {"$ref": "#", "unevaluatedItems": _INT}
    compiler = Compiler({"contains": held, "prefixItems": [_INT], "$defs": _COUNTS})
    compiler.compile({"allOf": [_COUNTS["two"], held]})
    assert compiler._deep == 2
    assert any(len(key) == 3 for key in compiler._scoped)
    assert compiler._tested == {}


def test_a_test_in_a_fixpoint_keeps_answers(kept):
    """Its set reads the placeholder, whose fixpoint holds the test."""
    compile_schema(_recursive_count(maxContains=1))
    assert set(kept) == {"a test"}
    kept.clear()
    compile_schema({**_recursive_count(), "maxItems": 4})
    assert kept == []


@pytest.mark.parametrize(
    "counts",
    [{"maxContains": 1}, {"minContains": 2}, {"minContains": 1, "maxContains": 2}],
)
def test_a_count_inside_itself_is_the_specified_one(counts):
    """Kept or asked, the answer at each node is the one `jsonschema` gives."""
    schema = _recursive_count(**counts)
    s, package = compile_schema(schema), jsonschema.Draft202012Validator(schema)
    values: list[Any] = [1, {}, {"ok": 1}, {"kids": 3}]
    leaf = {"ok": 1}
    for _ in range(3):
        values += [{"ok": 1, "kids": [*kids]} for kids in ([values[-1], leaf], [leaf, leaf, leaf])]
        values += [{"ok": 1, "kids": [values[-1], values[-2], values[-1]]}, {"kids": [values[-1]]}]
    answers = [package.is_valid(value) for value in values]
    assert set(answers) == {True, False}
    assert [s.is_valid(value) for value in values] == answers


def test_the_import_compiles_no_pattern_and_loads_no_module_few_documents_need():
    """Each is met where a document is read: a Script, an anchored branch, an older anchor."""
    program = (
        "import re, sys\n"
        "import valgebra, annotated_types\n"
        "before, compiled, compile = set(sys.modules), [], re.compile\n"
        "re.compile = lambda text, flags=0: compiled.append(text) or compile(text, flags)\n"
        "import valgebra_jsonschema\n"
        "from valgebra_jsonschema import patterns, schema\n"
        "few = {patterns._SCRIPT, patterns._FLAGGED, patterns._WRITTEN_RANGE}\n"
        "few |= {schema._OPENING, schema._OLDER_ANCHOR, schema._WORDS}\n"
        "assert all(type(text) is str for text in few) and not few & set(compiled)\n"
        "assert 'threading' not in set(sys.modules) - before\n"
        "assert valgebra_jsonschema.compile_schema({'pattern': '^a'}).is_valid('ab')\n"
    )
    subprocess.run([sys.executable, "-c", program], check=True)  # noqa: S603 - a fixed program
