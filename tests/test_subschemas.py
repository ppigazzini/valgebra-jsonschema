"""Each keyword a draft's meta-schema gives a subschema is walked wherever a document is."""

import random
from collections.abc import Iterator
from typing import Any

import jsonschema
import pytest
from jsonschema_specifications import REGISTRY

from valgebra_jsonschema import (
    Compiler,
    Unsupported,
    compile_schema,
    ignored_keywords,
    older,
    upgrade,
)

DRAFTS: dict[int | None, str] = {
    None: "https://json-schema.org/draft/2020-12/schema",
    2019: "https://json-schema.org/draft/2019-09/schema",
    7: "http://json-schema.org/draft-07/schema",
    6: "http://json-schema.org/draft-06/schema",
    4: "http://json-schema.org/draft-04/schema",
}
#: How a meta-schema refers to itself, so to a schema.
_SCHEMA = ({"$ref": "#"}, {"$recursiveRef": "#"}, {"$dynamicRef": "#meta"})


def _held(value: Any) -> Iterator[str]:
    """Yield how a keyword a meta-schema gives the schema ``value`` holds subschemas."""
    for one in value.get("anyOf", [value]) if isinstance(value, dict) else ():
        many = one.get("additionalProperties", {})
        if one in _SCHEMA:
            yield "one"
        elif str(one.get("$ref")).endswith("/schemaArray"):
            yield "list"
        elif many in _SCHEMA or any(way in _SCHEMA for way in many.get("anyOf", ())):
            yield "map"


def _holding(draft: int | None) -> list[tuple[str, str]]:
    """Return each keyword the draft's meta-schema gives a subschema, and how it holds it."""
    uri = DRAFTS[draft]
    read: Any = REGISTRY.contents(uri)
    keywords = dict(read["properties"])
    for vocabulary in read.get("allOf", []):
        held: Any = REGISTRY.contents(f"{uri.rpartition('/')[0]}/{vocabulary['$ref']}")
        keywords |= held["properties"]
    return sorted((k, how) for k, v in keywords.items() for how in _held(v))


HOLDING = [(draft, *held) for draft in DRAFTS for held in _holding(draft)]


def _document(draft: int | None, keyword: str, how: str, sub: Any) -> dict[str, Any]:
    """Return a document of the draft whose ``keyword`` holds ``sub``."""
    holds = {"one": sub, "list": [sub], "map": {"k": sub}}[how]
    # `additionalItems` is read beside the array of `items` it follows alone, and `then` and `else`
    # beside an `if`.
    needed: dict[str, Any] = {"additionalItems": {"items": [{}]}, "then": {"if": {}}}
    beside = (needed | {"else": needed["then"]}).get(keyword, {})
    return {"$schema": DRAFTS[draft], **beside, keyword: holds}


def _objects(document: Any) -> Iterator[dict[str, Any]]:
    if isinstance(document, dict):
        yield document
    if isinstance(document, (dict, list)):
        for held in document.values() if isinstance(document, dict) else document:
            yield from _objects(held)


def test_the_meta_schemas_name_the_keywords_holding_a_subschema() -> None:
    found = {draft: {k for d, k, _ in HOLDING if d == draft} for draft in DRAFTS}
    assert {len(found[draft]) for draft in (4, 6, 7)} == {11, 13, 16}
    assert found[2019] - found[7] == {
        *("$defs", "contentSchema", "dependentSchemas", "unevaluatedItems"),
        "unevaluatedProperties",
    }
    assert found[2019] ^ found[None] == {"additionalItems", "prefixItems"}


@pytest.mark.parametrize(("draft", "keyword", "how"), [h for h in HOLDING if h[0] is not None])
def test_a_subschema_is_upgraded_under_every_keyword_holding_one(draft, keyword, how) -> None:
    upgraded = upgrade(_document(draft, keyword, how, {"items": [{"title": "a"}]}), draft)
    assert {"prefixItems": [{"title": "a"}]} in _objects(upgraded)
    assert not any(isinstance(o.get("items"), list) for o in _objects(upgraded))


@pytest.mark.parametrize(("draft", "keyword", "how"), [h for h in HOLDING if h[0] in (None, 2019)])
def test_an_anchor_and_an_id_are_found_under_every_keyword_holding_a_schema(
    draft, keyword, how
) -> None:
    named = {"$anchor": "n", "title": "a"}
    resource = {"$id": "http://example.com/e", "title": "e"}
    for reference, sub in (("#n", named), ("http://example.com/e", resource)):
        document = _document(draft, keyword, how, sub)
        read: Any = document if draft is None else upgrade(document, draft)
        assert Compiler(read).resolve(reference) == sub


