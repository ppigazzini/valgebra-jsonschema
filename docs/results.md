---
description: Every measured count, with the command that prints it.
---

# Results

Every number below is printed by a committed command and recorded as counts in
`docs/studies/`; each tool's `--check` reruns it.

## The compiler

```bash
uv run python tools/suite.py --check docs/studies/json-schema-test-suite.json
uv run python tools/suite.py --draft 2019-09 --check docs/studies/json-schema-test-suite-draft2019-09.json
uv run python tools/suite.py --draft 7 --check docs/studies/json-schema-test-suite-draft7.json
uv run python tools/suite.py --draft 6 --check docs/studies/json-schema-test-suite-draft6.json
uv run python tools/suite.py --draft 4 --check docs/studies/json-schema-test-suite-draft4.json
```

Draft 2020-12, with the four optional files on regular expressions and large numbers and the one
on `dependencies`: 1429 of the 1429 cases run pass; 5 are skipped, each naming a custom meta-schema as its dialect.
Through `upgrade`: draft 2019-09, 1256 of the 1256 cases run pass, 5 skipped, the same five;
draft-07, 929 of the 929 cases run pass, 0 skipped; draft-06, 841 of the 841 cases run pass, 0 skipped;
draft-04, 618 of the 618 cases run pass, 0 skipped. A case's remote documents
are the suite's `remotes/`, vendored, and the drafts' meta-schemas from the
`jsonschema-specifications` package, passed as `documents`. See
[what the compiler page measures](compiler.md#measured).

## `format`, on request

```bash
uv run python tools/suite.py --draft format --check docs/studies/json-schema-test-suite-format.json
```

The 16 formats over strings `assert_format` reads, on the suite's `optional/format` files: 711 of
the 734 cases pass. The suite holds no case of an integer format, and `tests/test_formats.py` holds
each to its range. Each of the 23 that do not is a hostname, an `xn--` label the suite refuses for what it
decodes to, which the ledger records.

## Real-world schemas

```bash
uv run python tools/corpus.py --check docs/studies/jsonschemabench.json
```

The compiler on JSONSchemaBench (Geng et al. 2025, MIT), fetched at commit `9a94995b9279`
into `results/` and never vendored: 9558 schemas from GitHub, the JSON Schema Store,
Kubernetes, Snowplow, the Washington Post and function-calling data, in drafts 2020-12,
2019-09, 07, 06 and 04. Each compiled schema is checked on the values drawn from it and the
generic values `tools/corpus.py` lists, against the `jsonschema` package's validator for its
draft.

| subset | schemas | compiled | refused | crashed | timed out | values | disagreed |
|---|---:|---:|---:|---:|---:|---:|---:|
| Github_easy | 1943 | 1943 | 0 | 0 | 0 | 86646 | 2 |
| Github_hard | 1240 | 1239 | 1 | 0 | 0 | 52195 | 0 |
| Github_medium | 1976 | 1976 | 0 | 0 | 0 | 88303 | 0 |
| Github_trivial | 444 | 444 | 0 | 0 | 0 | 17806 | 10 |
| Github_ultra | 164 | 164 | 0 | 0 | 0 | 6507 | 0 |
| Glaiveai2K | 1707 | 1707 | 0 | 0 | 0 | 81060 | 0 |
| JsonSchemaStore | 492 | 487 | 5 | 0 | 0 | 20064 | 1 |
| Kubernetes | 1064 | 1064 | 0 | 0 | 0 | 44504 | 0 |
| Snowplow | 403 | 403 | 0 | 0 | 0 | 18666 | 0 |
| WashingtonPost | 125 | 125 | 0 | 0 | 0 | 5373 | 0 |
| all | 9558 | 9552 | 6 | 0 | 0 | 421124 | 13 |

- 9552 of the 9558 schemas compile, none crashes, none times out. Of the 6 refused, 5 hold a
  pattern outside valgebra's regex dialect, 4 of them a lookahead past the pattern's start and 1 a
  backreference, and 1 a reference cycle under no constructor, which denotes no set. A schema may name a draft's meta-schema, which both the
  compiler and the `jsonschema` package read from the `jsonschema-specifications` package.
- Membership differs from the package's on 13 of the 421124 values, each a reading the
  ledger records: 11 are an integral float, `1e300` or `-0.0`, under a draft-04
  `integer`, and 2 are `"\n"` under a pattern ending in `$`, which Python's `re` matches
  before a final newline.
- The 12 schemas past valgebra's node limit compile with each `oneOf` read as its union met
  with a count of the branches that hold, and each reference to a definition that does not
  reach itself checked through the definition's own set, each within the time the study
  allows a schema, `TIMEOUT` in `tools/corpus.py`: the `timed out` column is 0 in every
  subset.

## Inclusions against the containment test suite

```bash
uv run python tools/containment.py --check docs/studies/containment.json
```

The JSON Schema containment test suite (Attouche et al. 2021, MIT), fetched at commit
`446fb41c527c` into `results/` and never vendored: pairs of schemas generated from the
JSON-Schema-Test-Suite, each labeling whether the first is a subset of the second, the
converse, or both. A labeled direction is a question, asked of valgebra with
`relation_to`, or, where the first schema spells its values out (`constants`), of each
value's membership in the second; the older drafts are read through `upgrade`, and the only optional files read are
the four the suite study runs.

| draft | questions | refused | proven | refuted | undecided | proven against the label | refuted against the label |
|---|---:|---:|---:|---:|---:|---:|---:|
| 2020-12 | 3645 | 8 | 2555 | 1082 | 0 | 4 | 20 |
| 7 | 2788 | 12 | 1934 | 842 | 0 | 1 | 7 |
| 6 | 2524 | 12 | 1744 | 768 | 0 | 1 | 7 |
| 4 | 1933 | 4 | 966 | 963 | 0 | 0 | 365 |

- A proof stands against a label only where the label is wrong, as a refutation does: 7199
  proofs of the 10890 questions, 6 against one. Two kinds of wrong label lie in a proof's
  direction. In `nonvalid/ref.json` the generator writes a `not` around the properties of the
  suite's tree of nodes and labels the tree it lists outside, where the `jsonschema` package
  admits it, and the tree's membership proves it inside: 3 proofs, one per draft but 04. In
  draft 2020-12's `nonvalid/dynamicRef.json` it labels `["foo", "bar"]` outside two schemas
  the official suite's own `dynamicRef.json` holds it valid in: 2 proofs. There too it puts
  the `$ref` of the suite's relative dynamic reference under a `not`, which the reference
  reaches again through the dynamic scope, and labels the object the suite holds valid
  outside it, where the `jsonschema` package admits it: 1 proof. A proof against a label in
  any other category fails `tests/test_docs.py`.
- Each of the 399 refutations against a label is a wrong label, and the `jsonschema`
  package's validator for the draft admits the witness to one side and refuses it from the
  other. In every draft the generator writes two kinds. In `universal/items.json`,
  `universal/ref.json` and, in draft 2020-12, `universal/unevaluatedItems.json`,
  `universal/unevaluatedProperties.json` and `universal/dynamicRef.json` it leaves keywords
  outside the `not` it writes,
  such as `type` and `items: false`, or `type` and `required`, so the schema it labels
  universal leaves out a value: `1`, `{}`, `1.5` or `{"prop1": 1}`. In `unsatisfiable/ref.json` and
  `unsatisfiable/id.json`, and in draft 2020-12's `unsatisfiable/anchor.json`, it renames a
  `$ref`, an `$id` or an `$anchor` inside an `enum` or `const` value as well as in the
  schema, so the two copies differ and the schema it labels empty holds the value it
  lists, such as `{"$ref": "#/allOf/0/$defs/a_string"}`; in `universal/ref.json`,
  `universal/id.json` and draft 2020-12's `universal/anchor.json` the same renaming leaves
  the value its `not` lists outside the schema it labels universal, such as
  `{"$ref": "#/anyOf/1/$defs/a_string"}`. In draft 2020-12's
  `unsatisfiable/dynamicRef.json` it renames a copy and writes no `not`, so the meet it
  labels empty holds `[]`; in the same file it meets the suite's relative dynamic reference
  with a renamed copy whose `not` wraps the copy's `extended`, which the copy's own
  `$dynamicAnchor` reaches again, and labels the meet empty, where it holds
  `{"bar": {"baz": {}}}`. In `unsatisfiable/ref.json` it meets the suite's tree of
  nodes with a renamed copy whose `not` wraps the copy's properties, and labels the meet empty,
  where it holds `{"meta": "a", "nodes": [{"value": 1, "subtree": {"meta": "a", "nodes": []}}]}`:
  the inner tree's empty `nodes` is a list of the copy's nodes, so that tree is outside the copy,
  the node holding it outside the copy's nodes, and the outer tree inside it: 1 refutation per
  draft. In draft-04, 358 more pairs put `const`, which draft-06 added, in a draft-04
  schema: the draft reads it as an annotation, so the first schema admits every value.
- A question is refused where the compiler refuses a schema of its pair, as
  [the inventory](conformance.md#the-inventory) lists; an undecided one is kept and counted.

## Inclusions between real schemas and their edits

```bash
uv run python tools/edits.py --check docs/studies/edits.json
```

Every sixth schema of the corpus above, edited once at one place: an optional property added, a
requirement dropped, a string added to an `enum`, a `maxLength` or a `maximum` raised by one,
`uniqueItems` asked of an array. Each edit asks whether the old schema lies inside the new and
whether the new lies inside the old, what a release gate asks of a change. Every schema of the corpus holding a `format` read by
[a function](compiler.md#format-on-request) is asked the same with its formats asserted, and with
that format dropped, or changed into another of the ten, at one place. The same questions go to a
second decision procedure, the `jsonschema-rs` package 0.67.0, as a check on each answer.

| edit | questions | proven | refuted | undecided | second decided | second alone | contradicted |
|---|---:|---:|---:|---:|---:|---:|---:|
| property added | 2872 | 1435 | 1437 | 0 | 2842 | 0 | 0 |
| requirement dropped | 2132 | 1068 | 1063 | 1 | 2120 | 0 | 0 |
| enum widened | 898 | 456 | 442 | 0 | 894 | 0 | 0 |
| maxLength raised | 256 | 131 | 125 | 0 | 190 | 0 | 0 |
| maximum raised | 160 | 83 | 77 | 0 | 160 | 0 | 0 |
| uniqueItems added | 1110 | 558 | 548 | 4 | 1096 | 3 | 0 |
| one of these, formats asserted | 3648 | 1827 | 1818 | 3 | 3505 | 0 | 0 |
| format dropped | 1132 | 567 | 565 | 0 | 1109 | 0 | 0 |
| format changed | 1132 | 127 | 1003 | 2 | 972 | 1 | 0 |
| all | 13340 | 6252 | 7078 | 10 | 12888 | 4 | 0 |

- The two contradict each other on none of the questions both decide. A study holding a
  contradiction is refused when it is read and when it is written.
- `second alone` counts what the second decides and valgebra leaves undecided. It is the list of
  what a later release should decide, and a change that raises it fails the check.
- Three of the questions left under `uniqueItems added` are of items that are a `oneOf` of objects
  sharing the [value read off the text](compiler.md#the-first-value-of-a-schema), which the `oneOf`
  then refuses.
- The second is not asked about one schema, whose edits take it over three minutes.
