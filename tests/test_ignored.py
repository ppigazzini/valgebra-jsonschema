"""The keywords a document's draft ignores, each with its location in the text."""

import copy
import random
from typing import Any

import jsonschema
import pytest
from jsonschema_specifications import REGISTRY
from valgebra import nothing

from valgebra_jsonschema import (
    ANNOTATIONS,
    REFUSED,
    SUPPORTED,
    Keyword,
    Unsupported,
    compile_schema,
    dialect,
    ignored_keywords,
    older,
)
from valgebra_jsonschema.schema import MAX_NESTING

DRAFTS: dict[int | None, str] = {
    None: "https://json-schema.org/draft/2020-12/schema",
    2019: "https://json-schema.org/draft/2019-09/schema",
    7: "http://json-schema.org/draft-07/schema",
    6: "http://json-schema.org/draft-06/schema",
    4: "http://json-schema.org/draft-04/schema",
}
#: The drafts whose `$ref` overrides its siblings.
ALONE = [7, 6, 4]
#: The keyword each keyword of a draft has no effect without, `additionalItems` left out.
IF = {"then": "if", "else": "if"}
COUNTED = {"minContains": "contains", "maxContains": "contains"}
BESIDE: dict[int | None, dict[str, str]] = {
    None: IF | COUNTED,
    2019: IF | COUNTED,
    7: IF,
    6: {},
    4: {"exclusiveMinimum": "minimum", "exclusiveMaximum": "maximum"},
}


def _defined(draft: int | None) -> set[str]:
    """Return the keywords the draft's meta-schema defines, its vocabularies' among them."""
    uri = DRAFTS[draft]
    read: Any = REGISTRY.contents(uri)
    defined = set(read["properties"])
    for vocabulary in read.get("allOf", []):
        held: Any = REGISTRY.contents(f"{uri.rpartition('/')[0]}/{vocabulary['$ref']}")
        defined |= set(held["properties"])
    return defined


@pytest.mark.parametrize("draft", DRAFTS)
def test_a_keyword_is_ignored_where_the_drafts_meta_schema_does_not_define_it(draft) -> None:
    defined = _defined(draft) | {"$ref"}
    names = SUPPORTED | REFUSED | {"id", "additionalItems", "x-vendor", "maxLenght"}
    beside = {name: needed for name, needed in BESIDE[draft].items() if name in defined}
    for name in sorted(names):
        schema = {"$schema": DRAFTS[draft], name: {}}
        listed = [] if name in defined - {"additionalItems", *beside} else [(name, f"/{name}")]
        assert ignored_keywords(schema) == listed, name
        if name in beside:
            assert ignored_keywords({**schema, beside[name]: {}}) == [], name


#: One value of each keyword of `BESIDE` that asserts something where it has an effect.
ASSERTING = {
    "then": False,
    "else": False,
    "minContains": 2,
    "maxContains": 1,
    "exclusiveMinimum": True,
    "exclusiveMaximum": True,
}
#: What the keyword each stands beside may hold.
SIBLING = {"if": {"type": "integer"}, "contains": {}, "minimum": 1, "maximum": 1}


@pytest.mark.parametrize("draft", DRAFTS)
def test_a_keyword_listed_for_want_of_another_has_no_effect_there(draft) -> None:
    """Both packages and the set say so: the schema without it is the same one."""
    values = [None, 1, 2, "a", [], [1], [1, 2], {}]
    for name, needed in BESIDE[draft].items():
        alone = {"$schema": DRAFTS[draft], name: ASSERTING[name]}
        assert ignored_keywords({"not": {**alone}, **alone}) == [
            (name, f"/{name}"),
            (name, f"/not/{name}"),
        ]
        assert compile_schema(alone).is_equivalent(compile_schema({}))
        package = jsonschema.validators.validator_for(alone)
        assert all(package(alone).is_valid(value) for value in values)
        both = {**alone, needed: SIBLING[needed]}
        assert ignored_keywords(both) == []
        without = {key: value for key, value in both.items() if key != name}
        if draft in ALONE:
            beside = {**both, "$ref": "#/definitions/a", "definitions": {"a": {}}}
            assert ignored_keywords(beside) == [(key, f"/{key}") for key in (name, needed)]
        assert not compile_schema(both).is_equivalent(compile_schema(without))
        assert any(package(both).is_valid(v) != package(without).is_valid(v) for v in values)


