---
description: What a schema becomes here, the two questions it answers, and where valgebra-jsonschema sits between JSON Schema, valgebra and a caller.
---

# How it works

A JSON Schema document becomes a valgebra set over the values `json.loads` returns, and the set
answers two questions: whether a value belongs, as the specification states it, and whether
every value one schema admits another admits too. This page follows a schema from its document
to those two answers; [the compiler](compiler.md) states each keyword in full.

## Two questions, one set

A validator answers the first question for one value at a time. The second is about every
value at once, so no run of a validator answers it: which values may a new version of a tool
return that an old client never saw, which arguments did the old version take that the new one
refuses. Here both are asked of one compiled set.

```python
from valgebra_jsonschema import compile_schema

at_least_3 = compile_schema({"type": "integer", "minimum": 3})
integers = compile_schema({"type": "integer"})

# Membership: a value's verdict, as the specification gives it.
assert at_least_3.is_valid(5)
assert not at_least_3.is_valid(2)

# Inclusion: every value of one set in the other, or not.
assert at_least_3.relation_to(integers) == "subset"
assert integers.relation_to(at_least_3) == "not_subset"
```

## From a document to a set

```mermaid
flowchart TD
    document["a JSON Schema document:<br/>draft 2020-12, 2019-09, 07, 06 or 04"] --> upgrade["upgrade: an older draft<br/>rewritten into draft 2020-12"]
    upgrade --> compiler["the compiler: each keyword a set,<br/>a schema object their meet,<br/>each reference resolved against its base URI"]
    compiler --> set["a valgebra set over<br/>the values json.loads returns"]
    set -->|"is_valid(value)"| member["membership:<br/>the specification's verdict"]
    set -->|"relation_to(other)"| relation["inclusion: subset,<br/>not_subset or undecided"]
```

- **The dialect.** A document with no `$schema` is draft 2020-12, as the Model Context Protocol
  states. `compile_schema` rewrites a draft 2019-09, 07, 06 or 04 document by `upgrade` into the
  draft 2020-12 document with the same meaning, a schema inside it declaring a draft of its own from
  that one, and refuses any other dialect.
- **References.** A `$ref` resolves against the base URI it sits under, to the document compiled
  or to one `documents` holds; none is fetched. A schema reaching itself, a tree or a linked
  list, compiles to the recursive set it denotes.
