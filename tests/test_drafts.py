"""What a draft defines is what a schema of it is read by: its names, and what they mean."""

import copy
import itertools
import json
import random
import re
from collections.abc import Callable
from typing import Any
from urllib.parse import quote

import jsonschema
import pytest
from jsonschema_specifications import REGISTRY
from referencing.exceptions import Unresolvable
from valgebra import ValidationError

from valgebra_jsonschema import (
    Compiler,
    Unsupported,
    UnsupportedDialect,
    compile_schema,
    ignored_keywords,
    older,
    upgrade,
)
from valgebra_jsonschema import schema as schema_module
from valgebra_jsonschema.schema import MAX_NESTING

DRAFTS: dict[int | None, str] = {
    None: "https://json-schema.org/draft/2020-12/schema",
    2019: "https://json-schema.org/draft/2019-09/schema",
    7: "http://json-schema.org/draft-07/schema#",
    6: "http://json-schema.org/draft-06/schema#",
    4: "http://json-schema.org/draft-04/schema#",
}
#: The keyword a draft before 2019-09 names a schema object by, its fragment the name.
NAMED_BY = {7: "$id", 6: "$id", 4: "id"}
#: Every name of three characters or fewer, of one of each kind an anchor may hold or may not.
NAMES = ["".join(n) for size in range(4) for n in itertools.product("a9_:-. é", repeat=size)]


def _pattern(draft: int | None) -> re.Pattern[str]:
    """Return the pattern the draft's meta-schema holds ``$anchor`` to."""
    core: Any = REGISTRY.contents(f"{DRAFTS[draft].rpartition('/')[0]}/meta/core")
    held = core["$defs"]["anchorString"] if draft is None else core["properties"]["$anchor"]
    return re.compile(held["pattern"])


def _to(name: str, named: dict[str, Any], draft: int | None) -> dict[str, Any]:
    """Return a document of the draft whose set is the one of ``named``, which ``name`` names."""
    holds = {"$defs": {"d": named}} if draft in (None, 2019) else {"definitions": {"d": named}}
    return {"$schema": DRAFTS[draft], **holds, "allOf": [{"$ref": f"#{quote(name, safe=':')}"}]}


@pytest.mark.parametrize("draft", [None, 2019])
def test_an_anchor_is_a_name_the_drafts_meta_schema_admits(draft) -> None:
    admitted = _pattern(draft)
    integers = compile_schema({"type": "integer"})
    found = 0
    for name in NAMES:
        document = _to(name, {"$anchor": name, "type": "integer"}, draft)
        if admitted.search(name):
            found += 1
            assert compile_schema(document) == integers, name
            continue
        with pytest.raises(Unsupported):
            compile_schema(document)
        # It is the anchor that is refused, wherever it stands.
        with pytest.raises(Unsupported, match=re.escape(f"keyword '$anchor' holds {name!r}")):
            compile_schema({"$schema": DRAFTS[draft], "$anchor": name})
    assert found == {None: 62, 2019: 43}[draft]


@pytest.mark.parametrize("draft", [None, 2019])
@pytest.mark.parametrize("value", [None, True, 5, ["a"], {"a": 1}])
def test_an_anchor_that_is_no_string_is_refused_as_written(draft, value) -> None:
    with pytest.raises(Unsupported, match=re.escape(f"keyword '$anchor' holds {value!r}")):
        compile_schema({"$schema": DRAFTS[draft], "$anchor": value})


def test_the_two_drafts_admit_names_the_other_does_not() -> None:
    for name, admitting in (("a:b", 2019), ("_a", None), ("a.b-1_", 2019), ("a.b-1_", None)):
        document = _to(name, {"$anchor": name, "type": "integer"}, admitting)
        assert compile_schema(document).is_valid(1)
        assert _pattern(admitting).search(name)
    assert not _pattern(None).search("a:b")
    assert not _pattern(2019).search("_a")


@pytest.mark.parametrize("draft", NAMED_BY)
def test_a_plain_name_in_an_older_identifier_names_its_schema(draft) -> None:
    """Drafts 7 (section 8.2.3) and 6 (9.2) spell the name as draft 2019-09 spells ``$anchor``.

    Any other fragment is left undefined there, and is read by nothing where nothing names it.
    """
    spelled = _pattern(2019)
    integers = compile_schema({"type": "integer"})
    for name in NAMES:
        document = _to(name, {NAMED_BY[draft]: f"#{name}", "type": "integer"}, draft)
        if spelled.search(name):
            assert compile_schema(document) == integers, name
            package = jsonschema.validators.validator_for(document)(document)
            assert [package.is_valid(value) for value in (1, "a")] == [True, False]
        # Where nothing names it, the name asserts nothing, whatever it is.
        document |= {"allOf": [document["definitions"].pop("d")]}
        assert compile_schema(document) == integers, name


def test_a_name_with_a_colon_is_found_from_another_resource() -> None:
    named = {"$id": "http://example.com/e", "$defs": {"d": {"$anchor": "a:b", "type": "integer"}}}
    supplied = {"$schema": DRAFTS[2019], "$anchor": "a:b", "type": "string"}
    schema = {
        "$schema": DRAFTS[2019],
        "$defs": {"e": named},
        "properties": {
            "in": {"$ref": "http://example.com/e#a:b"},
            "out": {"$ref": "http://example.com/s#a:b"},
        },
    }
    admits = compile_schema(schema, documents={"http://example.com/s": supplied})
    assert admits.is_valid({"in": 1, "out": "a"})
    assert not admits.is_valid({"in": "a"})
    assert not admits.is_valid({"out": 1})


#: Each in-place keyword a ``contains`` reaches an ``unevaluatedItems`` through.
REACHED: dict[str, Any] = {
    "beside": lambda found: found,
    "allOf": lambda found: {"allOf": [found]},
    "anyOf": lambda found: {"anyOf": [found, False]},
    "oneOf": lambda found: {"oneOf": [False, found]},
    "if": lambda found: {"if": found},
    "then": lambda found: {"if": True, "then": found},
    "else": lambda found: {"if": False, "else": found},
    "$ref": lambda found: {"$ref": "#/$defs/f", "$defs": {"f": found}},
}


@pytest.mark.parametrize("reached", REACHED)
@pytest.mark.parametrize("found", [{"type": "integer"}, {}, True])
def test_a_contains_evaluates_its_items_in_draft_2020_12_alone(reached, found) -> None:
    """Section 9.3.1.3 of draft 2019-09 reads ``items`` and ``additionalItems``, no ``contains``.

    python-jsonschema counts the items there too, and jsonschema-rs answers as the text does.
    """
    schema = {**REACHED[reached]({"contains": found}), "unevaluatedItems": {"type": "string"}}
    values = ([1], [1, "a"], ["a"], [1, None], [])
    counted = compile_schema({"$schema": DRAFTS[None], **schema})
    package = jsonschema.Draft202012Validator(schema)
    assert [counted.is_valid(v) for v in values] == [package.is_valid(v) for v in values]
    assert counted.is_valid([1])

    apart = {"$schema": DRAFTS[2019], **schema}
    admits = compile_schema(apart)
    assert not any(admits.is_valid(v) for v in ([1], [1, "a"], [1, None]))
    if reached != "if":
        assert admits.is_valid(["a"]) is (found != {"type": "integer"})
    assert jsonschema.Draft201909Validator(apart).is_valid([1])


def test_a_failure_past_an_older_contains_is_named_by_the_unevaluated_keyword() -> None:
    schema = {
        "$schema": DRAFTS[2019],
        "contains": {"type": "integer"},
        "unevaluatedItems": {"type": "string"},
    }
    compiler = Compiler(upgrade(schema, 2019))
    assert compiler.keywords_failed([1], []) == [("unevaluatedItems", "/unevaluatedItems")]
    assert compiler.keywords_failed(["a"], []) == [("contains", "/contains")]
    # The schema stays the one written, wherever it is asked for.
    assert compiler.at("/contains/type") == {"type": "integer"}


