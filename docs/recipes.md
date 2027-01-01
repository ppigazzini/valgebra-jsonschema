---
description: Tasks done end to end with a JSON Schema in hand -- a model's tool call, a schema change checked before release, a result read closed, a number that is finite, a schema split across documents, files checked against a schema, and what a schema asserts.
---

# Recipes

Each recipe is one task done end to end with a JSON Schema already in hand, and each says what
it cannot do. Each block runs as written. What a keyword compiles to is
[the compiler page](compiler.md)'s, and where a reading differs from another validator's is
[the ledger of differences](conformance.md#differences-ledger)'s.

## A model's tool call, against the schema it was shown

A model calling a tool writes the arguments as JSON against the `inputSchema` it was shown, and
nothing about the model makes them belong. Compiling that same schema checks them, so the schema
is written once: what the model reads and what the call is held to are one document. `load`
parses the arguments and checks them in one call, and its error names each wrong argument, which
the server returns to the model as a tool error:

```python
from valgebra import ValidationError
from valgebra_jsonschema import read_tool

GET_WEATHER = {
    "name": "get_weather",
    "description": "The forecast for a city.",
    "inputSchema": {
        "type": "object",
        "properties": {
            "city": {"type": "string", "minLength": 1},
            "unit": {"enum": ["celsius", "fahrenheit"]},
            "days": {"type": "integer", "minimum": 1, "maximum": 7},
        },
        "required": ["city", "unit"],
        "additionalProperties": False,
    },
}
ARGUMENTS = read_tool(GET_WEATHER).arguments


def call(arguments: str) -> dict[str, object]:
    """Answer a `tools/call` of `get_weather`: the forecast, or an error the model reads."""
    try:
        parsed = ARGUMENTS.load(arguments)
    except ValidationError as error:
        return {"content": [{"type": "text", "text": str(error)}], "isError": True}
    return {"content": [{"type": "text", "text": f"{parsed['city']}: sunny"}], "isError": False}


refused = call('{"city": "Turin", "unit": "kelvin", "country": "IT"}')
assert refused["isError"]
assert refused["content"][0]["text"].splitlines() == [
    "2 validation errors:",
    (
        "at unit: expected a string matching 'celsius|fahrenheit', "
        "got 'kelvin' [string_pattern_mismatch]"
    ),
    "at country: expected no unexpected key, got 'country' [extra_forbidden]",
]
assert not call('{"city": "Turin", "unit": "celsius", "days": 3.0}')["isError"]
```

`"days": 3.0` meets `"type": "integer"`: JSON Schema reads a number by its value, and `3.0` is
the integer 3, where valgebra's own `int` refuses it
([valgebra's recipe for a tool call](https://ppigazzini.github.io/valgebra/get-started/recipes/#a-models-tool-call)
writes the schema a second time, as a `TypedDict`). An argument the tool does not take is
refused by `additionalProperties: false`; a schema without it admits any other key with any
value.

**It checks, and does not convert.** `"days": "3"` is a string, and the model is told so rather
than the value read as a number. `format` asserts nothing unless asked:
`read_tool(spec, assert_format=True)` reads 24 formats as assertions and refuses a schema
naming any other ([what a tool's schema may hold](mcp.md#what-a-tools-schema-may-hold)).

## A schema change, checked before release

Whether a new version of a schema breaks its users is a question about two sets, and which one
must hold the other turns on who writes the value (Habib et al. 2021, §2.2). A **request** is
written by an old client and read by the new server, so every old value must be a new one: the old
schema lies inside the new. A **response** is written by the new server and read by an old client,
so the new schema must lie inside the old. Two documents can differ where their sets do not, so
the check compares the sets, not the text:

```python
from valgebra_jsonschema import compile_schema

ORDER_V1 = {
    "type": "object",
    "properties": {
        "id": {"type": "integer", "minimum": 1},
        "status": {"enum": ["open", "paid"]},
    },
    "required": ["id", "status"],
}
# The same set, its fields written once under `$defs`.
ORDER_V1_DEFS = {
    "$defs": {"id": {"type": "integer", "minimum": 1}, "status": {"enum": ["open", "paid"]}},
    "type": "object",
    "properties": {"id": {"$ref": "#/$defs/id"}, "status": {"$ref": "#/$defs/status"}},
    "required": ["id", "status"],
}
# A status added.
ORDER_V2 = {
    **ORDER_V1,
    "properties": {**ORDER_V1["properties"], "status": {"enum": ["open", "paid", "refunded"]}},
}
# A field required.
ORDER_V3 = {
    **ORDER_V1,
    "properties": {**ORDER_V1["properties"], "currency": {"type": "string"}},
    "required": ["id", "status", "currency"],
}


def check(old: object, new: object, role: str) -> int:
    """Return a CI step's exit status for a change: 0 compatible, 1 a break, 2 undecided."""
    before, after = (compile_schema(schema, assert_format=True) for schema in (old, new))
    inner, outer = (before, after) if role == "request" else (after, before)
    return {"subset": 0, "not_subset": 1, "undecided": 2}[inner.relation_to(outer)]


for role in ("request", "response"):
    assert check(ORDER_V1, ORDER_V1_DEFS, role) == 0
assert check(ORDER_V1, ORDER_V2, "request") == 0
assert check(ORDER_V1, ORDER_V2, "response") == 1  # an old client refuses "refunded"
assert check(ORDER_V1, ORDER_V3, "request") == 1  # an old client sends no currency
assert check(ORDER_V1, ORDER_V3, "response") == 0
assert check({"type": "array"}, {"type": "array", "uniqueItems": True}, "request") == 1
RANK = {"type": "integer", "minimum": 1, "maximum": 2}
RANKS = {"type": "array", "items": RANK, "uniqueItems": True}
assert check(RANKS, {"type": "array", "maxItems": 2}, "request") == 2
LISTED = {"enum": [1, 2]}
assert check(RANK, LISTED, "request") == 1  # by an instance of a subclass of int
assert all(compile_schema(LISTED).is_valid(rank) for rank in (1, 2))  # every rank JSON writes
SIZE = {"type": "string", "pattern": "^[sml]$"}
assert check(SIZE, {"enum": ["s", "m", "l"]}, "request") == 0
LINK = {"type": "string", "format": "uri"}
assert check(LINK, {"type": "string", "format": "uri-reference"}, "request") == 0
assert check(LINK, {"type": "string", "format": "date-time"}, "request") == 1
assert check({"type": "string"}, LINK, "request") == 1  # an old client sends "/orders/1"
```

`assert_format=True` reads each `format` as an assertion, which is what a service checking it
makes of it. Without it a `format` annotates, and a change of one is no change of the set.

`ORDER_V3` holds as a response because the first version is open: it admits a `currency` of any
value already, so every new response is one an old client reads.

**Undecided is not compatible.** `uniqueItems` is an
[opaque keyword](compiler.md#opaque-keywords), exact on membership, and a relation that
looks inside one answers `undecided`. An array of distinct integers from 1 to 2 holds two at most,
so the last change breaks no client, and the relation, which counts only values a schema lists, does
not prove it. That an array may repeat an item is no such question, and the change before is a
break. The exit status keeps the two apart, so a gate passing on
0 alone passes no change it could not decide; a test asserting a compatibility compares with
`"subset"`, never with `!= "not_subset"`. A proof is about the schemas, not about data stored
under the old one, which
[valgebra's recipe for stored data](https://ppigazzini.github.io/valgebra/get-started/recipes/#stored-data-against-a-new-schema)
reads row by row.

**A break may be one no JSON makes.** A range that few numbers pass is `not_subset` of an `enum` of
those numbers, as `RANK` is of `LISTED`: an instance of a subclass of `int`, which `json.loads`
never returns, passes the first and equals no value the second lists
([the universe](how-it-works.md#from-a-document-to-a-set)). No client meets that break. Try each
value on the new schema to tell it from one a client meets, or keep the keyword. A `pattern` that
few strings match is `subset` of an `enum` of them, as `SIZE` is.

## A result read as another step's input

A step's result feeds a later step whose input schema names the same values under other keys:
the result's `a` and `b` are the input's `x` and `y`. Whether every result is an input is one
inclusion once the input is read over the result's keys, and `renamed` reads it so, renaming
the keys each keyword names rather than the text. The result's two keys agree, and the input's
`if` reads exactly that agreement, so neither field alone would answer it:

```python
from valgebra_jsonschema import compile_schema, renamed

RESULT = {
    "type": "object",
    "required": ["a", "b"],
    "properties": {"a": {"type": "integer"}, "b": {"type": "integer"}},
    "oneOf": [
        {"properties": {"a": {"const": 1}, "b": {"const": 1}}},
        {"properties": {"a": {"const": 2}, "b": {"const": 2}}},
    ],
}
INPUT = {
    "type": "object",
    "required": ["x", "y"],
    "properties": {"x": {"type": "integer"}, "y": {"type": "integer"}},
    "if": {"properties": {"x": {"const": 1}}},
    "then": {"properties": {"y": {"const": 1}}},
    "else": {"properties": {"y": {"const": 2}}},
}
over_result = renamed(INPUT, {"x": "a", "y": "b"})
assert compile_schema(RESULT).relation_to(compile_schema(over_result)) == "subset"
```

The renaming is a permutation of the key strings, so a key the input names under a new name is
given the old one, and no two keys of a member become one. A keyword naming keys a renaming
cannot follow is refused: `patternProperties`, a `propertyNames` other than a list of names, and
a reference anywhere but into the definitions.

## A result read closed, as an assumption

A published result is open: a key it does not name may hold any value, so a detection meets a
distance argument through a `unit` and a `value` it never names. A server that sends no key its
schema does not name is described by the schema read closed, and `closed` reads it so: the root
with `unevaluatedProperties: false`, which counts a key a `$ref` or an `allOf` declares as named,
where `additionalProperties: false` sees its sibling `properties` alone and here empties the
result:

```python
from valgebra import intersection, nothing

from valgebra_jsonschema import closed, compile_schema

DETECTION = {
    "$defs": {
        "Found": {
            "type": "object",
            "properties": {"object_id": {"type": "string"}},
            "required": ["object_id"],
        }
    },
    "allOf": [{"$ref": "#/$defs/Found"}],
    "properties": {"confidence": {"type": "number", "minimum": 0, "maximum": 1}},
    "required": ["confidence"],
}
DISTANCE = {
    "type": "object",
    "properties": {
        "unit": {"type": "string", "const": "m"},
        "value": {"type": "number", "minimum": 0.2, "maximum": 0.6},
    },
    "required": ["unit", "value"],
}
argument = compile_schema(DISTANCE)
assert intersection(compile_schema(DETECTION), argument).relation_to(nothing) == "not_subset"
reading = compile_schema(closed(DETECTION))
assert intersection(reading, argument).relation_to(nothing) == "subset"
assert reading.is_valid({"object_id": "obj_1", "confidence": 0.9})
assert not reading.is_valid({"object_id": "obj_1", "confidence": 0.9, "unit": "m"})
sibling = compile_schema({**DETECTION, "additionalProperties": False})
assert sibling.relation_to(nothing) == "subset"
```

The closed reading is narrower than the published one, never wider, so a proof over it is a
proof under the assumption that the server sends no other key, and a result carrying one breaks
the assumption rather than the schema. Only the root is closed: a record under a property stays
as written, one a `$ref` reads as the root among them, and a key the
root's own `additionalProperties` holds a schema for is evaluated, and kept. A root with an
`unevaluatedProperties` of its own evaluates every key, so it is given as it is.

Where a reference may lead back to the root, the closing is written around it, as
`{"$ref": …, "unevaluatedProperties": false}` with the published schema whole under `$defs`, so a
tree's nodes stay open under a closed root. A tree that declares no `$id` is held there under the
URI `published.invalid`. Two closed trees stand in one document where one of them declares an
`$id`, and a tree naming a supplied document by a reference with a `.` or a `..` step, or by a query
alone, declares one too.

An older draft's document is upgraded first, so a document supplied beside it declares its own
`$schema`, or is read as draft 2020-12. The compiler refuses the closing where it refuses
`unevaluatedProperties` beside the root's other keywords, an `anyOf` of seven branches that each
name a key of their own among them.

## A number that is finite

JSON numbers have no infinity, but a number past the float range, as `1e400`, is one
`json.loads` reads as `math.inf`, and `{"type": "number"}` admits it: a joint command, a price or
a timeout taking any number takes that one too. "Finite" is a set JSON Schema states, the float
range as bounds, so a relation through it is decided, where a predicate testing `math.isfinite`
would be read for membership alone:

```python
import json
import math

from valgebra_jsonschema import compile_schema

LARGEST = 1.7976931348623157e308
FINITE = {"type": "number", "minimum": -LARGEST, "maximum": LARGEST}
finite = compile_schema(FINITE)
number = compile_schema({"type": "number"})

assert number.is_valid(json.loads("1e400"))
assert json.loads("1e400") == math.inf
assert not finite.is_valid(json.loads("1e400"))
assert finite.is_valid(1e308)
assert number.relation_to(finite) == "not_subset"
joint = compile_schema({"type": "number", "minimum": -2.6, "maximum": 2.6})
assert joint.relation_to(finite) == "subset"
```

A bound inside the float range is finite already, so a schema bounded on both sides needs no more,
and only a side no bound closes admits an infinity.

## A schema split across documents

A `$ref` may name another document by its URI. Nothing is fetched: each document a reference
may name is passed in `documents`, keyed by the URI the reference resolves to, and a reference
to any other is refused when the schema compiles, never when a value is checked:

```python
from valgebra_jsonschema import Unsupported, compile_schema

ADDRESS = {
    "$id": "https://example.com/schemas/address.json",
    "type": "object",
    "properties": {
        "street": {"type": "string"},
        "country": {"type": "string", "pattern": "^[A-Z]{2}$"},
    },
    "required": ["street", "country"],
}
CUSTOMER = {
    "$id": "https://example.com/schemas/customer.json",
    "type": "object",
    "properties": {"name": {"type": "string"}, "shipping": {"$ref": "address.json"}},
    "required": ["name"],
}

customers = compile_schema(CUSTOMER, documents={ADDRESS["$id"]: ADDRESS})
assert customers.is_valid({"name": "Ada", "shipping": {"street": "Via Roma 1", "country": "IT"}})
assert not customers.is_valid(
    {"name": "Ada", "shipping": {"street": "Via Roma 1", "country": "Italy"}}
)

refused = False
try:
    compile_schema(CUSTOMER)
except Unsupported as error:
    refused = True
    assert str(error) == "$ref 'address.json' names a document this one does not hold"
assert refused
```

`address.json` resolves against the customer schema's `$id` to the address schema's. Documents
kept as files are read the same way: each file parsed, keyed by its `$id`, or, where it declares
none, by the URI the references name it by. A supplied document declaring no `$schema` is read
in the compiled document's dialect.

**A document on the network is the caller's to fetch.** A schema naming one by an `https` URI
compiles only once the caller has fetched the document and passed it, so which hosts to trust is
the caller's decision; a tool's schema reads the protocol's rule against dereferencing a network
reference the same way ([what a tool's schema may hold](mcp.md#what-a-tools-schema-may-hold)). A URI two schema
objects of one document claim is refused where a reference names it
([the inventory](conformance.md#the-inventory)).

## Files checked against a schema

A directory of JSON files, configurations or fixtures, is checked against one schema file by
file. `validate_json` parses each file's bytes and checks the value in one call, building no
error for a file that belongs, and each failure carries the path to the wrong value and a code:

```python
from valgebra import ValidationError
from valgebra_jsonschema import compile_schema

SERVICE = {
    "type": "object",
    "properties": {
        "name": {"type": "string", "minLength": 1},
        "release": {"type": "string", "format": "date"},
        "port": {"type": "integer", "minimum": 1, "maximum": 65535},
    },
    "required": ["name", "release"],
    "additionalProperties": False,
}
SERVICES = compile_schema(SERVICE, assert_format=True)


def problems(text: bytes) -> list[tuple[tuple[object, ...], str]]:
    """Return the path and the code of each reason the schema refuses a file's bytes."""
    try:
        SERVICES.validate_json(text)
    except ValidationError as error:
        return [(item["path"], item["code"]) for item in error.errors]
    return []


# Each file's bytes, as `path.read_bytes()` returns them.
files = {
    "web.json": b'{"name": "web", "release": "2026-11-18", "port": 8080}',
    "jobs.json": b'{"name": "", "release": "18/11/2026", "port": 0, "debug": true}',
    "admin.json": b'{"name": "admin"',
}
assert {name: problems(text) for name, text in files.items()} == {
    "web.json": [],
    "jobs.json": [
        (("name",), "too_short"),
        (("port",), "union_error"),
        (("release",), "string_pattern_mismatch"),
        (("debug",), "extra_forbidden"),
    ],
    "admin.json": [((), "json_invalid")],
}
```

**Report the path and the code, not the message.** A message renders the set the schema
compiled to, not the keyword it was written as: a `format` reads as its
regular expression or its function, a `pattern` as its translation into valgebra's dialect, and an `integer`
with a bound as `int and >= 1, float and >= 1`; `Compiler.reworded` names
[the first two in the schema's text](compiler.md#a-failure-in-the-schemas-text). The path names the value and the code the
failed check, and both are stable. The keyword that made a failure is the compiler's to name:
`Compiler(schema).located(failure, value)` adds `keyword` and `keywordLocation`, the location
along the evaluation path through each `$ref` as a JSON Pointer, as JSON Schema's output names an
error, so a `minimum` refusing `0` is named `minimum` at `/minimum` where valgebra reports
`union_error`,
and a missing key is named by the `required` asking for it. A key or an item no schema reads is named
by the `unevaluatedProperties` or the `unevaluatedItems` that is `false`, whatever else the value
fails. A failure of a union is located in the
branch it is of: the one whose `const` or `enum` holds the value's tag, and where no key is a tag
the one that makes that failure when it is checked alone. In a union of objects, by a `type` beside it
or in each branch, a tag that is no branch's is located at the union, as `/oneOf`, and `reworded`
lists the tags in its `expected`: `one of: the literal 'device', the literal 'server'`. A branch of an
`anyOf` that holds, an `if` and the side it does not pick name nothing, and a failure no keyword made gains neither
key. `Compiler(schema).at(location)` returns the schema object the location's keyword sits in,
each `$ref` on the way followed as evaluation followed it, which a plain pointer walk cannot do:
`/properties/pos/$ref/maximum` gives the object under `$defs` holding the `maximum`. Where that
object's resource declares an absolute `$id`, `located` adds `absoluteKeywordLocation`, its URI
and a fragment, as `https://example.com/joint#/maximum`. `admitted(schema)` words what that
object admits, one phrase for each value or branch, from `constants`, `branches`, `interval` and
`length`: `['"mug"', '"bottle"', '"box"']`, `['a number from 0.2 to 0.6']`, `['a string of 1 to
300 characters']`, and `None` for a schema those readers do not read, a union of several objects among
them. Joining the phrases, `or`
between them or `one of` before them, is the caller's.

**Read a whole refusal with `failures`,** where the schema holds an `if` or a union. A set holds no
order between the two sides of an `if`, so valgebra reports the one nearer the value, which may be
the side the `if` does not pick: it says of a slow walk past the slow limit that its mode is not
`"fast"`, and whoever follows that walks faster. `Compiler.failures(error, value)` returns each
failure as `located` does, with the ones of the side the `if` picks in place of the other's, as
valgebra reports that side alone:

```python
from valgebra import ValidationError
from valgebra_jsonschema import Compiler

walk = {
    "properties": {"mode": {"enum": ["slow", "fast"]}, "speed": {"type": "number"}},
    "required": ["mode", "speed"],
    "if": {"properties": {"mode": {"const": "fast"}}},
    "then": {"properties": {"speed": {"maximum": 1.5}}},
    "else": {"properties": {"speed": {"maximum": 0.5}}},
}
compiler = Compiler(walk)
values = compiler.compile(walk)
call = {"mode": "slow", "speed": 0.8}
try:
    values.validate(call)
except ValidationError as error:
    assert [failure["path"] for failure in error.errors] == [("mode",)]
    told = compiler.failures(error, call)

assert [(failure["path"], failure["keywordLocation"]) for failure in told] == [
    (("speed",), "/else/properties/speed/maximum")
]
```

It reads the branch of a union off every failure of the report, where `located` has one, so it tells
two branches that share a failure apart. `limit` bounds how many failures it returns, as it bounds
those of `validate`.

A file in TOML or YAML is parsed by the library that owns the
format, and the value it returns checked with `validate`, which reads only what `json.loads`
could return: a TOML date is no JSON value, and no schema admits it. `assert_format=True`
refuses a schema whose `format` is one it does not read, as the `url` some write for `uri`, so a
schema from elsewhere compiles with formats as annotations or not at all.

## What a schema asserts

A keyword outside the vocabularies is an annotation, as draft 2020-12 says, so a misspelled bound
bounds nothing. `ignored_keywords` lists each with its place in the schema, a JSON Pointer.
`compile_with_fallbacks` returns the compiler beside the set, and the compiler records in `opaque`
each keyword it read as an opaque predicate; `compile_schema` refuses a keyword it does not read:

```python
from valgebra_jsonschema import (
    Unsupported,
    compile_schema,
    compile_with_fallbacks,
    ignored_keywords,
)

PROFILE = {
    "type": "object",
    "properties": {
        "name": {"type": "string", "maxLenght": 20},
        "tags": {"type": "array", "uniqueItems": True},
    },
}
compiler, profiles = compile_with_fallbacks(PROFILE, PROFILE)
assert ignored_keywords(PROFILE) == [("maxLenght", "/properties/name/maxLenght")]
assert compiler.opaque == {"uniqueItems"}
assert profiles.is_valid({"name": "a" * 50})  # the misspelled bound bounds nothing

refused = False
try:
    compile_schema({"prefixItems": [{"type": "string"}], "additionalItems": False})
except Unsupported as error:
    refused = True
    assert str(error) == "keyword 'additionalItems' beside 'prefixItems': draft 2020-12 has 'items'"
assert refused
```

A schema's author reads the list for a keyword meant to assert, and `opaque` for the keywords a
relation through the schema answers `undecided` across. `additionalItems` beside `prefixItems`
is refused rather than read as an annotation, since its author meant the items past the prefix,
which draft 2020-12 constrains by `items`; alone it constrains nothing in any draft, and is
listed.

**`compile_with_fallbacks` reads draft 2020-12.** It compiles the document as given, so an older
one, or one holding an older schema, goes through `upgrade(document, older(document))` first, which
`compile_schema` does itself.
`ignored_keywords` reads the document before that, and lists each keyword its draft ignores: a
`maximum` beside a draft-07 `$ref` caps nothing there, as the draft says.
A `$defs` entry no reference names is never compiled, so its keywords are listed where the draft
ignores them, and otherwise not checked.
