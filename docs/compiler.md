---
description: How each JSON Schema keyword becomes a set, what is opaque, and what is refused.
---

# The compiler

`valgebra_jsonschema/schema.py` compiles JSON Schema draft 2020-12, and drafts 2019-09, 07, 06
and 04 through `upgrade`, into valgebra sets. [How it works](how-it-works.md) is the same ground
in brief, with diagrams; [the conformance page](conformance.md) holds the keyword
inventory and the ledger of differences. The universe is
what `json.loads` returns for a JSON text — `None`, `bool`, `int`, a `float` that is not NaN,
`str`, `list`, and `dict` with `str` keys, nested. JSON has no NaN (RFC 8259 §6), and
`json.loads` builds one only from the token `NaN`, so no schema admits it; an infinity is
`json.loads`'s reading of a number past the float range, such as `1e400`, and stands for it. On it the translation is exact for every keyword it accepts, with
patterns read as ECMA-262 defines them; where a pattern uses a construct valgebra's engine
refuses, the schema is refused. A compiled set holds nothing of the document it was read from, so
a caller may edit the document, or the mappings given beside it, afterward.

## Keyword semantics

An assertion keyword constrains one kind and passes every other kind: `{"minimum": 3}`
admits `"a"`. Each such keyword compiles to `complement(kind) | refined`, and a schema
object to the meet of its keywords. Where `type` already confines the instance to the
keyword's kind, the guard's other half is empty after the meet and is left out. Where
`type` names arrays alone, `items` and `prefixItems` compile to lists whose every item is
a compiled subschema, and where it names objects alone, `properties`, `patternProperties`,
`required` and `additionalProperties` to a record whose every value is one: each lies
inside the JSON arrays or objects, so the kind's own set is left out of the meet too, and
a walk reads each value once. `{"type": "array", "items": {"type": "string"}}` is
`list[str]`; `patternProperties` read by a predicate is one over every `dict`, and keeps
the kind. A subschema of `allOf`, `anyOf`, `oneOf` or `not` that names no `type` reads the
one of the schema holding it, since each of the four is a Boolean operation: a value
outside `type` is in no set the whole schema admits, so a branch may hold any of those
(`Compiler.confined`). `{"type": "object", "oneOf": […]}` over branches of `properties` is
a union of records, as it is with `type` written in each branch. An array's kind in a
guard is the bare `list`, and an object's the bare `dict`: every compiled set is met with
the JSON values, inside which the bare kind and the JSON one agree, and valgebra decides
the complement of the bare kind where it declines that of the recursive one. The walk
reads whether an array or an object lies outside the kind from its type alone, rather than
from its items.

A schema whose guard reaches past the JSON values is met with them, once however many
keywords do, and only where it is used as itself and no `type`, `enum` or `const` of its
own pins the kind. The complement that is a `not` reaches past them too, and so does a
branch of `allOf` or `anyOf`, or a `then` or an `else`, holding either: the schema applying
it is met with them in its place (`Compiler.applied`), since the meet distributes over a
union. Where `not`,
`oneOf`, `if` and `contains` complement a schema, the complement reads its keywords' meet
alone (`Compiler.compile_body`): it is met with a set inside the JSON values, where the
two agree, and valgebra decides the complement of the bare meet where it declines that of
a meet holding the recursive universe.