@pytest.mark.parametrize(("draft", "keyword", "how"), HOLDING)
def test_an_ignored_keyword_is_listed_under_every_keyword_holding_a_schema(
    draft, keyword, how
) -> None:
    document = _document(draft, keyword, how, {"x-a": 1})
    step = {"one": "", "list": "/0", "map": "/k"}[how]
    assert ignored_keywords(document) == [("x-a", f"/{keyword}{step}/x-a")]


@pytest.mark.parametrize(("keyword", "how"), [h[1:] for h in HOLDING if h[0] is None])
def test_a_location_and_a_dialect_are_read_under_every_keyword_holding_a_schema(
    keyword, how
) -> None:
    sub = {"title": "a", "$schema": "http://example.com/dialect"}
    document = _document(None, keyword, how, sub)
    step = {"one": "", "list": "/0", "map": "/k"}[how]
    assert Compiler(document).at(f"/{keyword}{step}/title") is sub
    # A resource embedded in a document declares its dialect, and so does a schema inside it that
    # applies to a value, as one under `contentSchema` does not.
    embedded = {"$defs": {"e": {"$id": "http://example.com/e", **document}}}
    schema = {**embedded, "$ref": "http://example.com/e"}
    if keyword == "contentSchema":
        assert compile_schema(schema) == compile_schema(True)
        return
    with pytest.raises(Unsupported, match="declares another dialect"):
        compile_schema(schema)


@pytest.mark.parametrize("keyword", ["unevaluatedItems", "unevaluatedProperties"])
@pytest.mark.parametrize("value", [5, [], [{}], None])
def test_an_unevaluated_keyword_holding_no_schema_is_refused_by_its_name(keyword, value) -> None:
    with pytest.raises(Unsupported, match=f"keyword '{keyword}' holds"):
        compile_schema({keyword: value})


@pytest.mark.parametrize("draft", [None, 2019])
def test_a_schema_under_content_schema_asserts_nothing_and_a_reference_reads_it(draft) -> None:
    """Section 8.5 of the validation vocabulary has the value be a schema, of the string decoded.

    So it is a subschema of a known vocabulary, which core section 9.4.2 has a reference name,
    and an identifier inside it is one, as python-jsonschema and jsonschema-rs read it.
    """
    pair: Any = {"prefixItems": [{"type": "integer"}]}
    if draft is not None:
        # Draft 2019-09 does not define `prefixItems`, so it asserts nothing there.
        pair = {"items": pair["prefixItems"], "prefixItems": [{"type": "string"}]}
    content = {
        "$defs": {"pair": {"$anchor": "pair", **pair}},
        "properties": {"e": {"$id": "http://example.com/e", **pair}},
    }
    schema = {"$schema": DRAFTS[draft], "contentMediaType": "application/json"}
    assert compile_schema({**schema, "contentSchema": content}) == compile_schema(True)
    for reference in ("#pair", "http://example.com/e", "#/contentSchema/$defs/pair"):
        document = {**schema, "contentSchema": content, "allOf": [{"$ref": reference}]}
        admits = compile_schema(document)
        package = jsonschema.validators.validator_for(document)(document)
        for value in ([1], ["a"], [], "[1]"):
            assert admits.is_valid(value) == package.is_valid(value) == (value != ["a"]), reference


@pytest.mark.parametrize("draft", DRAFTS)
@pytest.mark.parametrize("value", ["text", 5, [{}], None])
def test_a_content_schema_holding_no_schema_is_read_by_nothing(draft, value) -> None:
    schema = {"$schema": DRAFTS[draft], "contentSchema": value, "type": "string"}
    assert compile_schema(schema) == compile_schema({"type": "string"})
    assert ignored_keywords(schema) == []


@pytest.mark.parametrize(("keyword", "how"), [("contentSchema", "one"), ("$defs", "map")])
def test_a_resource_is_asked_for_its_dialect_where_it_is_read(keyword, how) -> None:
    """Core section 9.3.2 lets a resource inside another declare a dialect of its own."""
    dialect = "http://example.com/dialect"
    inner = {"$id": "http://example.com/c", "$schema": dialect, "type": "object"}
    holds = {"one": inner, "map": {"k": inner}}[how]
    outer = {"$id": "http://example.com/e", "type": "string", keyword: holds}
    schema: dict[str, Any] = {"definitions": {"e": outer}, "$ref": "http://example.com/e"}
    assert compile_schema(schema) == compile_schema({"type": "string"})
    with pytest.raises(Unsupported, match="declares another dialect"):
        compile_schema({**schema, "allOf": [{"$ref": "http://example.com/c"}]})