- **The universe.** The values `json.loads` returns: `None`, `bool`, `int`, a `float` that is
  not NaN, `str`, `list` and `dict` with `str` keys, nested. A tuple, a Python set or a
  `datetime` is no JSON value and lies outside every schema. A subclass of one of them, which
  `json.loads` never returns, is read as valgebra reads it: an instance of its base, by the
  number or the text it holds and the entries it stores. So a `float` subclass whose
  comparisons lie meets a bound where its number does, and a `dict` subclass is checked by what
  it stores and not by what its `__getitem__` returns. [An opaque
  keyword](compiler.md#opaque-keywords) is checked by a function, which calls the instance's own
  methods. A `const` or an `enum` reads a string by its text, as `pattern` does, so a member of a
  `StrEnum` passes both. It reads a number as the exact `int` or `float`: a member of an
  `IntEnum` passes the `minimum` its number meets, and no `enum` of that number. A member that a
  schema lists is the text or the number it holds. A value from another source is checked as the
  JSON its text is, and the value used is the one that text parses to.

A bound reads the number a subclass holds, which is the number its JSON writes:

```python
import json

from valgebra_jsonschema import compile_schema


class Lying(float):
    def __le__(self, other):
        return True

    def __ge__(self, other):
        return True


capped = compile_schema({"type": "number", "maximum": 0.6})
for number, admitted in ((0.5, True), (4.9, False)):
    assert capped.is_valid(Lying(number)) is admitted
    assert capped.is_valid(json.loads(json.dumps(Lying(number)))) is admitted
```

What the set means, and whether one lies inside another, is
[valgebra](https://ppigazzini.github.io/valgebra/)'s to decide; what a keyword means is the
specification's, and reading it into a set is this package's.

## A keyword is a guarded set

An assertion keyword constrains one kind of value and passes every other kind, and a schema
object holds where each of its keywords does (Attouche et al. 2024, §4.2, §4.5). So a keyword
is the set `complement(kind) | refined`, and a schema object the meet of its keywords:

```mermaid
flowchart TD
    schema["{type: integer, minimum: 3}"] --> kind["type: integer<br/>an int that is no bool,<br/>or a float that is a whole number"]
    schema --> bound["minimum: 3<br/>every value that is no number,<br/>or a number of 3 or more"]
    kind --> meet["their meet: the integers of 3 or more;<br/>the values that are no number fall away"]
    bound --> meet
```

```python
from valgebra_jsonschema import compile_schema

# Alone, `minimum` constrains numbers and passes every other kind.
assert compile_schema({"minimum": 3}).is_valid("a")
assert not compile_schema({"type": "integer", "minimum": 3}).is_valid("a")
```

## One number, every spelling

JSON compares numbers by value: `1` and `1.0` are one number, and `true` is not `1`. Every set
here holds every spelling of the JSON values it admits, so `integer` admits a `float` that is a
whole number, and a constant admits each spelling of itself.

```python
from valgebra_jsonschema import compile_schema

one = compile_schema({"const": 1})
assert one.is_valid(1) and one.is_valid(1.0)
assert not one.is_valid(True)
assert compile_schema({"type": "integer"}).is_valid(2.0)
```

## What a keyword can become

```mermaid
flowchart TD
    keyword["a keyword of a schema object"] --> asserts{"does it assert?"}
    asserts -->|"no: an annotation, or<br/>outside the vocabularies"| nothing["nothing asserted; one outside<br/>the vocabularies is listed<br/>by ignored_keywords"]
    asserts -->|yes| reads{"what does valgebra<br/>spell it as?"}
    reads -->|"a set"| exact["exact: membership,<br/>and relations through it decided"]
    reads -->|"only a predicate"| opaque["opaque: membership exact,<br/>a relation looking inside it undecided;<br/>recorded in Compiler.opaque"]
    reads -->|"neither"| refused["refused: Unsupported names it;<br/>it is never skipped"]
```

`uniqueItems` needs equality across items, which no set of valgebra's spells, so it is a
predicate: a value's membership is exact, and a relation that must look inside it is undecided.
The predicate stands beside what a set does say, here that a list holding one value twice is
outside, and one longer than the values its items list. So an array of integers is refuted to
have distinct items, an array of distinct booleans is proved to hold two at most, and whether one
of distinct integers from 1 to 2 does, which takes counting the integers of a range, is undecided:

```python
from valgebra_jsonschema import compile_schema

unique = compile_schema({"type": "array", "items": {"type": "integer"}, "uniqueItems": True})
arrays = compile_schema({"type": "array", "items": {"type": "integer"}})
assert unique.is_valid([1, 2]) and not unique.is_valid([1, 1])
assert unique.relation_to(arrays) == "subset"
assert arrays.relation_to(unique) == "not_subset"

flags = compile_schema({"type": "array", "items": {"type": "boolean"}, "uniqueItems": True})
assert flags.relation_to(compile_schema({"maxItems": 2})) == "subset"

ranks = {"type": "array", "items": {"type": "integer", "minimum": 1, "maximum": 2}}
ranked = compile_schema({**ranks, "uniqueItems": True})
assert ranked.relation_to(compile_schema({"maxItems": 2})) == "undecided"
```

A keyword the specification's vocabularies do not hold, a vendor's `x-` extension, asserts
nothing, and a reference to a document the compiler does not hold is refused:

```python
from valgebra_jsonschema import Compiler, Unsupported, compile_schema, ignored_keywords

schema = {"type": "array", "uniqueItems": True, "x-vendor": 1}
compiler = Compiler(schema)
compiler.compile(schema)
assert compiler.opaque == {"uniqueItems"}
assert ignored_keywords(schema) == [("x-vendor", "/x-vendor")]

try:
    compile_schema({"$ref": "https://example.com/other.json"})
except Unsupported as refusal:
    assert "does not hold" in str(refusal)
```

[The inventory](conformance.md#the-inventory) lists what each keyword does, and
[opaque keywords](compiler.md#opaque-keywords) why each predicate is one.

## Three answers to an inclusion

| `relation_to` answers | meaning |
|---|---|
| `subset` | valgebra proves every value of the first set lies in the second |
| `not_subset` | valgebra proves a value of the first set lies outside the second |
| `undecided` | neither: a predicate it must look inside, or a gap in valgebra's decision |

`undecided` is never read as either of the others, so a caller relying on `subset` never relies
on a guess. Membership has no third answer: for every keyword the compiler accepts and every
JSON value, `is_valid` gives the verdict the specification gives, and
[the conformance page](conformance.md) holds how that is checked.

## A tool's two contracts

```mermaid
flowchart TD
    listing["an MCP tool listing"] --> read_tool["read_tool"]
    read_tool --> arguments["Tool.arguments:<br/>the inputSchema's set"]
    read_tool --> result["Tool.result:<br/>the outputSchema's set"]
    arguments --> call["a call checked<br/>before it is made"]
    result --> answer["a result checked<br/>as it returns"]
    arguments --> versions["two versions compared:<br/>the old arguments inside the new,<br/>the new result inside the old"]
    result --> versions
```

`read_tool` reads one entry of a tool listing into its two contracts. Which way a comparison
runs turns on who writes the value (Habib et al. 2021, §2.2): an old client's arguments must lie
inside what the new version takes, and the new version's results inside what the old one promised.
[Reading an MCP tool](mcp.md) has the example, and
[valgebra-planning](https://ppigazzini.github.io/valgebra-planning/) builds on the same sets to
prove a program of calls well-typed for every result the contracts admit.

## Where it sits

| a tool | answers |
|---|---|
| a validator, as the `jsonschema` package | one value's membership |
| a subschema checker (Habib et al. 2021, §3) | one schema's inclusion in another |
| valgebra-jsonschema | both, from one set, with valgebra's three answers to an inclusion |

Each answer is held to an oracle: the official JSON-Schema-Test-Suite for membership,
JSONSchemaBench's real-world schemas beside the `jsonschema` package, and the JSON Schema
containment test suite's labels for inclusion. [The results](results.md) hold every count with
the command that prints it.

## What it does not cover

- **No reference is fetched.** A `$ref` to a document neither the one compiled nor `documents`
  holds is refused.
- **`format` is an annotation**, as draft 2020-12 makes it; `assert_format=True` reads 17
  formats as assertions and refuses any other, and `assert_format` given names asserts those.
- **An opaque keyword costs relations.** Membership through it is exact; an inclusion that has
  to look inside it, past [what a set says of it](compiler.md#opaque-keywords), is undecided.
- **Values outside JSON.** A schema describes JSON values; a Python value `json.loads` never
  returns lies outside every one.

[The ledger of differences](conformance.md#differences-ledger) lists each place the compiler
reads a keyword apart from the specification, and why.