@pytest.mark.parametrize("asking", [None, 2019])
@pytest.mark.parametrize("draft", [None, 2019, 7, 6])
def test_a_contains_is_read_in_the_draft_of_the_document_holding_it(asking, draft) -> None:
    """A document is read in its own dialect, and draft 2020-12's ``contains`` alone evaluates.

    jsonschema-rs answers alike, and python-jsonschema counts the items in every draft.
    """
    supplied = {"$schema": DRAFTS[draft], "contains": {"type": "integer"}}
    schema = {
        "$schema": DRAFTS[asking],
        "$ref": "http://example.com/s",
        "unevaluatedItems": False,
    }
    admits = compile_schema(schema, documents={"http://example.com/s": supplied})
    assert admits.is_valid([1]) is (draft is None)


@pytest.mark.parametrize("first", [None, 2019])
def test_two_drafts_of_one_text_are_two_sets_inside_a_recursion(first) -> None:
    """A count inside a recursion is a predicate found by its text, which the two drafts share."""
    left = {"anyOf": [{"const": 1}, {"$ref": "#"}]}
    lists = {"contains": {"type": "integer"}, "unevaluatedItems": left, "type": "array"}
    text = {"type": "array", "contains": lists, "minContains": 2}
    # Both are held at once, since a predicate is shared while a set holding it lives.
    read = {
        draft: compile_schema({**text, "$schema": DRAFTS[draft]})
        for draft in (first, 2019 if first is None else None)
    }
    # `[1]` is counted in both. `[2]` is where its item is evaluated, and `[]` in neither, so that
    # the lists are counted and not all found inside.
    for value, counted, apart in (
        ([[1], [2], []], True, False),
        ([[1], [1], []], True, True),
        ([[1], []], False, False),
    ):
        # A level down, the count is the recursion's own; the outermost is compiled beside it.
        for held in (value, [[1, value], [1, value], []]):
            assert read[None].is_valid(held) is counted
            assert read[2019].is_valid(held) is apart


def _draft_4(identifier: dict[str, str]) -> dict[str, Any]:
    """Return a draft-04 document whose definitions hold ``identifier`` and name one another."""
    return {
        "$schema": DRAFTS[4],
        "definitions": {
            "count": {"type": "integer"},
            "path": {**identifier, "properties": {"n": {"$ref": "#/definitions/count"}}},
        },
        "properties": {"p": {"$ref": "#/definitions/path"}},
    }


def test_an_identifier_later_drafts_write_names_nothing_in_draft_4() -> None:
    """Draft 4 writes ``id`` (section 7.2), and an ``$id`` is a keyword it does not define."""
    plain, schema = _draft_4({}), _draft_4({"$id": "/definitions/path"})
    assert ignored_keywords(plain) == []
    assert ignored_keywords(schema) == [("$id", "/definitions/path/$id")]
    assert compile_schema(schema) == compile_schema(plain)
    package = jsonschema.Draft4Validator(schema)
    for value in ({"p": {"n": 1}}, {"p": {"n": "a"}}, {"p": 1}):
        assert compile_schema(schema).is_valid(value) == package.is_valid(value)
    # An `id` there starts a resource, whose root the pointer does not reach.
    with pytest.raises(Unsupported, match="names nothing"):
        compile_schema(_draft_4({"id": "/definitions/path"}))


def test_draft_4_reads_its_own_identifier_beside_a_later_one() -> None:
    named = {"id": "http://example.com/a", "$id": "http://example.com/b", "type": "integer"}
    schema = {"$schema": DRAFTS[4], "definitions": {"d": named}}
    admits = compile_schema({**schema, "allOf": [{"$ref": "http://example.com/a"}]})
    assert admits == compile_schema({"type": "integer"})
    with pytest.raises(Unsupported, match="does not hold"):
        compile_schema({**schema, "allOf": [{"$ref": "http://example.com/b"}]})
    assert ignored_keywords(schema) == [("$id", "/definitions/d/$id")]
    # A property of either name is a name.
    names = {"$schema": DRAFTS[4], "properties": {"id": {"type": "null"}, "$id": {"type": "null"}}}
    assert upgrade(names, 4) == {"$schema": DRAFTS[None], "properties": names["properties"]}


@pytest.mark.parametrize("draft", [2019, 7, 6])
def test_draft_4s_identifier_is_no_keyword_of_a_later_draft(draft) -> None:
    named = {"id": "http://example.com/a", "type": "integer"}
    schema = {"$schema": DRAFTS[draft], "definitions": {"d": named}}
    assert ignored_keywords(schema) == [("id", "/definitions/d/id")]
    assert upgrade(schema, draft) == {**schema, "$schema": DRAFTS[None]}
    with pytest.raises(Unsupported, match="does not hold"):
        compile_schema({**schema, "allOf": [{"$ref": "http://example.com/a"}]})


def test_draft_4s_flags_are_read_in_an_object_holding_nothing_else_a_draft_changed() -> None:
    schema = {
        "$schema": DRAFTS[4],
        "additionalProperties": {"minimum": 3, "exclusiveMinimum": True, "maximum": 5},
    }
    admits = compile_schema(schema)
    assert [admits.is_valid({"a": n}) for n in (3, 4, 5, 6)] == [False, True, True, False]


#: One text every draft reads apart, by the keywords it knows: draft 6 added ``contains``, draft 7
#: ``if``, draft 2019-09 ``minContains`` and draft 2020-12 ``prefixItems``.
TEXT: dict[str, Any] = {
    "type": "array",
    "contains": {"type": "string"},
    "if": {"minItems": 4},
    "then": False,
    "minContains": 2,
    "prefixItems": [{"type": "integer"}],
}
#: What each draft admits of `ASKED`.
ASKED = ([1], [1, "a", "b", "c"], [1, "a"], ["a", "b"], [1, "a", "b"], 1)
READ: dict[int | None, tuple[bool, ...]] = {
    4: (True, True, True, True, True, False),
    6: (False, True, True, True, True, False),
    7: (False, False, True, True, True, False),
    2019: (False, False, False, True, True, False),
    None: (False, False, False, False, True, False),
}


def _asked(schema: Any, **given: Any) -> tuple[bool, ...]:
    admits = compile_schema(schema, **given)
    return tuple(admits.is_valid(value) for value in ASKED)


def _package(schema: Any) -> tuple[bool, ...]:
    """Return what python-jsonschema admits of `ASKED`, a document naming no draft as 2020-12's."""
    kind = jsonschema.validators.validator_for(schema, default=jsonschema.Draft202012Validator)
    return tuple(kind(schema).is_valid(value) for value in ASKED)