def test_a_recursive_reference_under_an_unevaluated_keyword_names_the_root() -> None:
    tree = {
        "$schema": DRAFTS[2019],
        "type": "object",
        "properties": {"value": {"type": "integer"}},
        "unevaluatedProperties": {"$recursiveRef": "#"},
    }
    admits = compile_schema(tree)
    assert admits.is_valid({"value": 1, "left": {"value": 2, "right": {}}})
    assert not admits.is_valid({"left": {"value": "a"}})
    assert not admits.is_valid({"left": 1})


def _value(rng: random.Random, depth: int) -> Any:
    if depth == 0 or rng.random() < 0.3:
        return rng.choice([0, "a", [], {}])
    held = [_value(rng, depth - 1) for _ in range(rng.randrange(1, 3))]
    return held if rng.random() < 0.5 else dict(zip(rng.sample("ab", 2), held, strict=False))


def _below(rng: random.Random, depth: int, *, applied: bool = False) -> Any:
    """Return a schema of the keywords draft 2019-09 and draft 2020-12 read apart, and others.

    Two readings are left out, on which the jsonschema package is no oracle. ``dependencies``:
    no vocabulary of the draft holds it, and the package reads it as an annotation. An
    ``unevaluatedProperties`` in a schema ``applied`` to the instance itself: it evaluates every
    key left (section 9.3.2.4), and the package leaves them to one around it. The package reads
    ``contains`` through `_uncounted`.
    """
    if depth == 0:
        return {"type": rng.choice(["integer", "string", "array", "object"])}

    def below() -> Any:
        return _below(rng, depth - 1)

    def member() -> Any:
        return _below(rng, depth - 1, applied=True)

    drawn = {
        "items": lambda: rng.choice([[below()], [below(), below()], below()]),
        "additionalItems": lambda: rng.choice([False, below()]),
        "prefixItems": lambda: [below()],
        "contains": below,
        "minContains": lambda: rng.choice([0, 1, 2]),
        "properties": lambda: {"a": below()},
        "allOf": lambda: [member()],
        "dependentSchemas": lambda: {"b": member()},
        "unevaluatedItems": lambda: rng.choice([False, below()]),
        "unevaluatedProperties": lambda: rng.choice([False, below()]),
    }
    if applied:
        del drawn["unevaluatedProperties"]
    return {keyword: drawn[keyword]() for keyword in rng.sample(sorted(drawn), rng.randint(1, 3))}


def _uncounted(schema: Any) -> Any:
    """Return ``schema`` with each ``contains`` where the jsonschema package counts no item by it.

    Section 9.3.1.3 of draft 2019-09 counts none as evaluated, and the package does, as draft
    2020-12 has it. A schema under ``not`` evaluates nothing, and two of them assert what it does.
    """
    if isinstance(schema, list):
        return [_uncounted(held) for held in schema]
    if not isinstance(schema, dict):
        return schema
    read = {keyword: _uncounted(held) for keyword, held in schema.items()}
    if "contains" in read:
        counting = {k: read.pop(k) for k in ("contains", "minContains") if k in read}
        read["allOf"] = [*read.get("allOf", []), {"not": {"not": counting}}]
    return read


@pytest.mark.parametrize("keyword", ["unevaluatedItems", "unevaluatedProperties"])
def test_a_schema_under_an_unevaluated_keyword_is_read_in_the_documents_draft(keyword) -> None:
    rng = random.Random(f"2019:{keyword}")
    items = keyword == "unevaluatedItems"
    around: list[Any] = [{}, {"items": [{}]}] if items else [{}, {"properties": {"a": {}}}]
    admitted = refused = apart = 0
    for _ in range(600):
        found = {"contains": _below(rng, 1)} if items and rng.random() < 0.4 else {}
        beside = {**rng.choice(around), **found}
        schema = {"$schema": DRAFTS[2019], **beside, keyword: _below(rng, 2)}
        assert older(schema) == 2019
        admits = compile_schema(schema)
        reference = jsonschema.Draft201909Validator(_uncounted(schema))
        counting = jsonschema.Draft201909Validator(schema)
        for _ in range(12):
            held = _value(rng, 3), _value(rng, 3)
            value = list(held) if items else dict(zip("ab", held, strict=True))
            assert admits.is_valid(value) == reference.is_valid(value), (schema, value)
            admitted += reference.is_valid(value)
            refused += not reference.is_valid(value)
            apart += reference.is_valid(value) != counting.is_valid(value)
    assert min(admitted, refused) > 1500, (admitted, refused)
    assert apart > (50 if items else 0), apart
