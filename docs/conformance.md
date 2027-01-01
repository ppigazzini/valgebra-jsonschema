---
description: What the compiler promises against JSON Schema, how it is checked, and where a difference may live.
---

# Conformance

What the compiler promises against JSON Schema, how it is checked, and where a difference
is allowed to live.

## The contract

For every keyword `valgebra_jsonschema/schema.py` accepts and every JSON value, compiled membership
gives the verdict the specification gives. A keyword it cannot translate raises
`Unsupported`; it is never skipped. A difference not in the ledger below is a defect.

## The oracles

- **The specification**, as the official JSON-Schema-Test-Suite encodes it, vendored at
  commit `89e83a740146` with its MIT license: draft 2020-12 with the optional files on
  regular expressions and on large numbers, and drafts 2019-09, 07, 06 and 04 through `upgrade`.

  ```bash
  uv run python tools/suite.py --check docs/studies/json-schema-test-suite.json
  uv run python tools/suite.py --draft 2019-09 --check docs/studies/json-schema-test-suite-draft2019-09.json
  uv run python tools/suite.py --draft 7 --check docs/studies/json-schema-test-suite-draft7.json
  uv run python tools/suite.py --draft 6 --check docs/studies/json-schema-test-suite-draft6.json
  uv run python tools/suite.py --draft 4 --check docs/studies/json-schema-test-suite-draft4.json
  ```

- **Real-world schemas.** JSONSchemaBench's 9558, fetched at a pinned commit and never
  vendored, each checked on drawn and generic values against the `jsonschema` package's
  validator for its draft:

  ```bash
  uv run python tools/corpus.py --check docs/studies/jsonschemabench.json
  ```

- **Inclusions**, as the JSON Schema containment test suite labels them: pairs of
  schemas fetched at a pinned commit and never vendored, each labeled direction asked of
  valgebra. No proof may contradict a label, and a refutation that does is a wrong label
  the results page names:

  ```bash
  uv run python tools/containment.py --check docs/studies/containment.json
  ```

- **An ECMAScript engine**, Node's `RegExp`, for `pattern`. `tools/ecma.py --record` asks it
  whether each pattern the vendored suites name, and one written for each construct the
  translation reads, finds a match in each of the texts drawn for it, and writes the texts and
  answers; `tests/test_ecma.py` holds the compiler to every answer and to the patterns it
  refuses, with no Node needed. With Node and the corpus at hand, `tools/ecma.py --corpus` asks
  the same of the corpus's 2471 patterns, and the compiler reads none of them otherwise:

  ```bash
  uv run python tools/ecma.py --corpus
  ```

- **The `jsonschema` package**, pinned in the development group, as a second
  implementation: `tests/test_properties.py` compares membership on 400 random schemas
  and 25 random values each, over the keywords whose meaning the two share exactly, and holds
  each keyword `Compiler.keywords_failed` names, on 600 random schemas of several keywords, to a
  location the package reports.

Where the specification and the package disagree, the specification wins, and the disagreement
is a ledger entry against the package.

## The inventory

Every keyword of the draft 2020-12 vocabularies is in exactly one class, and
`tests/test_boundaries.py` holds this table against the code in both directions.

| class | keywords |
|---|---|
| translated exactly | `type`, `enum`, `const`, `maximum`, `exclusiveMaximum`, `minimum`, `exclusiveMinimum`, a `multipleOf` in integers or halves up to 2^53, `minLength`, `maxLength`, `pattern`, `prefixItems`, `items`, `contains`, `minItems`, `maxItems`, `properties`, `required`, `additionalProperties`, `minProperties`, `maxProperties`, `patternProperties`, `propertyNames`, `dependentRequired`, `dependentSchemas`, `dependencies`, `allOf`, `anyOf`, `oneOf`, `not`, `if`, `then`, `else`, `$ref`, `$id`, `$anchor`, `$dynamicAnchor`, `$dynamicRef`, `unevaluatedProperties`, `unevaluatedItems` |
| translated as an opaque predicate | `uniqueItems`, `minContains` past one, `maxContains` past zero, a `multipleOf` of any other fraction or past 2^53, `patternProperties` in a schema past valgebra's limit, a `propertyNames` reading more than words that is neither a boolean schema nor a list of names, nor a reference to one, and `oneOf` and a `$ref` to a definition that does not reach itself in a schema past valgebra's limit with keys read by predicate too |
| annotations | `title`, `description`, `default`, `examples`, `deprecated`, `readOnly`, `writeOnly`, `format`, `contentEncoding`, `contentMediaType`, `contentSchema`, `$schema`, `$vocabulary`, `$comment`, `$defs`, `definitions` |
| refused | `$recursiveRef`, `$recursiveAnchor`: in a draft 2020-12 document, and an annotation in a draft 2020-12 schema inside an older one |