@pytest.mark.parametrize("draft", DRAFTS)
def test_an_annotation_is_not_listed_in_any_draft(draft) -> None:
    assert ignored_keywords({**{key: {} for key in ANNOTATIONS}, "$schema": DRAFTS[draft]}) == []


def test_a_misspelled_keyword_is_listed_at_its_place_in_the_document() -> None:
    schema = {
        "properties": {"name": {"type": "string", "maxLenght": 20}, "maxLenght": {}},
        "x-vendor": 1,
        "anyOf": [{}, {"minimun": 0}],
        "not": {"requird": ["a"]},
        "$defs": {"unread": {"nullable": True}},
    }
    # An object's own keywords come first, then its subschemas' in the order written.
    assert ignored_keywords(schema) == [
        ("x-vendor", "/x-vendor"),
        ("maxLenght", "/properties/name/maxLenght"),
        ("minimun", "/anyOf/1/minimun"),
        ("requird", "/not/requird"),
        ("nullable", "/$defs/unread/nullable"),
    ]
    # It bounds nothing where it stands, so `not` over it alone refuses every value.
    assert compile_schema(schema) == nothing
    del schema["not"]
    assert compile_schema(schema).is_valid({"name": "a" * 50})


def test_a_place_is_the_authors_and_not_the_one_upgrade_writes() -> None:
    schema = {
        "$schema": DRAFTS[7],
        "items": [{}, {"nullable": True}],
        "additionalItems": {"nullable": True},
        "dependencies": {"a": ["b"], "c": {"nullable": True}},
        "definitions": {"d": {"nullable": True}},
    }
    assert ignored_keywords(schema) == [
        ("nullable", "/items/1/nullable"),
        ("nullable", "/additionalItems/nullable"),
        ("nullable", "/dependencies/c/nullable"),
        ("nullable", "/definitions/d/nullable"),
    ]


def test_a_location_is_a_json_pointer() -> None:
    # RFC 6901, section 3: `~` is written `~0` and `/` is `~1`; the empty key is one.
    schema = {"properties": {"a/b": {"x~/y": 1}, "": {"~1": 1}}, "": 0}
    assert ignored_keywords(schema) == [
        ("", "/"),
        ("x~/y", "/properties/a~1b/x~0~1y"),
        ("~1", "/properties//~01"),
    ]


@pytest.mark.parametrize(
    "holding",
    [
        *("additionalProperties", "propertyNames", "contains", "items", "not", "if", "then"),
        *("else", "unevaluatedProperties", "unevaluatedItems", "contentSchema"),
    ],
)
def test_a_keyword_holding_one_schema_is_read_into(holding) -> None:
    schema = {"if": {}, holding: {"x-a": 1}}
    assert ignored_keywords(schema) == [("x-a", f"/{holding}/x-a")]


@pytest.mark.parametrize("holding", ["allOf", "anyOf", "oneOf", "prefixItems"])
def test_a_keyword_holding_a_list_of_schemas_is_read_into(holding) -> None:
    assert ignored_keywords({holding: [True, {"x-a": 1}]}) == [("x-a", f"/{holding}/1/x-a")]


@pytest.mark.parametrize(
    "holding",
    [
        *("properties", "patternProperties", "dependentSchemas", "dependencies", "$defs"),
        "definitions",
    ],
)
def test_a_keyword_holding_a_map_of_schemas_is_read_into(holding) -> None:
    assert ignored_keywords({holding: {"k": {"x-a": 1}}}) == [("x-a", f"/{holding}/k/x-a")]


@pytest.mark.parametrize(
    "schema",
    [
        *(True, False, {}, "text", None),
        {"const": {"x-a": 1}},
        {"enum": [{"x-a": 1}]},
        {"default": {"x-a": 1}, "examples": [{"x-a": 1}]},
        {"required": ["x-a"], "dependencies": {"a": ["x-a"]}},
        {"properties": {"x-a": True}},
    ],
)
def test_a_value_and_a_name_are_no_keywords(schema) -> None:
    assert ignored_keywords(schema) == []


def test_a_keyword_below_one_ignored_is_not_read() -> None:
    # A reference may name `Pet`; the keyword that holds it, defined by no draft, is listed.
    schema = {
        "$ref": "#/components/schemas/Pet",
        "components": {"schemas": {"Pet": {"nullable": True}}},
    }
    assert ignored_keywords(schema) == [("components", "/components")]
    assert compile_schema(schema).is_valid(1)