| keyword | set |
|---|---|
| `type` | union of kinds; `integer` is an `int` that is not a `bool`, or a `float` that is a multiple of 1 |
| `enum`, `const` | union of the constants under JSON equality: `1` and `1.0` are one number, `true` is not `1`; the strings are one pattern, which matches each of them and no other text; arrays and objects compare structurally |
| `minimum`, `maximum`, `exclusive*` | bound refinements on `int` and `float`, the bounds of one object read as one interval a kind; an integral float bound is its integer, so `0` and `0.0` build one bound and word an error alike |
| `multipleOf` | an integral step up to `2**53`, and a step in halves, is valgebra's `MultipleOf`; the integral multiples of any other fraction `p/q` are the multiples of `p`, and the rest are opaque, checked in exact rational arithmetic, as are the multiples of a step past `2**53`, which no float equals |
| `minLength`, `maxLength` | length refinements, in code points |
| `pattern` | `p` becomes `(?s:.*)(?:p')(?s:.*)`, and `^p$` becomes `p'` alone, an anchor taking the place of the text on its side where `p` alternates outside no group; `p'` is `p` read by ECMA-262's grammar under the `u` flag and written back with every literal a code point, every class a list of code point ranges and property escapes, of a General_Category, a Script or a binary property, `\d`, `\w`, `\s` and their negations the ASCII and ECMA-262 ranges they denote, `.` every code point but the four line terminators, and `\b`, `\B` boundaries of ASCII word characters: ECMA-262 searches, valgebra's `Regex` matches the whole string, and the two dialects read those constructs differently. An escape of punctuation, a lone `]` or `}` and a `{` that opens no count are the character, but for `{,`, which Python's `re` reads as a count from zero; it and any other construct invalid under `u` are refused. Lookaheads opening a pattern, `^(?!A)(?=C)B`, are the strings `^B` finds a match in where no match of `A` starts the string and one of `C` does, where `B` alternates at no top level; `^((?!A).)*$` is the strings with no line terminator where `A` occurs nowhere, where `A` matches no empty string and asserts no position. Any other lookaround is outside valgebra's dialect |
| `prefixItems`, `items` | the union of the shorter fixed prefixes and the prefix followed by a repeated tail, which is the whole of it beside a `minItems` no shorter array meets |
| `minItems`, `maxItems`, `min/maxProperties` | length refinements |
| `contains`, `minContains`, `maxContains` | arrays not all of whose elements lie outside the subschema, and for `maxContains` of zero, all of them; a `minContains` of zero with no `maxContains` asserts nothing, and a count past those is [opaque](#opaque-keywords) |
| `properties`, `required`, `additionalProperties` | one record: optional and required fields, and a catch-all clause for every other key; a required key outside `properties` takes the additional schema |
| `dependentRequired`, `dependentSchemas`, `dependencies` | "key absent, or the dependency holds"; `dependencies` holds an array of names or a subschema under each key, the two keywords it was split into |
| `allOf`, `anyOf`, `not` | meet, union, complement within the JSON values; a branch beside its own `not` makes the meet empty and the union every value, [a predicate in it](#opaque-keywords) or none |
| `oneOf` | each branch minus every other branch not proved disjoint from it, by what the two schemas say or else by valgebra |
| `if`, `then`, `else` | `(if & then) | (~if & else)`, and `~if | then` or `if | else` where the other branch is left out |
| `unevaluatedProperties`, `unevaluatedItems` | on each case of which in-place subschemas hold, the keys or items no keyword beside it nor holding subschema evaluates (draft 2020-12, section 11), read as the object group or the array of a prefix that leaves them to the subschema. What an `allOf` or a `$ref` applies is evaluated on every case, and a branch evaluating no more than every other branch of its `anyOf` or `oneOf` adds none, so an `anyOf` of `required` lists is one case and one of six branches naming a key each is 63. More than 64 cases, or a `$ref` reaching itself at one instance, is refused. Where a `$ref` beside it leads back to this schema, one level down the value, the keyword's set is a `recursive` fixpoint, and more than four such inside each other are refused |
| `$ref` | resolved against the base URI it sits under, to a resource of the document and a JSON pointer or `$anchor` in it; compiled as a `recursive` fixpoint over its target |
| `$dynamicRef`, `$dynamicAnchor` | a `$dynamicAnchor` names its schema object as an `$anchor` does; a `$dynamicRef` reads the dynamic scope only where its target sets a dynamic anchor of the fragment's name, and names the outermost schema object of the scope that sets one (draft 2020-12, sections 7.1 and 8.2.3.2). Where one schema object of every document sets that name, it is the `$ref` it resolves as; anywhere else the document compiles again keeping the scope, each schema object once per binding of the names its scope holds, and a target some scope may lead back to is a `recursive` fixpoint |

Annotations assert nothing and are skipped: `title`, `description`, `default`, `examples`,
`deprecated`, `readOnly`, `writeOnly`, `format` (the format-annotation vocabulary is the
default), the `content*` keywords, `$comment`, `$defs`. `$id` and `$anchor` assert nothing
either: `$id` sets the base URI of its resource, which the references inside resolve against
(draft 2020-12, section 8.2), and `$anchor` names its schema object within that resource. A schema
object declaring another draft by a `$schema` is [read in that draft](#a-draft-inside-another).

## `format`, on request

`format` is an annotation, as draft 2020-12 makes it. `compile_schema(schema, assert_format=True)`
reads it as an assertion over strings or over numbers, and passes every other kind as any
assertion does.

| format | read as |
|---|---|
| `int8`, `int16`, `int32`, `int64`, `uint8`, `uint16`, `uint32`, `uint64` | the integers of that width, as the [OpenAPI Format Registry](https://spec.openapis.org/registry/format/) gives them: a range, so a relation through it is decided |
| `date`, `duration`, `ipv4`, `json-pointer`, `relative-json-pointer`, `uuid` | a regular language, so a relation through it is decided |
| `date-time`, `email`, `hostname`, `ipv6`, `iri`, `iri-reference`, `time`, `uri`, `uri-reference`, `uri-template` | a function of the string, exact on membership and [opaque](#opaque-keywords), between two patterns valgebra asks and relates: each match of the first is of the format, and the second matches each string of it, so a relation is `undecided` only where it turns on the strings between them |

Each language is the grammar its specification gives: RFC 3339 for the dates and times, RFC 1123,
4291 and 5321 for the names and addresses, RFC 3986, 3987 and 6570 for the references, RFC 6901
for the pointers. A `oneOf` of two formats is told apart by their patterns, whichever way each is
read:

```python
from valgebra_jsonschema import compile_schema

DATE = compile_schema({"type": "string", "format": "date"}, assert_format=True)
URI = compile_schema({"type": "string", "format": "uri"}, assert_format=True)

assert DATE.relation_to(compile_schema({"type": "string", "maxLength": 10})) == "subset"
assert URI.is_valid("https://example.com/a?b#c")
assert not URI.is_valid("example.com/a b")
assert URI.relation_to(compile_schema({"type": "string", "pattern": ":"})) == "subset"
IRI = compile_schema({"type": "string", "format": "iri"}, assert_format=True)
assert URI.relation_to(IRI) == "subset" and IRI.relation_to(URI) == "not_subset"
```

Each inclusion draft 2020-12 states between formats is proven (validation, section 7.3.5): a `uri`
is an `iri` and a `uri-reference`, and each of these an `iri-reference`.

Any other format is refused, `idn-email`, `idn-hostname` and `regex` among the draft's, since the
assertion left out would admit what the schema refuses.

`assert_format` also takes the names to assert, and any other format annotates:
`INTEGER_FORMATS` maps the eight integer names to their least and greatest values. They are where
a schema says how wide a Rust integer is. schemars, which writes the schemas of the Rust MCP SDK's
tools, gives a `u32` as below, with no `maximum`:

```python
from valgebra_jsonschema import INTEGER_FORMATS, compile_schema

U32 = {"type": "integer", "format": "uint32", "minimum": 0}

assert compile_schema(U32).is_valid(2**32)
assert not compile_schema(U32, assert_format=INTEGER_FORMATS).is_valid(2**32)
```

A name that is none of these formats raises `ValueError`.

The results page has [the official suite's counts](results.md#format-on-request), and the
conformance ledger [the one difference](conformance.md#differences-ledger).

## Older drafts

A schema whose `$schema` names draft 2019-09, draft-07, draft-06 or draft-04 is rewritten by
`upgrade` into the draft 2020-12 schema with the same meaning before it is compiled: an
`items` array becomes
`prefixItems` and `additionalItems` becomes `items`; `dependencies` splits into
`dependentRequired` and `dependentSchemas`; a `$ref` drops its siblings, which those
drafts ignore, but for `definitions` and `$defs`; and a keyword the draft does not know is
dropped, since it reads it as an annotation: `prefixItems`, `minContains` or
`dependentRequired` written into any of them, `if`, `then` and `else` in draft-06, and
`const`, `contains` and `propertyNames` in draft-04 too. `ignored_keywords`
[lists each keyword dropped](#refused-and-ignored), at its place in the document given.
Draft-04 also writes
`exclusiveMinimum` and `exclusiveMaximum` as flags on `minimum` and `maximum`, and `$id`
as `id`; both are rewritten, and an `$id` there is dropped as any keyword the draft does not
know. An older `$id` whose fragment is a plain name, `#foo`, names its
schema object as `$anchor` does, and is rewritten to one. Only keywords that hold subschemas
are descended into, so a property named `items` stays a name. `$defs` holds subschemas in every draft
here, and `contentSchema` from draft 2019-09 on: they assert nothing, and a reference may name a schema in
one. A JSON Pointer names a place in the text as written, so it still reaches a schema below a keyword
dropped or renamed, a sibling of a `$ref` among them, and reads it in the draft of the object holding it.
It reaches one in a value no keyword reads as a schema, a `default` or the `components` of an OpenAPI
document, and reads it in the draft of the schema object around that value, or in the one it declares.

Draft 2019-09 differs less. A `$ref` keeps its siblings, `dependencies` asserts as in 2020-12
([the inventory](conformance.md#the-inventory) says why), and an array `items`, its recursion and
what a `contains` evaluates read apart from 2020-12. The items a `contains` finds are left to
`unevaluatedItems`, which reads `items`, `additionalItems` and itself (draft 2019-09, section
9.3.1.3): `{"contains": {"type": "integer"}, "unevaluatedItems": false}` admits no list there, and
`[1]` in draft 2020-12, whose `contains` evaluates what it finds (section 11.2).
`$recursiveAnchor: true` on the root of a resource is a `$dynamicAnchor` whose name is empty,
and `$recursiveRef: "#"` the `$dynamicRef: "#"` that reads it, as the draft 2020-12 release
notes say the two pairs agree: the reference names the root of the resource holding it, or,
where that root sets the anchor, the outermost schema in the dynamic scope that sets it (draft
2019-09, section 8.2.4.2.2). The empty name is one no draft 2020-12 anchor may spell, so it meets
no anchor of a document. A `$recursiveAnchor: true` on a schema object starting no resource is
refused where it is read, since 2019-09's text reads one anywhere in the scope by its resource's root and the
release notes hold it to a root; so is a `$recursiveRef` of any other value. Where no resource sets the
anchor on its root, no `$recursiveRef` reads the scope, and one off a root asserts nothing.

An `$anchor` is a name the document's draft admits: draft 2019-09's may hold a `:` and starts with a
letter, and 2020-12's may start with `_` and holds no `:`. A name in the fragment of an older `$id` is
spelled as 2019-09's.

### A draft inside another

A schema object inside the document may declare a draft of its own, as a bundled document's resources
do, and is read in it, an `items` array of a draft-07 one inside a draft 2020-12 document among them:

```python
from valgebra_jsonschema import compile_schema

PAIR = {
    "$id": "https://example.com/pair",
    "$schema": "http://json-schema.org/draft-07/schema#",
    "items": [{"type": "integer"}, {"type": "string"}],
}
bundled = compile_schema({"$ref": "https://example.com/pair", "$defs": {"pair": PAIR}})

assert bundled.is_valid([1, "a"])
assert not bundled.is_valid(["a", 1])
```

`upgrade(document, None)` rewrites such schemas of a draft 2020-12 document and copies the rest as it
stands, and returns a document holding none itself, so `upgrade(document, older(document))` is what a
`Compiler` reads, whatever the draft. [The conformance page](conformance.md#the-inventory) says which text each reading follows.

### What `upgrade` returns

It compiles as the document it was given does, and a keyword holding what no schema of the draft may is
refused where it is read, as anywhere. Written out as JSON and read back, it loses what draft 2020-12 has
no words for: the name of an anchor holding a `:`, or of a `$recursiveAnchor`; that a `contains`
evaluates nothing; what a pointer finds by a keyword dropped or renamed; the draft a schema in a value no
keyword reads is read in; and that such a refused value is one.

## Keys

`patternProperties` and a `propertyNames` of words are clauses over keys narrowed by a pattern, so a
relation reads them: `{"patternProperties": {"^x-": {"type": "string"}}, "additionalProperties": false}`
is `subset` of an object of strings and the converse is `not_subset`. A key takes the schema of every
pattern it matches, a conjunction, and valgebra reads two clauses over one key as a disjunction, so the
keys are split where the patterns part, and no two clauses share a key. Patterns of one value schema are
one set of keys. Up to four such sets split the keys into cells, sixteen at most, one clause to a cell;
past four, each set splits the keys by itself into a record of two clauses, and the object is the meet
of the records, a conjunction at each key. Where the patterns open with texts none of which opens
another, as `^a` and `^b` do, no key matches two of them, and each set is one clause however many they are.
`propertyNames: true` names every key, as `{}` does, and `propertyNames: false` names none, so the one
object it admits is the empty one. A `propertyNames` spelling its names out, an `enum`, a `const`, or an
`anyOf` or `oneOf` of them, is the closed record of those keys, each optional: keys as `properties` writes
them, so `{"propertyNames": {"enum": ["k", "j"]}}` over objects is `subset` of
`{"properties": {"k": {}, "j": {}}, "additionalProperties": false}` and the converse too. A name is a
string (draft 2020-12, section 10.3.2.4), so a value that is not one names no key. A `propertyNames`
that is a `$ref` with annotations alone beside it reads as the schema the reference names.

`minProperties` and `maxProperties` count a record's keys. A `minProperties` counting every key the
record can hold requires each, so `{"propertyNames": {"enum": ["k", "j"]}, "minProperties": 2}` over
objects is `subset` of the object requiring `k` and `j`; a `maxProperties` counting the required keys
admits no other, so `{"required": ["k"], "maxProperties": 1}` is `subset` of the closed record of `k`.
A count of fewer keys than the record holds proves no one of them: with `"minProperties": 1` the first
is `undecided` below the object requiring `k`, which `{"j": 1}` refutes.

## A subschema read where it sits

`Compiler(root).compile(schema)` reads a schema object of the document under the base URI it sits
under, the nearest `$id` around it, wherever it is asked from: a property inside an embedded
resource reads that resource's `$defs`, and a subschema of a root declaring an absolute `$id` reads
the root's (draft 2020-12, sections 8.2.1 and 9.1.1). `Compiler.resolve(reference, within=schema)`
resolves a reference against the base URI of the schema object holding it, as its `$ref` resolves;
without `within` it resolves against the root's. An object the document does not hold, or holds
under two bases, reads from the root's.

A `Compiler` reads draft 2020-12 alone. Every method of one made of an older document, or of a document
naming an older draft anywhere inside, raises `Unsupported`: `Compiler(upgrade(root, older(root)))` reads
both, and the parts are then the ones of what `upgrade` returned.

```python
from valgebra_jsonschema import Compiler

inner = {
    "$id": "inner",
    "properties": {"a": {"$ref": "#/$defs/x"}},
    "$defs": {"x": {"type": "string"}},
}
root = {"$ref": "inner", "$defs": {"x": {"type": "integer"}, "inner": inner}}
compiler = Compiler(root)
held = inner["properties"]["a"]
assert compiler.compile(held).is_valid("s")
assert not compiler.compile(held).is_valid(1)
assert compiler.resolve("#/$defs/x", within=held) == {"type": "string"}
assert compiler.resolve("#/$defs/x") == {"type": "integer"}
```

## What a member holds below

`Compiler.below(path)` returns the values a member of the root holds at `path`, a sequence of
keys and `ITEM`, any element of an array: the meet of what each keyword says of them, through
`properties`, `patternProperties`, `additionalProperties`, `prefixItems`, `items`, `allOf`,
`anyOf`, `oneOf`, `if` with `else`, listed values and a `$ref` resolved against the base URI it
sits under. It is an upper bound: `not`, a lone `if`, `$dynamicRef` and `unevaluatedProperties`
narrow nothing at a step, so every value a member holds at the path lies inside, and the set may
hold one no member does. The schema at the path's end compiles under the dynamic scope the path
entered, so a `$dynamicRef` there reads the anchor an evaluation reaching the value reads: below
the spec's strict tree, a child is a strict tree. Whether the bound is tight is a relation
valgebra decides against the whole schema. Branches of a JSON document meet only at a
reference's target, which a step reads once under one dynamic scope however many branches reach
it, and which the next step and the compile read once: a chain of definitions each applying the
next twice costs `below` a call per definition and step.

```python
from valgebra_jsonschema import ITEM, Compiler, compile_schema

page = {
    "$defs": {"run": {"properties": {"tags": {"type": "array", "items": {"enum": ["a", "b"]}}}}},
    "type": "object",
    "properties": {"runs": {"type": "array", "items": {"$ref": "#/$defs/run"}}},
}
tags = Compiler(page).below(("runs", ITEM, "tags", ITEM))
assert tags.is_equivalent(compile_schema({"enum": ["a", "b"]}))
```

`Compiler.properties()` lists each key a branch of the root names, in `properties`, `required` or
`dependentRequired` of the root or of a schema `allOf`, `anyOf`, `oneOf`, `if`, `then`, `else`,
`dependentSchemas` or a `$ref` applies to it in place, each with its `below`. A `$ref` applies
beside the keywords around it, so a root written `{"$ref": ..., "type": "object"}` names its
target's keys beside its own. A root no object satisfies names none, though its branches name
some: merging their `properties` would admit what one branch's `additionalProperties` refuses.

```python
from valgebra_jsonschema import Compiler, compile_schema

tool = {
    "$defs": {"query": {"properties": {"q": {"type": "string"}}, "required": ["q"]}},
    "$ref": "#/$defs/query",
    "type": "object",
    "properties": {"limit": {"type": "integer"}},
}
listed = Compiler(tool).properties()
assert sorted(listed) == ["limit", "q"]
assert listed["q"].is_equivalent(compile_schema({"type": "string"}))
none = {"allOf": [{"properties": {"a": {}}, "additionalProperties": False}, {"required": ["b"]}]}
assert Compiler(none).properties() == {}
```

## A failure in the schema's text

valgebra matches a `pattern` in its own dialect, whole: the compiler writes what it is searched
for in, as ECMA-262's `test` searches, and each class atom as a code point, so a failure names that
text, `a string matching '[\\x{61}-\\x{66}]{2}'` for `^[a-f]{2}$` and
`a string matching '(?s:.*)ab(?s:.*)'` for `ab`.
The strings of a `const` or an `enum` are one pattern too, which reads as the strings themselves:
`a string matching 'celsius|fahrenheit'`.
`Compiler.reworded` returns a failure with each pattern this compiler wrote named in the schema's
text, and those strings as constants, `one of: the literal 'celsius', the literal 'fahrenheit'`, in
`expected` and in `message`. A `format` that asserts, which a failure gives as its patterns and
the function that reads it, is named `a string of format 'uri'`. `Compiler.patterns` holds what the
schema writes for each text.

```python
from valgebra import ValidationError
from valgebra_jsonschema import Compiler

schema = {"type": "string", "pattern": "^[a-f0-9]{24}$"}
compiler = Compiler(schema)
ids = compiler.compile(schema)
assert not ids.is_valid("nope")
try:
    ids.validate("nope")
except ValidationError as error:
    named = compiler.reworded(error.errors[0])
    assert named["expected"] == "a string matching '^[a-f0-9]{24}$'"
```

A failure names a pattern this way wherever a `pattern`, a `propertyNames` pattern or a key of a
closed `patternProperties` fails. A lookahead is read as parts, none of which is the pattern, and
a failure names the part as valgebra gave it; so does a text two patterns translate to, as
`^\d$` and `^[0-9]$` do, or a pattern and a constant, as `^red$` and `"red"` do. `compile_schema` keeps its compiler, and `compile_with_fallbacks`
returns the one it read the schema with. valgebra holds no display text: a marker's fields are
its identity, so a text stored beside a `Regex` would make one pattern two markers that compare
and hash apart.

## Opaque keywords

These have no counterpart in valgebra's set language, so they compile to
predicates: membership is exact, and a relation that has to look inside one answers
"undecided", never a wrong proof. `Compiler.opaque` lists those a schema used.

valgebra relates a predicate to itself and to no other. `uniqueItems` is one callable in every
schema, and a fractional `multipleOf` one per step, so `{"uniqueItems": true}` compiled twice is
proved below itself. The predicates of `minContains`, `maxContains`, `propertyNames` and
`patternProperties`, and in a schema past valgebra's limit those of `oneOf` and `$ref`, read the
sets their subschemas compile to, and two schemas asking one of them of equal sets hold one
callable, as long as either is held. Inside a `$ref` that reaches itself those sets are not built
yet, and the sets are equal where what they are read from is: the text of the subschemas, the base
URI around them, the formats that assert, and the same of every schema their references reach. An
edit elsewhere in either document leaves them equal. A part reading the dynamic scope, a
registered keyword or an annotation that is no JSON value is a predicate of its own at each
compile.

A value these predicates cannot tell is refused, and by the `not` of the schema too. valgebra's walk
stops on a part nested past its bound and on one a registered keyword raises at, and then neither a
subschema nor its complement holds it. A predicate asks both of a part the subschema refuses, and
stops where the parts that stop decide its answer:

```python
from valgebra_jsonschema import Keyword, compile_schema


def even(number: float, _: object) -> bool:
    if number != number // 1:
        raise ValueError(number)
    return number % 2 == 0


keywords = {"x-even": Keyword("number", even)}
at_most_one = {"type": "array", "contains": {"x-even": True}, "maxContains": 1}
held = compile_schema(at_most_one, keywords=keywords)
refused = compile_schema({"not": at_most_one}, keywords=keywords)
assert held.is_valid([2, 3]) and refused.is_valid([2, 4])
# One more even number would make two, and the keyword does not say whether 0.5 is one.
assert not held.is_valid([2, 0.5]) and not refused.is_valid([2, 0.5])
# Two are held already.
assert refused.is_valid([2, 4, 0.5])
```

A schema and its `not` hold every value between them and none in common, whatever predicate the
schema reads. valgebra folds neither, since a predicate of its callers' may answer one value two
ways; each of these answers from the value alone, so an `anyOf` holding both is every JSON value
and an `allOf` none. A document read with [registered keywords](#registered-keywords) folds
neither: their checks are the caller's.

A predicate is written beside what a set still says of its keyword, so a relation that set
settles is decided:

| keyword | inside, whatever the predicate says | outside |
|---|---|---|
| `uniqueItems` | a list of one item or none | a list of two items or more, all one value, of each kind an item may be of the [first](#the-first-value-of-a-schema) its text says one may be; and a list drawn from the scalars the items list, 64 at most, longer than they are many |
| `minContains` n | n items or more, each in the subschema | fewer than n items, or none of them in the subschema |
| `maxContains` n | n items or fewer, or none of them in the subschema | more than n items, each in the subschema |
| `multipleOf` a fraction `p/q` | a multiple of `p` | any other integral number, and `1/2q` |
| `propertyNames` | the object with no key | |
| `patternProperties` | | an object without a required key |

| keyword | why |
|---|---|
| `patternProperties`, in a schema past valgebra's limit | the clauses its patterns split the keys into are what passes it |
| `propertyNames`, but `true`, `false`, one spelling its names out, one reading only `pattern`, `minLength`, `maxLength`, `type`, and a reference to any of these | a key is narrowed by words or listed, and no other schema names them |
| `format`, under `assert_format`, of the ten [read by a function](#format-on-request) | a failure prints a pattern whole, and theirs run to ten thousand characters, or leave a test open: a leap second ends a UTC day, and a domain has 253 characters at most. The two patterns the function stands between decide most relations |
| `uniqueItems` | needs equality across elements |
| `minContains` past one, `maxContains` past zero | need counting |
| `multipleOf` with a fractional step not in halves | `0.0075 % 0.0001` is not zero in binary floating point |
| `oneOf`, and a `$ref` to a definition that does not reach itself, in a schema past valgebra's limit with keys read by predicate too | "exactly one" of two branches is their exclusive or, which no formula writes with each branch once, and a definition inlined at each use is written once per use: the union is met with a count of the branches that hold, and the reference checks the definition's own set |

### The first value of a schema

An array lies outside the same array of unique items where it holds a list that repeats an item, and
a predicate names none. So the compiler reads one value of each kind the items may be off their text,
and leaves the lists of two items or more that are all this value out of `uniqueItems` as a set, which
changes no answer about a value. It is the first in one order, whatever the schema: the shortest string
and among those as long an ASCII letter or digit before any other character, the number of the least
denominator and nearest to 0, the array and the object that hold the least. Fewer items have the same
first value or refuse it, so unique items of a schema stay inside those of a larger one.

A value is written out up to 256 values inside it, 64 items or keys at one level and strings of 256
characters. Past any of these the first of its kind stands for it, `[]`, `{}` or `""`, which is no later
in the order: items that hold it are read as before, and where they refuse it the relation is
`undecided`, as for an array of grids of 64 rows of 64 numbers.

The keywords read are `type`, `const`, `enum`, `minLength`, `pattern`, a `format` that asserts, the four
bounds of a number, an integral `multipleOf`, `required` with the values of its keys, `minItems` with its
items, and `allOf`, `anyOf`, `oneOf` and `$ref` over any of these. Any other keyword, `not` among them,
and two patterns beside each other may refuse the value read, and the relation is then `undecided`:

```python
from valgebra_jsonschema import compile_schema


def repeats(items: dict) -> str:
    array = {"type": "array", "items": items}
    return compile_schema(array).relation_to(compile_schema({**array, "uniqueItems": True}))


assert repeats({"type": "string", "pattern": "^[a-z]{2}-[0-9]+$"}) == "not_subset"  # "aa-0", twice
assert repeats({"type": "integer", "exclusiveMinimum": 2, "multipleOf": 5}) == "not_subset"  # 5
assert repeats({"type": "number", "minimum": 3, "maximum": 2}) == "subset"  # no item, no repeat
assert repeats({"type": "string", "allOf": [{"pattern": "^a"}, {"pattern": "b$"}]}) == "undecided"
```

## Refused, and ignored

`Unsupported` names the keyword: references to a document neither the one compiled nor
`documents` holds, a reference to a URI two schema objects of one document claim or to an anchor
two of one resource set, a supplied document in a dialect not read where a reference names it,
a draft other than 2020-12, 2019-09, 07, 06 and 04 or a meta-schema read [as above](#registered-keywords),
in a document or in a resource inside a draft 2020-12 one, a draft 2019-09 `$recursiveAnchor: true` on a
schema object starting no resource where the root of one sets it too, and a property name holding a lone surrogate.

Its `location` is where the schema object that holds the keyword stands, a JSON Pointer (RFC 6901)
from the root of the document, or from the root of a supplied one after its URI and a `#`:

```python
from valgebra_jsonschema import Unsupported, compile_schema

arm = {f"joint_{n}": {"type": "number", "minimum": 0} for n in range(7)}
arm["joint_5"]["minimum"] = "0"
where = None
try:
    compile_schema({"type": "object", "properties": arm})
except Unsupported as refusal:
    assert str(refusal) == "keyword 'minimum' holds '0', as no schema may"
    where = refusal.location
assert where == "/properties/joint_5"
```

A keyword of a schema that a reference names stands in that schema, and a reference that names nothing
stands where it is written. Of an older draft's document the place is one in the document `upgrade`
returns, where the list under `items` is `prefixItems`. `location` is None where the refusal is of no
schema object of the document, as of one nested past 256 arrays and objects.

A keyword the document's draft does not define is an annotation, as draft 2020-12 says, and
`ignored_keywords(schema)` lists each one with its location, the JSON Pointer (RFC 6901) from the
document's root to the keyword. It reads the document as its author wrote it, in the draft its
`$schema` names, and a schema inside in the one it declares, so a location is a place in that text and
not in the one `upgrade` returns:

```python
from valgebra_jsonschema import ignored_keywords

schema = {
    "$schema": "http://json-schema.org/draft-07/schema#",
    "definitions": {"speed": {"type": "number"}},
    "properties": {
        "speed": {"$ref": "#/definitions/speed", "maximum": 0.5},
        "path": {"type": "array", "items": [{"type": "string", "maxLenght": 9}]},
    },
}
assert ignored_keywords(schema) == [
    ("maximum", "/properties/speed/maximum"),
    ("maxLenght", "/properties/path/items/0/maxLenght"),
]
```

| listed | in |
|---|---|
| a keyword the draft's meta-schema does not define, a later draft's `prefixItems` or `if` among them | every draft |
| each sibling of a `$ref` | drafts 07, 06 and 04 |
| `additionalItems` beside no `items` array | every draft; `compile_schema` refuses it beside `prefixItems` in a draft 2020-12 document |
| `then` or `else` beside no `if` | drafts 2020-12, 2019-09 and 07, which give it no effect there (draft 2020-12, sections 10.2.2.2 and 10.2.2.3) |
| `minContains` or `maxContains` beside no `contains` | drafts 2020-12 and 2019-09, the same (validation vocabulary, sections 6.4.4 and 6.4.5) |
| `exclusiveMinimum` beside no `minimum`, `exclusiveMaximum` beside no `maximum` | draft-04, whose flag says how the bound beside it is read |

An annotation the vocabularies define, a `title` or a `format`, asserts nothing by its definition and
is not listed, nor is a registered keyword named in the second argument,
`ignored_keywords(schema, keywords)`. Every schema object a keyword holds is read, one in `$defs` or `contentSchema` that no
reference names among them, and none below a keyword listed. OpenAPI's `components` is such a keyword, so
a schema inside it is asked by a call of its own, and so is a document supplied in `documents`.

## Registered keywords

Draft 2020-12 lets anyone define a keyword, and says implementations "SHOULD treat keywords they
do not support as annotations", "save for explicit agreement" (draft 2020-12, section 6.5).
Registering one is that agreement: `compile_schema(schema, keywords={name: Keyword(kind,
holds)})` reads `name` as an assertion on `kind`, `"number"`, `"string"`, `"array"` or
`"object"`, every other kind passing as an assertion keyword's does, and `holds(instance, value)`
answering for an instance of the kind, `value` being the keyword's value in the schema. It is an
opaque predicate, recorded in `Compiler.opaque`: membership is exact, and a relation reading
inside it is `undecided`. A unit quaternion, a sum of squares no JSON Schema keyword states, is
one:

```python
import math

from valgebra_jsonschema import Keyword, compile_schema


def unit(quaternion, tolerance):
    return len(quaternion) == 4 and abs(math.fsum(x * x for x in quaternion) - 1) <= tolerance


FOUR = {"type": "array", "prefixItems": [{"type": "number"}] * 4, "minItems": 4, "maxItems": 4}
QUATERNION = {**FOUR, "x-robot-unit-quaternion": 1e-6}
reading = compile_schema(QUATERNION, keywords={"x-robot-unit-quaternion": Keyword("array", unit)})
assert reading.is_valid([0.5, 0.5, 0.5, 0.5])
assert not reading.is_valid([0, 0, 0, 5])
assert compile_schema(QUATERNION).is_valid([0, 0, 0, 5])
assert compile_schema(FOUR).relation_to(reading) == "undecided"
```

A keyword draft 2020-12 defines is not registered, and the attempt raises `ValueError` naming it.
An unregistered keyword stays an annotation.

A schema may name its own meta-schema in `$schema`, whose `$vocabulary` lists the vocabularies
of its dialect, each required or optional. Passed among `documents`, that meta-schema is read:
`compile_schema(schema, documents={uri: meta}, vocabularies={vocabulary: {name: Keyword}})` reads
each vocabulary it names outside draft 2020-12's through the keywords registered for it. An
implementation not recognizing a required vocabulary "MUST refuse to process any schemas that
declare this meta-schema" (draft 2020-12, section 8.1.2), so `UnsupportedDialect` names one no
caller registers, and an optional one's keywords stay annotations. A dialect leaving out core,
applicator, unevaluated or validation is refused too: its keywords would be annotations there,
which the compiler asserts. `dialect(schema, documents, vocabularies)` answers which keywords a
schema's meta-schema registers.

## Measured

```bash
uv run python tools/suite.py --check docs/studies/json-schema-test-suite.json
```

The official JSON-Schema-Test-Suite at commit `89e83a740146`, vendored with its MIT
license. Draft 2020-12, with the four optional files on regular expressions and large
numbers and the one on `dependencies`: 1429 cases run, 1429 passed, 0 failed; 5 skipped, each naming a custom meta-schema as
its dialect; 74 of the run cases go through an opaque predicate. A case's remote documents are the suite's
`remotes/`, vendored with it, and the drafts' meta-schemas from the `jsonschema-specifications`
package, passed as `documents`. Draft-07, through `upgrade`:

```bash
uv run python tools/suite.py --draft 7 --check docs/studies/json-schema-test-suite-draft7.json
```

929 cases run, 929 passed, 0 failed; 0 skipped. Draft
2019-09, through `upgrade`:

```bash
uv run python tools/suite.py --draft 2019-09 --check docs/studies/json-schema-test-suite-draft2019-09.json
```

1256 cases run, 1256 passed, 0 failed; 5 skipped, the same five. Draft-06 and draft-04,
through `upgrade`:

```bash
uv run python tools/suite.py --draft 6 --check docs/studies/json-schema-test-suite-draft6.json
uv run python tools/suite.py --draft 4 --check docs/studies/json-schema-test-suite-draft4.json
```

Draft-06, 841 cases run, 841 passed, 0 failed; 0 skipped. Draft-04, 618 cases run, 618 passed,
0 failed; 0 skipped.

```bash
uv run python tools/suite.py --reference
```

On the same optional files the `jsonschema` package 4.26.0 passes 42 of the 74
`ecmascript-regex` cases and 12 of the 12 `non-bmp-regex` cases: it reads patterns with
Python's `re`, where `\d` matches any Unicode digit and `$` matches before a final newline.