`$ref` resolves against the base URI it sits under, as draft 2020-12's section 8.2 states: `$id`
sets the base of its resource, and the reference names a resource of the document by its URI,
then a schema in it by a JSON pointer or by an `$anchor`. One inside a `contentSchema` is named so
too: the keyword applies its value to nothing, and that value is a schema (validation vocabulary,
section 8.5), as section 9.4.2 asks of what a reference names. That section leaves open what a JSON
pointer reads below a keyword no vocabulary defines. Here the object it finds is a schema, in the draft of
the schema object around that keyword or in the one it declares itself, as in python-jsonschema, and as in
jsonschema-rs, which reads the first alone. A document the caller supplies in
`compile_schema(schema, documents={uri: document})` is a resource at its URI, read in its own
dialect, or in the compiled document's where it declares none. The compiled document names
its own URI, and a document supplied at that URI is not read. A URI two schema objects of one
document claim, and an anchor two of one resource set, name neither: a reference to one is
refused, and a document that names neither compiles. Of two documents, the one supplied at a
URI names it, then an embedded `$id` of the document supplied last. A reference to any other
document is refused and never fetched. An older draft's `$id` fragment that is a plain name is the
`$anchor` it names, and any other names nothing: draft-07's core, section 8.2.3, leaves its effect
undefined. `$dynamicRef` reads the dynamic scope across every document, as draft 2020-12's sections 7.1
and 8.2.3.2 state it, and a draft 2019-09 `$recursiveRef: "#"` is the `$dynamicRef: "#"` that reads
the dynamic anchor with no name `upgrade` writes for `$recursiveAnchor: true` on a resource's
root, the correspondence the draft 2020-12 release notes give.

A schema inside a document that declares one of the five drafts in a `$schema` is read in that draft,
where a keyword applies it and where a reference names it: draft 2020-12's section 9.3.2 lets an
embedded resource declare a dialect of its own. That draft has a `$schema` stand on the root of a
resource alone (section 8.1.1), draft 2019-09 leaves a second dialect to the implementation (its
section 8.1.1), and draft-07 has the keyword at the root of the document alone (its section 7). Here a
`$schema` names the draft of the schema object holding it in all of those places, beside an `$id` or
none, as section 9.3.2 has it name a resource's and as python-jsonschema and jsonschema-rs read it. A
draft-04 schema inside a document of a later draft is the resource its `$id` identifies (section
9.3.1), as in every other, and its `id` names nothing. An `$id` or an `$anchor` below a keyword its
draft does not define names nothing either, since a subschema is known by a keyword that takes one
(section 9.4.2), and python-jsonschema refuses a reference to it too. A schema declaring another dialect
is read in the draft around it, as both packages read it, but in a draft 2020-12 document, where an
embedded resource declaring one is refused where it is read: section 8.1.2.1 leaves a meta-schema not
recognized to the implementation.