@pytest.mark.parametrize("draft", ALONE)
def test_a_sibling_of_a_reference_is_ignored_and_its_definitions_are_read(draft) -> None:
    speed = {"$ref": "#/definitions/speed", "maximum": 0.5, "description": "m/s"}
    schema = {
        "$schema": DRAFTS[draft],
        "definitions": {"speed": {"type": "number"}},
        "properties": {
            "speed": speed,
            "path": {"$ref": "#", "properties": {"a": speed}, "$defs": {"b": speed}},
        },
    }
    assert ignored_keywords(schema) == [
        ("maximum", "/properties/speed/maximum"),
        ("properties", "/properties/path/properties"),
        ("maximum", "/properties/path/$defs/b/maximum"),
    ]
    assert compile_schema(schema).is_valid({"speed": 9})


@pytest.mark.parametrize("draft", [None, 2019])
def test_a_sibling_of_a_reference_asserts_from_draft_2019_09_on(draft) -> None:
    schema = {"$schema": DRAFTS[draft], "$defs": {"a": {}}, "$ref": "#/$defs/a", "maximum": 3}
    assert ignored_keywords(schema) == []
    assert not compile_schema(schema).is_valid(4)


@pytest.mark.parametrize("draft", [2019, 7, 6, 4])
@pytest.mark.parametrize("items", [{}, {"items": {}}])
def test_additional_items_is_ignored_but_beside_an_array_of_items(draft, items) -> None:
    ignored = [("additionalItems", "/additionalItems")]
    schema = {"$schema": DRAFTS[draft], "additionalItems": False, **items}
    assert ignored_keywords(schema) == ignored
    assert compile_schema(schema).is_valid([1])
    tail = {**schema, "items": [True]} if draft in (2019, 7, 6) else {**schema, "items": [{}]}
    assert ignored_keywords(tail) == []
    assert not compile_schema(tail).is_valid([1, 2])
    beside = {**tail, "$ref": "#"}
    assert (ignored_keywords(beside) == []) is (draft == 2019)


def test_additional_items_is_no_keyword_of_draft_2020_12() -> None:
    schema = {"items": [{}], "additionalItems": {"x-a": 1}}
    assert ignored_keywords(schema) == [("additionalItems", "/additionalItems")]


def test_a_registered_keyword_is_listed_only_where_a_reference_overrides_it() -> None:
    registered = {"x-even": Keyword("number", lambda value, _: value % 2 == 0)}
    schema = {
        "$schema": DRAFTS[7],
        "properties": {"a": {"x-even": True}, "b": {"$ref": "#", "x-even": True}},
    }
    assert ignored_keywords(schema, registered) == [("x-even", "/properties/b/x-even")]
    admits = compile_schema(schema, keywords=registered)
    assert not admits.is_valid({"a": 1})
    assert admits.is_valid({"b": 1})
    assert [at for _, at in ignored_keywords(schema)] == [
        "/properties/a/x-even",
        "/properties/b/x-even",
    ]


@pytest.mark.parametrize("draft", [4, 6, 7])
def test_an_annotation_the_caller_asserts_is_listed_beside_a_reference(draft: int) -> None:
    """A caller asserting `format` names it: beside a ``$ref`` a draft 7 schema asserts none."""
    address = {"$ref": "#/definitions/to", "format": "email", "title": "To"}
    schema = {
        "$schema": DRAFTS[draft],
        "properties": {"to": address, "cc": {"type": "string", "format": "email"}},
        "definitions": {"to": {"type": "string"}},
    }
    admits = compile_schema(schema, assert_format=True)
    assert admits.is_valid({"to": "nobody"})
    assert not admits.is_valid({"cc": "nobody"})
    assert ignored_keywords(schema) == []
    assert ignored_keywords(schema, ("format",)) == [("format", "/properties/to/format")]
    # The reference is read where it stands, whatever the caller names.
    assert ignored_keywords(schema, ("$ref",)) == []
    del schema["$schema"]
    assert ignored_keywords(schema, ("format",)) == []