def _placed(outer: int | None, inner: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Return a document of ``outer`` reading ``inner`` in place, and one for each reference."""
    held = "$defs" if outer in (None, 2019) else "definitions"
    pointed = {held: {"r": inner}, "allOf": [{"$ref": f"#/{held}/r"}]}
    placed = {"in place": {"allOf": [inner]}, "by pointer": pointed}
    if outer in (None, 2019):
        content = {"contentSchema": inner, "allOf": [{"$ref": "#/contentSchema"}]}
        placed["in contentSchema"] = content
    if "$id" in inner or (outer == 4 and "id" in inner):
        named = {"$ref": "http://example.com/r"}
        placed["by its URI"] = {held: {"r": inner}, "allOf": [named]}
    return {how: {"$schema": DRAFTS[outer], **schema} for how, schema in placed.items()}


@pytest.mark.parametrize("draft", DRAFTS)
def test_one_text_is_five_sets_in_the_five_drafts(draft) -> None:
    schema = {"$schema": DRAFTS[draft], **TEXT}
    assert _asked(schema) == _package(schema) == READ[draft]
    assert len(set(READ.values())) == len(READ)


@pytest.mark.parametrize("identified", [True, False])
@pytest.mark.parametrize(("outer", "inner"), list(itertools.product(DRAFTS, repeat=2)))
def test_a_schema_inside_a_document_is_read_in_the_draft_it_declares(
    outer, inner, identified
) -> None:
    """Section 9.3.2 of draft 2020-12 lets an embedded resource declare a dialect of its own.

    Draft 2019-09 (section 8.1.1) leaves two dialects in one document to the implementation, and
    each draft forbids a ``$schema`` on a schema that starts no resource. python-jsonschema and
    jsonschema-rs read either in the draft it names, in a document of any draft.
    """
    keyword = "id" if (outer, inner) == (4, 4) else "$id"
    identifier = {keyword: "http://example.com/r"} if identified else {}
    held = {"$schema": DRAFTS[inner], **identifier, **TEXT}
    for how, schema in _placed(outer, held).items():
        assert _asked(schema) == READ[inner], how
        # Draft 4 does not know `$id`, by which a later draft's document names the schema.
        if not (how == "by its URI" and inner == 4 != outer):
            assert _package(schema) == READ[inner], how
    # A document that declares no draft is draft 2020-12's.
    if outer is None:
        undeclared = {"allOf": [held]}
        assert _asked(undeclared) == _package(undeclared) == READ[inner]


@pytest.mark.parametrize("drafts", list(itertools.permutations(DRAFTS, 3)))
def test_a_dialect_inside_a_dialect_is_read_at_each_depth(drafts) -> None:
    outer, middle, inner = drafts
    innermost = {"$schema": DRAFTS[inner], "title": "innermost", "properties": {"t": TEXT}}
    held = {
        "$schema": DRAFTS[middle],
        "properties": {"t": TEXT, "inside": innermost},
        "definitions": {"i": innermost},
    }
    schema = {
        "$schema": DRAFTS[outer],
        "properties": {"t": TEXT, "held": held},
        "definitions": {"m": held},
        "additionalProperties": {"allOf": [{"$ref": "#/definitions/m/definitions/i"}]},
    }
    admits = compile_schema(schema)
    package = jsonschema.validators.validator_for(schema)(schema)
    wraps: list[tuple[int | None, Any]] = [
        (outer, lambda v: {"t": v}),
        (middle, lambda v: {"held": {"t": v}}),
        (inner, lambda v: {"held": {"inside": {"t": v}}}),
        (inner, lambda v: {"pointed": {"t": v}}),
    ]
    for draft, wrap in wraps:
        given = [wrap(value) for value in ASKED]
        assert tuple(admits.is_valid(value) for value in given) == READ[draft]
        assert tuple(package.is_valid(value) for value in given) == READ[draft]


def _nest(rng: random.Random, draft: int | None, depth: int) -> dict[str, Any]:
    """Return a schema of `TEXT`'s keywords and others, some of its subschemas in other drafts."""

    def below() -> dict[str, Any]:
        if depth and rng.random() < 0.5:
            own = rng.choice(list(DRAFTS))
            return {"$schema": DRAFTS[own], **_nest(rng, own, depth - 1)}
        return (
            _nest(rng, draft, depth - 1) if depth else {"type": rng.choice(["integer", "string"])}
        )

    drawn = {
        **{keyword: lambda held=held: held for keyword, held in TEXT.items() if keyword != "then"},
        "contains": below,
        "then": below,
        "allOf": lambda: [below()],
        "not": below,
        "dependentSchemas": lambda: {"a": below()},
        "properties": lambda: {"a": below()},
        "const": lambda: [1, "a"],
    }
    if draft is not None:
        drawn |= {"items": lambda: [below(), below()], "additionalItems": below}
        # Beside an `items` array draft 2020-12 has no `prefixItems`, and no other reads one.
        del drawn["prefixItems"]
    return {keyword: drawn[keyword]() for keyword in rng.sample(sorted(drawn), rng.randint(1, 4))}


@pytest.mark.parametrize("draft", DRAFTS)
def test_drawn_schemas_of_several_drafts_are_read_as_the_package_reads_them(draft) -> None:
    rng = random.Random(f"dialects:{draft}")
    values = [*ASKED, [], [1, 1], ["a", 1], {}, {"a": 1}, {"a": ["a"]}, {"a": [1, "a", "b"]}, "a"]
    seen = {True: 0, False: 0}
    apart = 0
    for _ in range(800):
        schema = {"$schema": DRAFTS[draft], **_nest(rng, draft, 3)}
        admits = compile_schema(schema)
        package = jsonschema.validators.validator_for(schema)(schema)
        for value in values:
            assert admits.is_valid(value) == package.is_valid(value), (schema, value)
            seen[package.is_valid(value)] += 1
        # Read in the outer draft alone, where that draft has the schema, another set.
        alone = package.evolve(schema=_undeclared(schema))
        if type(package)(package.META_SCHEMA).is_valid(alone.schema):
            apart += any(package.is_valid(value) != alone.is_valid(value) for value in values)
    assert min(seen.values()) > 2000, seen
    assert apart > 10, apart


def _undeclared(schema: Any) -> Any:
    """Return ``schema`` with no ``$schema`` inside it."""
    if isinstance(schema, list):
        return [_undeclared(held) for held in schema]
    if not isinstance(schema, dict):
        return schema
    return {key: _undeclared(held) for key, held in schema.items() if key != "$schema"}


@pytest.mark.parametrize(("outer", "inner"), [(None, 2019), (2019, None), (7, 2019), (2019, 7)])
def test_an_anchor_below_a_change_of_dialect_is_the_inner_drafts(outer, inner) -> None:
    spelled = {None: "_a", 2019: "a:b", 7: "a:b"}
    held = "definitions" if outer == 7 else "$defs"

    def document(name: str) -> dict[str, Any]:
        named = {"$id": f"#{name}"} if inner == 7 else {"$anchor": name}
        within = {"items": {"definitions": {"n": {**named, "type": "integer"}}}}
        resource = {"$schema": DRAFTS[inner], "$id": "http://example.com/r", **within}
        reference = {"$ref": f"http://example.com/r#{name}"}
        return {"$schema": DRAFTS[outer], held: {"r": resource}, "allOf": [reference]}

    assert compile_schema(document(spelled[inner])) == compile_schema({"type": "integer"})
    assert compile_schema(document("a.b")) == compile_schema({"type": "integer"})
    with pytest.raises(Unsupported, match="anchor"):
        compile_schema(document("a:b" if inner is None else "-a"))


def test_an_ignored_keyword_is_the_one_the_draft_around_it_ignores() -> None:
    kept = {"prefixItems": [{}], "if": {}, "const": 1}
    schema: dict[str, Any] = {
        "$schema": DRAFTS[2019],
        **kept,
        "$defs": {
            "six": {
                "$schema": DRAFTS[6],
                **kept,
                "properties": {"back": {"$schema": DRAFTS[None], **kept}},
            },
            "four": {"$schema": DRAFTS[4], **kept, "id": "a", "items": {"not": kept}},
            "unread": {"$schema": "http://example.com/dialect", **kept},
        },
        "contentSchema": {"$schema": DRAFTS[7], "$ref": "#/$defs/six", **kept},
    }
    assert ignored_keywords(schema) == [
        ("prefixItems", "/prefixItems"),
        ("prefixItems", "/$defs/six/prefixItems"),
        ("if", "/$defs/six/if"),
        *((name, f"/$defs/four/{name}") for name in ("prefixItems", "if", "const", "id")),
        *((name, f"/$defs/four/items/not/{name}") for name in ("prefixItems", "if", "const")),
        ("prefixItems", "/$defs/unread/prefixItems"),
        *((name, f"/contentSchema/{name}") for name in ("prefixItems", "if", "const")),
    ]


@pytest.mark.parametrize("outer", [None, 2019, 7, 6])
def test_an_embedded_draft_4_schema_is_identified_as_its_document_says(outer) -> None:
    """Section 9.3.1 of draft 2020-12 has an embedded resource identify itself by ``$id``.

    An ``id`` there names nothing, so a pointer below it is read from the document's root.
    """
    held = {
        "$schema": DRAFTS[4],
        "id": "schemata/app",
        "definitions": {"n": {"type": "integer"}},
        "properties": {"n": {"$ref": "#/definitions/app/definitions/n"}},
    }
    schema = {"$schema": DRAFTS[outer], "definitions": {"app": held}}
    pointed = compile_schema({**schema, "allOf": [{"$ref": "#/definitions/app"}]})
    package = jsonschema.validators.validator_for(schema)
    for value in ({"n": 1}, {"n": "a"}, {}, 1):
        read = package({**schema, "allOf": [{"$ref": "#/definitions/app"}]}).is_valid(value)
        assert pointed.is_valid(value) == read
    with pytest.raises(Unsupported, match="does not hold"):
        compile_schema({**schema, "allOf": [{"$ref": "schemata/app"}]})


def test_a_supplied_document_holds_a_resource_of_another_draft() -> None:
    inner = {"$schema": DRAFTS[7], "$id": "http://example.com/r", **TEXT}
    for draft in (None, 2019):
        supplied = {"$schema": DRAFTS[draft], "$defs": {"r": inner}}
        for reference in ("http://example.com/s#/$defs/r", "http://example.com/r"):
            schema = {"$ref": reference, "properties": {"s": {"$ref": "http://example.com/s"}}}
            assert _asked(schema, documents={"http://example.com/s": supplied}) == READ[7]


def test_a_supplied_document_is_indexed_as_its_drafts_write_it() -> None:
    """Its anchors and identifiers are those of the schemas in their drafts, each named once."""
    uri = "http://example.com/s"
    seven = {"$schema": DRAFTS[7], "$id": "#seven", "items": [{"type": "integer"}]}
    nineteen = {"$schema": DRAFTS[2019], "$anchor": "a:b", "prefixItems": [{"type": "integer"}]}
    twenty = {"$dynamicAnchor": "n", "prefixItems": [{"type": "integer"}]}
    supplied = {"$schema": DRAFTS[None], "$defs": {"a": seven, "b": nineteen, "c": twenty}}
    for reference, admits in ((f"{uri}#seven", False), (f"{uri}#a:b", True), (f"{uri}#n", False)):
        for keyword in ("$ref", "$dynamicRef"):
            compiler = Compiler({keyword: reference}, documents={uri: supplied})
            assert compiler.compile(compiler.root).is_valid(["a"]) is admits, (keyword, reference)
            assert compiler.dynamic_anchors("n") == 1
    assert compile_schema({"$ref": uri}, documents={uri: supplied}) == compile_schema(True)
    assert seven["$id"] == "#seven"


@pytest.mark.parametrize("draft", DRAFTS)
def test_a_dialect_not_read_here_is_refused_in_draft_2020_12_alone(draft) -> None:
    """The older drafts read one in the draft around it, as both packages do."""
    held = {"$schema": "http://example.com/dialect", "$id": "http://example.com/r", **TEXT}
    schema = {"$schema": DRAFTS[draft], "allOf": [held]}
    if draft is not None:
        assert _asked(schema) == _package(schema) == READ[draft]
        return
    with pytest.raises(Unsupported, match="declares another dialect"):
        compile_schema(schema)


def test_one_walk_learns_whether_an_older_schema_is_held() -> None:
    """The document's own dialect is no older schema held in it, and draft 2020-12's is none."""
    seventh, last = {"$schema": DRAFTS[7]}, {"$schema": DRAFTS[None]}
    for held in ({}, [], 5, seventh, last, {**last, "allOf": [last]}, {"$schema": "a", "b": [{}]}):
        assert schema_module._check_nesting(held) is False, held
    for held in ({"a": seventh}, [seventh], {**last, "allOf": [{"not": seventh}, last]}):
        assert schema_module._check_nesting(held) is True, held


@pytest.mark.parametrize("draft", [2019, 7, 6, 4])
def test_a_draft_2020_12_document_keeps_its_own_beside_an_older_schema(draft) -> None:
    """What the package refuses in the document is refused, whatever a schema in it declares."""
    held = {"definitions": {"o": {"$schema": DRAFTS[draft], **TEXT}}}
    whys = {
        "$recursiveRef": "keyword '$recursiveRef' is not supported",
        "additionalItems": "keyword 'additionalItems' beside 'prefixItems'",
    }
    for keyword, why in whys.items():
        refused = {"prefixItems": [{}], keyword: {} if keyword == "additionalItems" else "#"}
        inner = {"$schema": DRAFTS[None], **refused}
        for schema in ({**held, **refused}, {**held, "allOf": [inner]}):
            with pytest.raises(Unsupported, match=re.escape(why)):
                compile_schema(schema)
    # A pointer finds a keyword no draft reads there, as it does in a document of one draft.
    malformed = {"items": [{}], "additionalItems": TEXT}
    document = {"$defs": {**held["definitions"], "m": malformed}}
    assert _asked({**document, "$ref": "#/$defs/m/additionalItems"}) == READ[None]
    # So neither is listed there as ignored, and in the older one each is.
    recursive = {"$schema": DRAFTS[None], "$recursiveRef": "#"}
    assert ignored_keywords({"$defs": {"a": recursive}}) == []
    older_one = {"$schema": DRAFTS[draft], "prefixItems": [], "not": recursive}
    assert ignored_keywords({"$defs": {"a": older_one}}) == [
        ("prefixItems", "/$defs/a/prefixItems"),
        ("$recursiveRef", "/$defs/a/not/$recursiveRef"),
    ]


def test_a_document_is_indexed_again_beside_a_supplied_one_holding_an_older_schema() -> None:
    """The root's names and every other document's are found as where none holds one."""
    inner = {"$schema": DRAFTS[7], "$id": "http://example.com/i", **TEXT}
    documents = {
        "http://example.com/mixed": {"$schema": DRAFTS[None], "$defs": {"i": inner}},
        "http://example.com/fourth": {
            "$schema": DRAFTS[4],
            "definitions": {"n": {"id": "http://example.com/named", **TEXT}},
        },
    }
    root = {"$defs": {"n": {"$anchor": "n", **TEXT}}}
    for name, draft in (("i", 7), ("named", 4)):
        schema = {**root, "$ref": f"http://example.com/{name}"}
        assert _asked(schema, documents=documents) == READ[draft]
        both = {"allOf": [schema, {"$ref": "#n"}]}
        expected = tuple(map(all, zip(READ[draft], READ[None], strict=True)))
        assert _asked(both, documents=documents) == expected


def test_a_document_of_draft_2020_12_is_copied_as_it_is() -> None:
    held = {
        "$id": "http://example.com/r",
        "contains": {"items": [{}]},
        "dependencies": {"a": ["b"]},
    }
    schema = {
        "$schema": DRAFTS[None],
        "$defs": {"r": held, "c": {"$schema": "http://example.com/dialect"}},
        "items": {"const": {"$schema": DRAFTS[7]}},
        "contentSchema": held,
        "anyOf": [held],
        "additionalItems": {},
        "$ref": "#/$defs/r",
        "maximum": 5,
        "$anchor": "a",
    }
    copied = upgrade(schema, older(schema))
    assert copied == schema
    assert json.dumps(copied) == json.dumps(schema)
    # A property or a constant holding the words of an older draft's schema is none.
    named = {"properties": {"$schema": {"const": DRAFTS[7]}}, "default": {"$schema": DRAFTS[4]}}
    assert compile_schema(named).is_valid({"$schema": DRAFTS[7]})
    assert not compile_schema(named).is_valid({"$schema": 1})


#: A schema object of an older draft whose keywords draft 2020-12 lacks, or names otherwise, and
#: the pointers from it to a schema that part from the object itself.
POINTED: list[tuple[int, dict[str, Any], list[str]]] = [
    (6, {"if": TEXT, "then": {"items": [TEXT]}}, ["if", "then/items/0"]),
    (6, {"contentSchema": TEXT}, ["contentSchema"]),
    (4, {"contains": TEXT, "propertyNames": TEXT}, ["contains", "propertyNames"]),
    (7, {"dependentSchemas": {"a": TEXT}, "prefixItems": [TEXT]}, ["dependentSchemas/a"]),
    (7, {"prefixItems": [TEXT], "items": [{"type": "null"}]}, ["prefixItems/0"]),
    (7, {"items": [{}, TEXT], "additionalItems": TEXT}, ["items/1", "additionalItems"]),
    (7, {"additionalItems": TEXT}, ["additionalItems"]),
    (7, {"dependencies": {"a": TEXT, "b": ["a"]}}, ["dependencies/a"]),
    (7, {"$ref": "#", "properties": {"a": TEXT}, "items": [TEXT]}, ["properties/a", "items/0"]),
    (2019, {"items": [{}, TEXT], "additionalItems": TEXT}, ["items/1", "additionalItems"]),
    (2019, {"prefixItems": [TEXT]}, ["prefixItems/0"]),
    (2019, {"x-a": [TEXT], "not": {"x-a": TEXT}}, ["x-a/0", "not/x-a"]),
    (6, {"x-a": [TEXT], "if": {"x-a": TEXT}}, ["x-a/0", "if/x-a"]),
]


@pytest.mark.parametrize("outer", [*DRAFTS, "undeclared"])
@pytest.mark.parametrize(("draft", "held", "pointers"), POINTED)
def test_a_pointer_names_a_place_in_the_text_its_author_wrote(outer, draft, held, pointers) -> None:
    """It reaches a schema below a keyword `upgrade` drops or renames, read in the object's draft.

    RFC 6901 names a place in the document, and draft 2020-12 leaves open what a reference to one
    below an unknown keyword reads (section 9.4.2). jsonschema-rs reads it in the draft of the
    object, and python-jsonschema, which takes the draft of the reference, does where they are one.
    """
    for pointer in pointers:
        schema: dict[str, Any] = {
            "definitions": {"h": {"$schema": DRAFTS[draft], **held}},
            "allOf": [{"$ref": f"#/definitions/h/{pointer}"}],
        }
        if outer != "undeclared":
            schema["$schema"] = DRAFTS[outer]
        assert _asked(schema) == READ[draft], pointer
        if outer == draft:
            assert _package(schema) == READ[draft], pointer
        supplied = {"http://example.com/s": schema}
        reference = {"$ref": f"http://example.com/s#/definitions/h/{pointer}"}
        assert _asked(reference, documents=supplied) == READ[draft], pointer


#: Places no keyword reads a schema at, and the pointer to one held there.
VALUED: list[tuple[dict[str, Any], str]] = [
    ({"x-a": {"t": TEXT}}, "x-a/t"),
    ({"x-a": [{"b/c": [1, TEXT]}]}, "x-a/0/b~1c/1"),
    ({"x-a": {"~0": TEXT}}, "x-a/~00"),
    ({"default": TEXT}, "default"),
    ({"properties": {"a": {"not": {"x-a": TEXT}}}}, "properties/a/not/x-a"),
    ({"allOf": [{"items": {"x-a": TEXT}}]}, "allOf/0/items/x-a"),
    ({"allOf": [{"x-a": TEXT}]}, "allOf/0/x-a"),
    # Named as a keyword that holds schemas is, below one that holds none.
    ({"x-a": {"definitions": TEXT}}, "x-a/definitions"),
    ({"x-a": {"properties": {"definitions": TEXT}}}, "x-a/properties/definitions"),
]


@pytest.mark.parametrize("draft", DRAFTS)
@pytest.mark.parametrize(("held", "pointer"), VALUED)
def test_a_schema_no_keyword_reads_is_read_in_the_draft_around_it(draft, held, pointer) -> None:
    """Draft 2020-12 leaves open what such a reference reads (section 9.4.2), and both packages
    read the target in the draft of the document: here, of the schema object holding it.
    """
    schema = {"$schema": DRAFTS[draft], **held, "additionalProperties": {"$ref": f"#/{pointer}"}}
    package = jsonschema.validators.validator_for(schema)(schema)
    admits = compile_schema(schema)
    for value, holds in zip(ASKED, READ[draft], strict=True):
        assert admits.is_valid({"k": value}) == package.is_valid({"k": value}) == holds, value
    # A resource in another document is read so, and so is a supplied one. Draft 2020-12 names no
    # resource by draft-04's `id`.
    identifier = NAMED_BY.get(draft or 2020, "$id")
    resource = {"$schema": DRAFTS[draft], identifier: "http://example.com/r", **held}
    reference = {"$ref": f"http://example.com/r#/{pointer}"}
    for outer in {draft, None if draft != 4 else draft}:
        assert (
            _asked({"$schema": DRAFTS[outer], "$defs": {"r": resource}, "allOf": [reference]})
            == (READ[draft])
        )
    assert _asked(reference, documents={"http://example.com/r": resource}) == READ[draft]


@pytest.mark.parametrize(
    ("draft", "held", "pointer"),
    [
        (7, {"dependentRequired": {"a": TEXT}}, "dependentRequired/a"),
        (6, {"dependentRequired": {"a": [TEXT]}}, "dependentRequired/a/0"),
        (4, {"const": TEXT}, "const"),
        (4, {"const": {"not": TEXT}}, "const/not"),
        (6, {"x-a": TEXT}, "x-a"),
    ],
)
def test_a_schema_in_a_keyword_left_out_is_read_in_the_draft_around_it(
    draft, held, pointer
) -> None:
    for beside in ({}, {"$ref": "#/definitions/any"}):
        schema = {
            "$schema": DRAFTS[draft],
            "definitions": {"h": {**beside, **held}, "any": {}},
            "allOf": [{"$ref": f"#/definitions/h/{pointer}"}],
        }
        assert _asked(schema) == _package(schema) == READ[draft]
    # A boolean is a schema too.
    for holds in (True, False):
        schema = {
            "$schema": DRAFTS[6],
            "definitions": {"a": {"if": holds}, "b": {"$ref": "#", "x-a": holds, "maximum": 1}},
            "allOf": [{"$ref": "#/definitions/a/if"}, {"$ref": "#/definitions/b/x-a"}],
        }
        assert _asked(schema) == _package(schema) == (holds,) * len(ASKED)


def test_a_schema_no_keyword_reads_is_read_beside_a_reference_and_under_its_own_draft() -> None:
    beside = {"$schema": DRAFTS[6], "$ref": "#/x-a/t", "x-a": {"t": TEXT, "u": 1}}
    assert _asked(beside) == _package(beside) == READ[6]
    # A resource that declares no draft is read in the one around it, whoever names it.
    named = {"$id": "http://example.com/r", "x-a": {"t": TEXT}}
    held = {"$schema": DRAFTS[6], "definitions": {"r": named}}
    pointed = {**held, "allOf": [{"$ref": "http://example.com/r#/x-a/t"}]}
    assert _asked(pointed) == _package(pointed) == READ[6]
    # Given to `upgrade` with its draft, or supplied beside a document of it, one names none.
    supplied = {"http://example.com/s": {"x-a": TEXT}}
    reference = {"$ref": "http://example.com/s#/x-a"}
    for draft in (2019, 7, 6, 4):
        for undeclared in ({"$ref": "#/x-a"}, {"definitions": {}, "allOf": [{"$ref": "#/x-a"}]}):
            assert _asked(upgrade({**undeclared, "x-a": TEXT}, draft)) == READ[draft]
        beside = {"$schema": DRAFTS[draft], **reference}
        assert _asked(beside, documents=supplied) == READ[draft]
    # The schema named is read in the draft it declares, and a value around it declares none.
    for draft, own in itertools.permutations(DRAFTS, 2):
        value = {"$schema": DRAFTS[own], "x-b": [TEXT], "not": {"$schema": DRAFTS[own], **TEXT}}
        held = {"$schema": DRAFTS[draft], "x-a": value}
        for step, read in (("x-b/0", draft), ("not", own)):
            pointed = {**held, "allOf": [{"$ref": f"#/x-a/{step}"}]}
            assert _asked(pointed) == _package(pointed) == READ[read]
            if draft is None:
                del pointed["$schema"]
                assert _asked(pointed) == READ[read]
                document = {"http://example.com/s": {"x-a": value}}
                reference = {"$ref": f"http://example.com/s#/x-a/{step}"}
                assert _asked(reference, documents=document) == READ[read]


#: Each way a `Compiler` reads its document, asked of the part under the property `a`.
READERS: dict[str, Callable[[Compiler, dict[str, Any]], object]] = {
    "compile": lambda c, _: c.compile(c.root),
    "compile a part": lambda c, part: c.compile(part),
    "compile_closed": lambda c, part: c.compile_closed(part),
    "below": lambda c, _: c.below(("a",)),
    "properties": lambda c, _: c.properties(),
    "keywords_failed": lambda c, _: c.keywords_failed({"a": 1}, ("a",)),
    "at": lambda c, _: c.at("/properties/a"),
    "resolve": lambda c, _: c.resolve("#/$defs/i"),
}


@pytest.mark.parametrize("reader", READERS)
def test_a_compiler_reads_no_part_of_a_document_as_a_draft_it_is_not_of(reader) -> None:
    """Drafts 7, 6 and 4 ignore the siblings of a `$ref`, and read as 2020-12's they assert."""
    read = READERS[reader]
    held = {"$defs": {"i": {"type": "integer"}}}
    part = {"allOf": [{"$ref": "#/$defs/i", "minimum": 5}]}
    for draft in (2019, 7, 6, 4):
        named = "2019-09" if draft == 2019 else f"0{draft}"
        root = {"$schema": DRAFTS[draft], "properties": {"a": part}, **held}
        with pytest.raises(
            Unsupported, match=f"^a draft-{named} document is read through `upgrade"
        ):
            read(Compiler(root), part)
        inner = {"$schema": DRAFTS[draft], **part}
        root = {"properties": {"a": inner}, **held}
        for document in (root, {"$schema": DRAFTS[None], **root}):
            with pytest.raises(Unsupported, match=r"through `upgrade\(document, None\)` first"):
                read(Compiler(document), inner)
            # Rewritten, it is read, and so is a value of it that names a draft and is no schema.
            upgraded: Any = upgrade({**document, "default": {"$schema": DRAFTS[draft]}}, None)
            read(Compiler(upgraded), upgraded["properties"]["a"])
    with pytest.raises(UnsupportedDialect):
        read(Compiler({"$schema": "http://example.com/dialect", "properties": {"a": part}}), part)


def test_a_compiler_reads_no_schema_beside_its_document_as_a_draft_it_is_not_of() -> None:
    part = {"$schema": DRAFTS[7], "prefixItems": [{"type": "integer"}]}
    for schema in (part, {"not": part}):
        with pytest.raises(Unsupported, match=r"^a draft-07 document is read through `upgrade"):
            Compiler(True).compile(schema)
    for named in (5, [], "http://example.com/dialect"):
        assert Compiler(True).compile({"$schema": named, "minimum": 1}).is_valid(1)


def test_a_compiler_reads_the_nesting_of_its_document_once(monkeypatch) -> None:
    read: list[object] = []
    nesting = schema_module._check_nesting

    def recorded(document):
        read.append(document)
        return nesting(document)

    monkeypatch.setattr(schema_module, "_check_nesting", recorded)
    part = {"type": "integer"}
    compiler = Compiler({"properties": {"a": part}, "$defs": {"i": part}})
    for _ in range(2):
        for reader in READERS.values():
            reader(compiler, part)
        assert read == [compiler.root]
        compiler = compiler.replace(by_clauses=False, by_predicate=False)


def test_a_supplied_document_is_read_as_it_stands_and_held_to_the_same_depth() -> None:
    """Draft 2020-12's is copied only where an older schema is inside, which one walk tells."""
    uri = "http://example.com/s"
    for document in ({"x-a": {"items": TEXT}}, {"$schema": DRAFTS[None], "items": TEXT}):
        assert Compiler({"$ref": uri}, documents={uri: document}).at("/$ref") is document
    deep: dict[str, Any] = {}
    for _ in range(MAX_NESTING):
        deep = {"items": deep}
    for named in ({}, {"$schema": DRAFTS[None]}, {"$schema": DRAFTS[7]}):
        documents = {uri: {**named, "items": deep}}
        assert compile_schema({"type": "string"}, documents=documents).is_valid("a")
        with pytest.raises(Unsupported, match="nests past"):
            compile_schema({"$ref": uri}, documents=documents)


#: A schema no draft before 2020-12 writes as one of 2020-12: rewritten twice, it holds nothing.
ARRAY: dict[str, Any] = {"items": [{"type": "integer"}]}


@pytest.mark.parametrize("draft", [2019, 7, 6, 4])
@pytest.mark.parametrize(
    ("held", "pointer"),
    [
        ({"properties": {"a": ARRAY}}, "properties/a"),
        ({"properties": {"properties": ARRAY}}, "properties/properties"),
        ({"definitions": {"a": {"$defs": {"b": ARRAY}}}}, "definitions/a/$defs/b"),
        ({"allOf": [ARRAY]}, "allOf/0"),
        ({"anyOf": [{"not": ARRAY}]}, "anyOf/0/not"),
        ({"items": [ARRAY], "additionalItems": ARRAY}, "items/0"),
        ({"items": [ARRAY], "additionalItems": ARRAY}, "additionalItems"),
        ({"items": ARRAY}, "items"),
        ({"dependentSchemas": {"a": ARRAY}}, "dependentSchemas/a"),
        ({"prefixItems": [ARRAY]}, "prefixItems/0"),
        ({"x-a": ARRAY}, "x-a"),
        ({"x-a": {"properties": {"a": ARRAY}}}, "x-a/properties/a"),
    ],
)
def test_a_schema_a_pointer_names_is_rewritten_once(draft, held, pointer) -> None:
    """Below a keyword that holds one, a keyword left out or a value no keyword reads."""
    for step in ("", "/items/0"):
        reference = {"$ref": f"#/definitions/h/{pointer}{step}"}
        schema = {
            "$schema": DRAFTS[draft],
            "definitions": {"h": held},
            "additionalProperties": reference,
        }
        package = jsonschema.validators.validator_for(schema)(schema)
        for value in ([1], ["a"], [], 1, "a"):
            asked = {"k": value}
            assert compile_schema(schema).is_valid(asked) == package.is_valid(asked), (step, value)


def test_a_schema_no_keyword_reads_is_one_object_at_its_place() -> None:
    """Every reference to it finds the one schema, and a failure in it is located there."""
    schema = {
        "$schema": DRAFTS[7],
        "$id": "http://example.com/r",
        "x-a": {"items": [{"type": "integer"}, {"$ref": "#/x-a"}]},
        "properties": {
            "a": {"$ref": "#/x-a"},
            "b": {"$ref": "http://example.com/r#/x-a"},
            "c": {"$ref": "#/x-a/items/0"},
        },
    }
    compiler = Compiler(upgrade(schema, 7))
    admits = compiler.compile(compiler.root)
    assert compiler.at("/properties/a/$ref") is compiler.at("/properties/b/$ref")
    assert admits.is_valid({"a": [1, [2, [3]]]})
    for value in ({"a": ["s"]}, {"b": ["s"]}, {"c": "s"}):
        with pytest.raises(ValidationError) as raised:
            admits.validate(value)
        located = [compiler.located(failure, value) for failure in raised.value.errors]
        assert {one["absoluteKeywordLocation"] for one in located} == {
            "http://example.com/r#/x-a/prefixItems/0/type"
        }
    # One found after another failure was located is placed too.
    beside = {
        "x-b": {"items": [{"type": "integer"}]},
        "patternProperties": {"d": {"$ref": "#/x-b"}},
    }
    compiler = Compiler(upgrade({**schema, **beside}, 7))
    for name, place in (("a", "x-a"), ("d", "x-b")):
        failure = {"code": "type_error", "path": (name, 0)}
        assert compiler.located(failure, {name: ["s"]})["absoluteKeywordLocation"] == (
            f"http://example.com/r#/{place}/prefixItems/0/type"
        )
    # The document given is as it was.
    assert schema["x-a"] == {"items": [{"type": "integer"}, {"$ref": "#/x-a"}]}
    # An `$id` in a value names no resource, so a failure there is located in the one around it.
    value = {"$id": "http://example.com/q", "type": "string"}
    named = {"a": {"$ref": "#/x-a"}}
    compiler = Compiler(upgrade({**schema, "x-a": value, "properties": named}, 7))
    failure = {"code": "string_type", "path": ("a",)}
    assert compiler.located(failure, {"a": 1})["absoluteKeywordLocation"] == (
        "http://example.com/r#/x-a/type"
    )


def test_a_pointer_into_an_items_array_no_schema_writes_names_nothing() -> None:
    schema = {"$schema": DRAFTS[2019], "x-a": {"prefixItems": [TEXT]}}
    with pytest.raises(Unsupported, match="names nothing in the document"):
        compile_schema({**schema, "allOf": [{"$ref": "#/x-a/items/0"}]})


#: A name in a schema of an older draft that the draft does not read: below a keyword it does not
#: define, or written by one.
UNNAMED: list[tuple[int, dict[str, Any], str]] = [
    (6, {"if": {"$id": "http://example.com/n"}}, "http://example.com/n"),
    (7, {"contentSchema": {"$id": "http://example.com/n"}}, "http://example.com/n"),
    (7, {"unevaluatedItems": {"$schema": DRAFTS[None], "$anchor": "n"}}, "#n"),
    (2019, {"prefixItems": [{"$anchor": "n"}]}, "#n"),
    (7, {"allOf": [{"$anchor": "n"}]}, "#n"),
    (2019, {"allOf": [{"$dynamicAnchor": "n"}]}, "#n"),
]


@pytest.mark.parametrize("outer", [None, 2019])
@pytest.mark.parametrize(("draft", "held", "name"), UNNAMED)
def test_a_name_the_draft_around_it_does_not_read_names_nothing(outer, draft, held, name) -> None:
    """A subschema is known by a keyword that takes one (draft 2020-12, section 9.4.2)."""
    schema = {
        "$schema": DRAFTS[outer],
        "$defs": {"h": {"$schema": DRAFTS[draft], **held}},
        "allOf": [{"$ref": name}],
    }
    with pytest.raises(Unsupported, match=re.escape(f"$ref {name!r} names")):
        compile_schema(schema)
    with pytest.raises(Unresolvable):
        jsonschema.validators.validator_for(schema)(schema).is_valid(1)


@pytest.mark.parametrize("draft", DRAFTS)
def test_each_schema_object_is_written_once(monkeypatch, draft) -> None:
    """In any order of its keywords: one written twice doubles the work at each level of a nest."""
    read: list[object] = []
    written = schema_module._upgrade

    def recorded(schema, *given, **named):
        read.append(schema)
        return written(schema, *given, **named)

    monkeypatch.setattr(schema_module, "_upgrade", recorded)
    maps = ("$defs", "definitions", "dependencies", "dependentSchemas", "properties")
    ones = ("additionalItems", "contains", "contentSchema", "if", "not", "unevaluatedItems")
    for beside in ({}, {"$ref": "#"}):
        held: dict[str, Any] = {"allOf": [{"title": "allOf"}], "items": {"title": "items"}}
        if draft is not None:
            held["items"] = [held["items"]]
        else:
            held["items"]["$schema"] = DRAFTS[7]
        held |= {name: {"title": name} for name in ones}
        held |= {name: {"a": {"title": name}} for name in maps}
        for names in (list(held), list(reversed(held))):
            schema = {"$schema": DRAFTS[draft], **beside, **{name: held[name] for name in names}}
            read.clear()
            upgrade(schema, draft)
            titles = [one.get("title", "") for one in read if isinstance(one, dict)]
            assert sorted(titles) == sorted(["", *held])


def test_a_current_document_naming_no_older_draft_is_upgraded_to_itself() -> None:
    """Each part of it is the object a `Compiler` of the document knows by its place."""
    inner = {"$id": "https://example.com/inner", "$schema": DRAFTS[None], "minimum": 0}
    for schema in ({}, True, {"$defs": {"inner": inner}, "$ref": "https://example.com/inner"}):
        assert upgrade(schema, older(schema)) is schema
    mixed = {"$defs": {"inner": {**inner, "$schema": DRAFTS[4], "exclusiveMinimum": True}}}
    part: Any = upgrade(mixed, older(mixed))
    assert not Compiler(part).compile(part["$defs"]["inner"]).is_valid(0)


@pytest.mark.parametrize("draft", [7, 6, 4])
def test_a_reference_of_an_older_draft_keeps_its_definitions_alone(draft) -> None:
    """A resource in one is found by its URI, and no sibling asserts, whatever it holds."""
    integer = {"type": "integer"}
    for keyword in ("definitions", "$defs"):
        named = {"r": {"id" if draft == 4 else "$id": "http://example.com/r", **integer}}
        for sibling in ({"not": {}}, {"properties": {"a": False}}, {"items": [False]}):
            schema = {"$schema": DRAFTS[draft], "$ref": "http://example.com/r", keyword: named}
            assert compile_schema({**schema, **sibling}) == compile_schema(integer)


@pytest.mark.parametrize("draft", DRAFTS)
def test_an_upgraded_document_names_its_dialect_in_a_plain_string(draft) -> None:
    """jsonschema-rs reads a `str` and no subclass of one, and a copy of the document compiles."""
    schema = {"$schema": DRAFTS[draft], "x-a": TEXT, "allOf": [{"$ref": "#/x-a"}]}
    out: Any = upgrade(schema, draft)
    assert out["$schema"] == DRAFTS[None]
    assert type(out["$schema"]) is str
    assert _asked(copy.deepcopy(out)) == _asked(out) == READ[draft]


def test_an_object_nothing_was_dropped_from_is_a_plain_one() -> None:
    """Every lookup in a subclass costs more, so one that holds nothing beside it is a `dict`."""
    for held in (
        {"contains": {}},
        {"minContains": 2},
        {"$ref": "#", "title": "a"},
        {"$ref": "#", "definitions": {}},
    ):
        out = upgrade({"$schema": DRAFTS[7], "not": held}, 7)
        assert isinstance(out, dict)
        assert type(out) is type(out["not"]) is dict


def test_a_pointer_into_an_items_array_is_read_in_the_upgraded_document_written_out() -> None:
    """JSON holds no place beside an object, and an array of schemas is one keyword renamed."""
    held = {"items": [{}, TEXT], "if": TEXT}
    schema = {"$schema": DRAFTS[6], "definitions": {"h": held}}
    pointed = {**schema, "allOf": [{"$ref": "#/definitions/h/items/1"}]}
    assert _asked(json.loads(json.dumps(upgrade(pointed, 6)))) == READ[6]
    lost = {**schema, "allOf": [{"$ref": "#/definitions/h/if"}]}
    assert _asked(lost) == READ[6]
    with pytest.raises(Unsupported, match="names nothing in the document"):
        compile_schema(json.loads(json.dumps(upgrade(lost, 6))))


def test_a_pointer_names_its_place_in_the_copy_a_count_reads() -> None:
    """A count inside a recursion compiles its schema again, from a copy of the document."""
    counted = {"anyOf": [{"$ref": "#/$defs/tree"}, {"$ref": "#/$defs/six/if"}]}
    tree = {"type": "object", "properties": {"k": {"contains": counted, "minContains": 2}}}
    named = {"type": "integer"}
    six = {"$schema": DRAFTS[6], "if": named}
    admits = compile_schema({"$ref": "#/$defs/tree", "$defs": {"tree": tree, "six": six}})
    # The set is the one of the document compiled, whatever becomes of the document since.
    named["type"] = "string"
    assert admits.is_valid({"k": [{}, 1, "a"]})
    assert admits.is_valid({"k": [{"k": [2, {}]}, {}]})
    assert not admits.is_valid({"k": [{}, "a"]})
    assert not admits.is_valid({"k": [{"k": ["a", {}]}, 1]})


@pytest.mark.parametrize("draft", [7, 6, 4])
def test_a_content_schema_holds_no_schema_before_draft_2019_09(draft) -> None:
    """The keyword is draft 2019-09's, so what it holds in an older document is a value."""
    identifier = NAMED_BY[draft]
    claims = {identifier: "http://example.com/a", "type": "string"}
    schema = {
        "$schema": DRAFTS[draft],
        "contentSchema": {**claims, "x-a": 1, "exclusiveMinimum": 5, "dependencies": 5},
        "definitions": {"d": {**claims, "type": "integer"}},
        "allOf": [{"$ref": "http://example.com/a"}],
    }
    package = jsonschema.validators.validator_for(schema)(schema)
    admits = compile_schema(schema)
    assert [admits.is_valid(v) for v in (1, "a")] == [package.is_valid(v) for v in (1, "a")]
    assert admits.is_valid(1)
    assert ignored_keywords(schema) == []
    # A pointer still reaches the value, as it does one under any keyword a draft does not know.
    pointed = {**schema, "allOf": [{"$ref": "#/contentSchema"}], "contentSchema": {"type": "null"}}
    assert compile_schema(pointed) == compile_schema({"type": "null"})


#: A keyword holding what no schema of the draft may, and why it is refused.
MALFORMED: list[tuple[int, dict[str, Any], str]] = [
    (4, {"exclusiveMinimum": 5}, "keyword 'exclusiveMinimum' holds 5, as no draft-04 schema may"),
    (4, {"maximum": 1, "exclusiveMaximum": "a"}, "'exclusiveMaximum' holds 'a', as no draft-04"),
    (7, {"dependencies": 5}, "keyword 'dependencies' holds 5, as no schema may"),
    (2019, {"$recursiveRef": "a"}, "keyword '$recursiveRef' holds 'a', not '#'"),
]


@pytest.mark.parametrize(("draft", "held", "why"), MALFORMED)
@pytest.mark.parametrize("outer", DRAFTS)
def test_a_malformed_keyword_is_refused_where_it_is_read(outer, draft, held, why) -> None:
    """Every draft asks a schema to be valid against its meta-schema (section 8.1.1)."""
    inner = {"$schema": DRAFTS[draft], "properties": {"a": held}, "definitions": {"s": TEXT}}
    schema = {"$schema": DRAFTS[outer], "definitions": {"d": inner}}
    assert compile_schema(schema) == compile_schema(True)
    # A sound part of the schema holding it is read in its own draft all the same.
    sound = {**schema, "allOf": [{"$ref": "#/definitions/d/definitions/s"}]}
    assert _asked(sound) == READ[draft]
    with pytest.raises(Unsupported, match=re.escape(why)):
        compile_schema({**schema, "allOf": [{"$ref": "#/definitions/d"}]})


@pytest.mark.parametrize("outer", DRAFTS)
def test_a_recursive_anchor_off_a_root_is_refused_where_a_reference_may_read_it(outer) -> None:
    """A `$recursiveRef` reads the scope where the root of its own resource sets the anchor."""
    anchored = {"$recursiveAnchor": True, "type": ["array", "integer"]}
    tree = {"type": "array", "items": {"anyOf": [anchored, {"$recursiveRef": "#"}]}}
    inner = {"$schema": DRAFTS[2019], "$id": "http://example.com/r", **tree}
    held = "$defs" if outer in (None, 2019) else "definitions"
    schema = {"$schema": DRAFTS[outer], held: {"r": inner}, "allOf": [{"$ref": f"#/{held}/r"}]}
    admits = compile_schema(schema)
    package = jsonschema.validators.validator_for(schema)(schema)
    for value, holds in (([1, [2, ["a"]]], True), ([["a"]], True), (["a"], False), (1, False)):
        assert admits.is_valid(value) == package.is_valid(value) == holds, value
    # With one on the root too, the two texts of draft 2019-09 part.
    schema[held] = {"r": {**inner, "$recursiveAnchor": True}}
    with pytest.raises(Unsupported, match="'\\$recursiveAnchor' on a schema object that starts no"):
        compile_schema(schema)


@pytest.mark.parametrize("outer", [2019, 7, 6, 4])
def test_draft_2020_12_inside_an_older_document_drops_what_it_does_not_define(outer) -> None:
    """A draft 2020-12 document's author meant a keyword refused there, and no other draft's did."""
    undefined = {"$recursiveRef": "#", "$recursiveAnchor": "a", "additionalItems": TEXT}
    unread = {"$schema": "http://example.com/dialect", "$id": "http://example.com/u", **TEXT}
    held = {"$schema": DRAFTS[None], **TEXT, **undefined, "$defs": {"u": unread}}
    held["allOf"] = [{"$ref": "http://example.com/u"}]
    schema = {"$schema": DRAFTS[outer], "definitions": {"d": held}}
    schema["allOf"] = [{"$ref": "#/definitions/d"}]
    assert _asked(schema) == READ[None]
    if outer != 4:
        assert _package(schema) == READ[None]
    # A pointer names the place, as it does below any keyword dropped.
    schema["allOf"] = [{"$ref": "#/definitions/d/additionalItems"}]
    assert _asked(schema) == READ[None]
    places = [(keyword, f"/definitions/d/{keyword}") for keyword in undefined]
    assert ignored_keywords(schema) == places


def test_a_recursion_keyword_nothing_reads_refuses_no_document() -> None:
    schema = {"$schema": DRAFTS[2019], "type": "integer"}
    for held in ({"$recursiveAnchor": True}, {"$recursiveRef": "a"}):
        assert compile_schema({**schema, "contentSchema": held}) == compile_schema(schema)
        assert compile_schema({**schema, "$defs": {"a": held}}) == compile_schema(schema)
    # In draft 2020-12 neither is a keyword of any vocabulary, and a schema with one is refused.
    for held in ({"$recursiveAnchor": True}, {"$recursiveRef": "#"}):
        keyword = next(iter(held))
        with pytest.raises(Unsupported, match=re.escape(f"keyword {keyword!r} is not supported")):
            compile_schema(held)


@pytest.mark.parametrize("draft", [4, 6, 7, 2019, None])
def test_a_document_is_rewritten_from_the_draft_it_declares(draft: int | None) -> None:
    # A draft before 2019-09 drops what stands beside a `$ref`, and 2020-12 has no `items` array.
    held: dict[str, Any] = {
        "definitions": {"d": {"type": "array"}},
        "allOf": [{"$ref": "#/definitions/d", "maxItems": 1}],
        ("prefixItems" if draft is None else "items"): [{"type": "string"}],
    }
    schema = {"$schema": DRAFTS[draft], **held}
    read = upgrade(schema)
    assert read == upgrade(schema, draft)
    assert (read is schema) == (draft is None)
    s = Compiler(read).compile(read)
    assert s == compile_schema(schema)
    assert s.is_valid(["a", "b"]) == (draft in {4, 6, 7})
    assert not s.is_valid([1])
    # One declaring none is read as draft-07 is, and a boolean is itself.
    older = {**held, "items": [{"type": "string"}]}
    assert upgrade(older) == upgrade(older, 7)
    assert upgrade(True) is True


def test_a_document_in_a_dialect_not_read_is_refused_by_its_name_once_rewritten() -> None:
    schema = {"$schema": "https://example.com/dialect", "type": "string"}
    read = upgrade(schema)
    assert read == schema
    with pytest.raises(UnsupportedDialect, match=r"https://example\.com/dialect"):
        Compiler(read).compile(read)


@pytest.mark.parametrize(
    ("schema", "value"),
    [
        ({"additionalProperties": {"type": "integer"}, "unevaluatedProperties": False}, {"b": 1}),
        (
            {
                "$id": "https://example.com/root",
                "properties": {
                    "k": {
                        "not": {
                            "$id": "inside",
                            "required": ["a"],
                            "properties": {
                                "a": {"anyOf": [{"type": "integer"}, {"$recursiveRef": "#"}]}
                            },
                        }
                    }
                },
            },
            {"k": {"a": {}}},
        ),
    ],
)
def test_a_shape_of_draft_2019_09_python_jsonschema_misreads(schema, value) -> None:
    """The conformance ledger names both; a release that repairs one takes its row out."""
    schema = {"$schema": DRAFTS[2019], **schema}
    assert compile_schema(schema).is_valid(value)
    assert not jsonschema.Draft201909Validator(schema).is_valid(value)