A keyword outside the vocabularies is an annotation, as draft 2020-12 says to treat it,
and `ignored_keywords` lists it: `x-label` or OpenAPI's `nullable` assert nothing. A keyword
a caller registers, `keywords={name: Keyword(kind, holds)}`, asserts instead, the explicit
agreement section 6.5 asks before one is supported, and a document naming its own meta-schema,
supplied among `documents`, is read through that meta-schema's `$vocabulary`: a vocabulary
outside draft 2020-12's is read through the keywords registered for it, an unregistered required
one is refused as section 8.1.2 asks, and an optional one's keywords stay annotations
([registered keywords](compiler.md#registered-keywords)).

Two keywords of draft-07 are read in a 2020-12 schema, which many a schema declaring no draft
holds. `dependencies` is no vocabulary's, and the draft's meta-schema defines it "in order to
prevent incompatible extensions", naming the two keywords it was split into, so it asserts what
they do, and the suite's `optional/dependencies-compatibility` file holds the reading.
`additionalItems` constrained the items past an `items` array, which 2020-12 writes
`prefixItems`, and beside an `items` of one schema, or none, every draft ignores it, so there it
is an annotation. Beside `prefixItems` it is refused: its author meant the items past the prefix,
and ignoring it would admit values they meant to refuse.

A `pattern` is read by translating it into valgebra's dialect, and one the translation cannot
write refuses its schema, 5 of JSONSchemaBench's 9558: a lookaround past the pattern's start, a
backreference, a group that sets flags, `(?i:...)`, a group named by no ASCII identifier, and the
property `Changes_When_NFKC_Casefolded`. The refusal says that this package does not read the
construct, and of one invalid under `u` that ECMA-262 refuses it. A second engine reading ECMA-262
for those alone, as a predicate, would split this package's reading of a pattern in two, the translation's and the engine's, whose
agreement nothing tests past the patterns it takes, and would make a package of Python over
valgebra carry a native dependency for them. Refusing a schema it cannot evaluate is what the
specification's next release requires.

## Differences ledger

| what | the specification | `jsonschema` 4.26.0 | this package | why |
|---|---|---|---|---|
| `pattern` classes `\d`, `\w`, `\s`, `.`, boundaries `\b`, `\B` | ECMA-262: ASCII digits and word characters, ECMA-262 white space, any character but four line terminators, boundaries of ASCII word characters | Python's `re`: Unicode classes | ECMA-262 | the specification; on `optional/ecmascript-regex` `jsonschema` passes 42 of 74, this package 74 of 74 (`tools/suite.py --reference`) |
| a property escape, `\p{Alphabetic}`, on a character whose property a release of Unicode moves | the latest Unicode | none is read | Unicode 16.0, which valgebra's engine holds | the engine's tables: beside Unicode 17.0, `\p{Extended_Pictographic}` parts on 672 of the characters both assign, `\p{Diacritic}` on 39, and any other binary property on two at most |
| `$` before a final newline | no match | match | no match | the specification |
| an escape of punctuation ECMA-262 leaves undefined under the `u` flag (`\:`, `\-` outside a class), a lone `]` or `}`, a `{` that opens no count | a pattern with one is not valid under `u`; Annex B reads the character | the character | the character, the rest of the pattern as under `u`; `{,` is refused | every dialect reads the character: Annex B, Python's `re` and valgebra's engine, but for `{,`, which `re` reads as a count from zero, so a pattern holding one may mean either; Annex B reads the rest of such a pattern by UTF-16 code units, where `u` reads code points. 34 of the corpus's 2471 patterns hold one; any other construct invalid under `u` is refused |
| fractional `multipleOf` | the decimal numbers written | binary floats: `0.0075` is not a multiple of `0.0001` | exact rationals: a value's shortest decimal, an integral value its integer | the specification; an integral value read as its integer agrees with an integral step's reading, as it must, since a multiple of 3 is one of 1.5 |
| a number written with a fraction or an exponent: a bound, a constant | the decimal number written | the double `json.loads` returns | the double `json.loads` returns | the universe is what `json.loads` returns: `{"maximum": 1e23}` refuses `10**23`, since `1e23` parses to 99999999999999991611392 |
| NaN, which `json.loads` returns for the token `NaN` | no JSON value: RFC 8259 §6 permits no NaN | a number | a value of no schema | the specification: a relation is about JSON values, and a NaN outside every bound would refute `{"type": "number"}` below `{"anyOf": [{"maximum": 10}, {"minimum": 5}]}`, which every number satisfies |
| a string holding a lone surrogate, which `json.loads` returns for `"\udc00"` | a pattern searches its code units | Python's `re` searches its code points | no pattern matches it, and a property name holding one is refused | valgebra's engine reads Unicode text, and such a string is none; RFC 8259 calls its behavior unpredictable |
| `integer` in a draft-04 schema | a number written without a fraction or an exponent: `1.0` and `1e300` are none | the same | an integral number, as draft 2020-12 reads `integer`: `1.0` and `1e300` are integers | draft-04's `integer` is a property of a number's spelling, while its own equality makes `1` and `1.0` one value, so it is no set of JSON values; every leaf here holds every spelling of one value, which is what a relation between two sets reads, and the reading by value is the one later drafts give `integer` |
| integral constants above 2**53 | one number each | one number each | one number each, its float spelling only when the float is the same number | `9007199254740993` and `9007199254740992.0` are two numbers |
| `format: hostname` under `assert_format`, on an `xn--` label | the label is an IDNA A-label, so its Punycode and what it decodes to are read | not read | the label as it is spelled: 23 of the suite's 66 cases, each of them invalid and admitted | reading a label takes IDNA2008's tables, a package of their own and no dependency here |
| `format: int64`, `uint64` under `assert_format`, on a string | an integer written in a string, as the OpenAPI Format Registry lets a 64-bit one be | not read | any string | a string's integer is the caller's to parse, and no set of strings here compares two by value |
| a value nested past valgebra's walk | a JSON value at any depth | admitted: 300 nested lists under `true` are | refused by every schema: under `true` and `{}`, 127 lists around a number are admitted and 128 refused, `is_valid` answering `False` and `validate` raising `recursion_limit`; a `not` takes a level, so under one 126 are admitted; a part of a value a keyword counts or compares by a function (`maxContains`, a `oneOf`) is as deep alone, and where it is refused for its depth the whole value is | valgebra's walk holds itself within a bound of its own so a value cannot exhaust the stack ([its limits page](https://ppigazzini.github.io/valgebra/guides/limits/)); a schema here admits no deeper value |
| `dependencies` in a 2020-12 or 2019-09 schema | no vocabulary's; the meta-schema defines it as the two keywords it was split into | an annotation: 14 of the 36 cases of `optional/dependencies-compatibility` fail | as `dependentRequired` and `dependentSchemas` | see the inventory |
| `additionalItems` beside `prefixItems`, in a draft 2020-12 document | not a keyword: an annotation | an annotation | refused | see the inventory |
| a document supplied at the compiled document's own URI | no URI identifies two schemas, and a validator SHOULD raise an error where two claim one (section 9.1.2) | the compiled document: `referencing` registers the root at its `$id` over the registry's resource | the compiled document; the supplied one is not read | section 9.1.1 makes the root's `$id` its canonical URI, and a registry a caller passes may hold the compiled document; JSONSchemaBench's CloudFormation schema declares the draft-04 meta-schema's URI as its `$id`, the corpus study supplies that meta-schema, and the schema's 9092 references name its own definitions |
| a URI two schema objects of one document claim, or an anchor two of one resource set | no URI identifies two schemas, and a validator SHOULD raise an error where two claim one (section 9.1.2); two anchors of one name are undefined, and an implementation MAY raise one (section 8.2.2) | one of the two: the first written of two siblings, and of two under different keywords, one that changes with Python's string hashing (`PYTHONHASHSEED`) | neither: a `$ref` or `$dynamicRef` naming it is refused | the error the specification asks for, raised where a reference meets the ambiguity: 15 JSONSchemaBench documents hold such a URI, none names it, and each compiles; the formal semantics reads a URI as naming one schema (Attouche et al. 2024, §3.1) |
| a draft 2019-09 `unevaluatedItems` beside a `contains`, or around one in place | applied to every item no `items` or `additionalItems` evaluates (section 9.3.1.3) | not to the ones the `contains` finds, as in draft 2020-12: `[1]` is in `{"contains": {"type": "integer"}, "unevaluatedItems": false}` | as the specification: no list is | draft 2020-12 is the first whose `contains` evaluates items (section 11.2) |
| a `$ref` by a JSON Pointer to a schema under one that declares another draft | each embedded resource is read in the dialect it declares (section 9.3.2) | in the draft of the schema holding the reference: a draft-07 document's `$ref` to `#/definitions/r/definitions/x` reads `{"prefixItems": [{"type": "integer"}]}` as draft-07 does, which admits `["a"]`, where `r` declares draft 2020-12 | in the draft `r` declares, which refuses it | the text reads one schema one way wherever it is named from, as jsonschema-rs does |
| a draft 2020-12 `unevaluatedItems` around a schema of an older draft that writes a keyword of a later one | the inner schema is read in the dialect it declares (section 9.3.2), where the keyword is unknown | the items the keyword would evaluate in draft 2020-12 are evaluated: a draft-07 schema holding `{"unevaluatedItems": {}}` under the `allOf` of `{"unevaluatedItems": {"const": 1}}` leaves it no item, and `["a"]` is admitted | none are, and `["a"]` is refused | a keyword is read in one draft for what it asserts and for what it evaluates; jsonschema-rs reads the example as python-jsonschema does |
| a draft 2019-09 `$recursiveRef` whose dynamic scope enters a resource without `$recursiveAnchor` between two with it | the outermost schema in the scope setting it (section 8.2.4.2.2) | the outermost of the resources setting it entered since the last one without it | the outermost schema in the scope setting it | the specification, and the draft 2020-12 release notes, whose `$dynamicRef` works the same way |
| a draft 2019-09 `unevaluatedProperties` beside an `additionalProperties` that is a schema | not applied to a property `additionalProperties` evaluates (section 9.3.2.4) | applied: `{"additionalProperties": {"type": "integer"}, "unevaluatedProperties": false}` refuses `{"b": 1}` | not applied, and `{"b": 1}` is admitted | the specification, and draft 2020-12's reading (section 11.3), which `jsonschema` takes there |
| a draft 2019-09 `$recursiveRef` in a resource that stands under `not` | `#` is the resource around it | the document's root, the resource under `not` left unread | the resource | the specification: `{"properties": {"k": {"not": {"$id": "i", "required": ["a"], "properties": {"a": {"anyOf": [{"type": "integer"}, {"$recursiveRef": "#"}]}}}}}}` admits `{"k": {"a": {}}}`, since `{}` is no integer and holds no `a` |

## The valgebra boundary

`valgebra_jsonschema/_valgebra.py` is the only module that imports valgebra, and the derived forms
the compiler needs — the conditional, key presence, exactly-one-of, a keyword's scope, a
fixed-length list, the callback path — are written there once, as the recipes of
valgebra's documentation. `tests/test_boundaries.py` fails if any other module imports valgebra.