def test_the_keywords_of_a_dialect_are_the_registered_ones() -> None:
    asserting = ("core", "applicator", "unevaluated", "validation")
    vocabularies = [f"https://json-schema.org/draft/2020-12/vocab/{name}" for name in asserting]
    meta = {"$vocabulary": {**dict.fromkeys(vocabularies, True), "urn:even": True}}
    schema = {"$schema": "urn:meta", "x-even": True, "x-odd": True}
    read = {"urn:even": {"x-even": Keyword("number", lambda value, _: value % 2 == 0)}}
    registered = dialect(schema, {"urn:meta": meta}, read)
    assert registered is not None
    assert ignored_keywords(schema, registered) == [("x-odd", "/x-odd")]


def test_an_object_held_at_two_places_is_listed_at_each() -> None:
    held = {"maxLenght": 1}
    assert [at for _, at in ignored_keywords({"properties": {"a": held, "b": held}})] == [
        "/properties/a/maxLenght",
        "/properties/b/maxLenght",
    ]


def test_a_document_nesting_past_the_bound_is_refused() -> None:
    # One holding itself, as a document built in Python may, nests past any bound.
    schema: dict[str, Any] = {"x-a": 1}
    for _ in range(MAX_NESTING - 1):
        schema = {"not": schema}
    assert ignored_keywords(schema) == [("x-a", "/not" * (MAX_NESTING - 1) + "/x-a")]
    with pytest.raises(Unsupported, match="nests past"):
        ignored_keywords({"not": schema})


#: A value each keyword of the drawn schemas may hold, `sub` a schema drawn below it.
_WORDS = {
    "minimum": lambda _: 1,
    "maxLength": lambda _: 1,
    "const": lambda _: "a",
    "maxLenght": lambda _: 0,
    "minContains": lambda _: 2,
    "required": lambda _: ["a"],
    "dependentRequired": lambda _: {"a": ["b"]},
    "$ref": lambda _: "#/definitions/r",
    "not": lambda sub: sub(),
    "if": lambda sub: sub(),
    "then": lambda sub: sub(),
    "contains": lambda sub: sub(),
    "additionalItems": lambda sub: sub(),
    "propertyNames": lambda sub: sub(),
    "allOf": lambda sub: [sub()],
    "prefixItems": lambda sub: [sub(), sub()],
    "properties": lambda sub: {"a": sub()},
    "definitions": lambda sub: {"q": sub()},
}
_VALUES = [0, 1, "a", "ab", [], [0], ["ab", 0], [1, 1, "a"], {}, {"a": 0}, {"a": "ab", "b": 1}]


def _drawn(rng: random.Random, *, arrays: bool, depth: int = 3) -> dict[str, Any]:
    """Return a schema of keywords of any draft; ``arrays`` lets ``items`` hold an array."""
    words = rng.sample(sorted(_WORDS), rng.randint(0, 4)) if depth else []

    def below() -> dict[str, Any]:
        return _drawn(rng, arrays=arrays, depth=depth - 1)

    schema = {word: _WORDS[word](below) for word in words}
    if depth and rng.random() < 0.3:
        schema["items"] = [below()] if arrays and rng.random() < 0.6 else below()
    return schema


@pytest.mark.parametrize(
    ("draft", "reference"),
    [
        (None, jsonschema.Draft202012Validator),
        (2019, jsonschema.Draft201909Validator),
        (7, jsonschema.Draft7Validator),
        (6, jsonschema.Draft6Validator),
        (4, jsonschema.Draft4Validator),
    ],
)
def test_a_document_without_its_ignored_keywords_admits_the_same_values(draft, reference) -> None:
    rng = random.Random(f"ignored:{draft}")
    listed = 0
    for _ in range(400):
        schema = {
            **_drawn(rng, arrays=draft is not None),
            "$schema": DRAFTS[draft],
            "definitions": {"r": {"type": ["integer", "array", "object"]}},
        }
        ignored = ignored_keywords(schema)
        without: Any = copy.deepcopy(schema)
        for keyword, at in ignored:
            held = without
            for step in at.split("/")[1:-1]:
                held = held[int(step)] if isinstance(held, list) else held[step]
            del held[keyword]
        assert ignored_keywords(without) == []
        assert older(without) == draft
        listed += len(ignored)
        with_them, bare = reference(schema), reference(without)
        for value in _VALUES:
            assert with_them.is_valid(value) == bare.is_valid(value), (schema, value)
    assert listed > 200
