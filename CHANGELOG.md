# Changelog

All notable changes to valgebra-jsonschema are recorded here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project follows
[Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.0.23] - 2027-01-01

A release that admits no value under a count, a `oneOf` or a `not` for a part its walk stopped on, tells
where a refused schema stands, locates a tag no branch of a union lists at the union, and writes a
`prefixItems` that no shorter array meets as one list. Each count below is of instructions, read on
CPython 3.15 beside 0.0.22, both on valgebra 0.0.46.

- 330 schemas of JSONSchemaBench compile in 0.1% more, and importing the package takes as many.
- Three things take more, each for an answer 0.0.22 does not give: a check that asks whether a refused
  part was told, 6% to 16% more under a count, a `propertyNames` or a `$ref` read by a function and as
  much as 48% where the parts are objects; a refused compile, which finds the schema refused; and the
  location of a failure on a tag. Their entries say how much.

### Security

- A count, a `oneOf` and a `not` admit no value that one of their parts stops on. valgebra's walk stops
  on a value nested past its bound and where a registered keyword raises, and refuses it under a schema
  and under its `not` alike. In 0.0.22 and before, `maxContains` past zero, `minContains` past one, and a
  `oneOf`, a `propertyNames`, a `patternProperties` or a `$ref` read by a function take that refusal for
  "outside", which under a greatest count or a `not` admits the value: with a `maxContains` of 1 over a
  `contains` that names a recursive definition, a list of two objects the definition holds is admitted
  where each is nested 95 to 125 levels. The value is the caller's. A check under
  `maxContains` asks each refused item twice, 15% more instructions on 300 numbers and 48% on 20
  objects, and a `oneOf` read by a function 43% more of a value two branches hold. Where one branch
  holds it that check takes 11% to 17% fewer, and one of `patternProperties` 36% fewer.

### Added

- `Unsupported.location` is where the schema object a refusal is of stands: a JSON Pointer from the root
  of the document compiled, or the URI of a supplied one, a `#` and the pointer there. Finding it takes
  3% to 17% more instructions of a refused compile of twelve properties, and none of one that compiles.

### Fixed

- `Compiler.located`, `failures` and `keywords_failed` name the `unevaluatedProperties` or the
  `unevaluatedItems` of `false` that refuses a key or an item no schema around it reads, whatever else
  the value fails. In 0.0.22 they name it where the value fails nothing else: of `{"a": "s", "x": 2}`,
  with an integer `a` and an `x` no schema reads, the failure at `x` gains no `keyword`.
- `closed` gives a schema that compiles where a relative `$ref` names a supplied document, and where the
  schema is closed already. In 0.0.22 `{"properties": {"pose": {"$ref": "pose.json"}}}` read closed is
  refused, `$ref 'pose.json' names a document this one does not hold`, since the closing holds it under
  an absolute URI the reference is resolved against. So is a tree closed twice, whose two closings claim
  one URI.
- Compiling a `oneOf` asks valgebra at most four questions it leaves undecided, over the whole document,
  and none of two branches that hold a value one of them lists. In 0.0.22 each pair of branches that
  differs is asked of, for up to a second: sixteen properties, each a `oneOf` of an `enum` beside a
  `minItems` and a `uniqueItems`, compile in 4.6 s, and in 2 ms here, and sixteen that list no value in
  7.7 s, and in 1.8 s here. The set is the same. A document that asks a question compiles in 0.1% to
  2% more instructions.

### Changed

- A failure names a `$ref` read by a function, `expected a passing $ref, got 1`, as it names every other
  keyword read by one. In 0.0.22 it says `expected a passing Validator.is_valid, got 1`.
- A `prefixItems` beside a `minItems` no shorter array meets is one list, and no union with the arrays
  `minItems` refuses. Relating two tuples of 3 numbers, or of 7, takes 76% to 85% fewer instructions than
  in 0.0.22, and compiling one 28% to 41% fewer. A check takes 9% to 13% fewer, and 23% fewer where an
  item is refused. An array too short is told once, by its length, with the code `list_length`:
  `expected list of length at least 3, got [1]`. In 0.0.22 its code is `too_short`, and an item the
  prefix refuses is told beside it.
- `Compiler.located` and `failures` locate a tag no branch of a union lists at the union. Of
  `{"on": "x"}`, refused by a `oneOf` of two records whose `on` is `"server"` and `"device"`, the
  `keywordLocation` is `/oneOf`, where in 0.0.22 it is `/oneOf/0/properties/on/const`, whose object asks
  for `"server"` alone. Telling such a failure takes 2% to 4% more instructions, one of a
  `oneOf` read by a function 5% to 8%, and one of a union no tag tells 2% to 3% fewer.
  `admitted` answers `None` for an `anyOf` of several objects, and in 0.0.22 `an object` for each.
- `closed` gives a schema with an `unevaluatedProperties` of its own as it is, since that keyword
  evaluates every key, and writes no closing around one whose references name parts of it or other
  documents. On an object of one key the two closed compile in 53% and 29% fewer instructions than in
  0.0.22.

## [0.0.22] - 2026-12-29

A release that closes a root its own references read, checks and explains a recursive value in time
linear in its depth, names the failure a union, an `if` or a repeated item is refused by, and reads the
binary properties of ECMA-262. Each count below is of instructions, read on CPython 3.15 beside 0.0.21,
each release on the valgebra it asks for.

- 330 schemas of JSONSchemaBench compile in 737 million, and 748 on 0.0.21. Importing the package takes
  79.9 million beside valgebra's own import, and 80.3.
- `closed` takes more, since it reads every reference of the document, which 0.0.21 does not: 18,300 on a
  schema of two properties, and 3,400 on 0.0.21, and 393,000 on 96 strings in twelve definitions, which
  compile in 2.7 million. The two closed schemas compile in 3% and 11% more.

### Security

- `closed` admits no value its schema refuses. A `$ref` to the root reads the published root, where in
  0.0.21 it reads the closed one, so an object told by being outside the root is told from less. For
  `{"type": "object", "properties": {"next": {"not": {"$ref": "#"}}}}` the closed schema admits
  `{"next": {"other": 1}}` in 0.0.21, which the published one refuses, and is `not_subset` of it; so under
  a `oneOf` and an `if`. Through any other keyword the closed schema refuses a node with a key of its
  own, as a tree's, and keeps it here.
- `Compiler.located` and `Compiler.keywords_failed` read each schema object once for a value. In 0.0.21
  they read every branch of a union at each level of a recursion, so the work multiplies by the number
  of branches at each level of the value: a failure six levels into a tree of three kinds of node takes
  163 million instructions and one twelve levels deep 23 seconds, where here they take 3.5 and 9.1
  million instructions. The value is the caller's, and a schema of a few lines suffices.
- A schema that applies itself to one instance through a `$dynamicRef` is refused, as one through a
  `$ref` is. In 0.0.21 a root of `{"$dynamicAnchor": "n", "$ref": "b"}` compiles where the resource
  `b` holds `{"$dynamicRef": "#n"}` and a `$defs` that sets the anchor too: a check of any value raises
  `RecursionError`, and under an `anyOf` one the check does not reach admits it.
- A check of a recursive value takes time linear in its depth where a keyword under the recursion is read
  by a function. In a tree whose nodes may be of two kinds, `{"multipleOf": 0.01}` at a leaf makes the
  check of a refused value double with each level on valgebra 0.0.45 and before: 16 levels take 20
  milliseconds and 18 take 90, where each takes 0.02 here. The value is the caller's.
- A negated class that holds `\W`, `\D` or `\S` leaves out the two characters beside the surrogates. On
  valgebra 0.0.45 and before `{"pattern": "^[^\\W]$"}`, a word character, admits U+D7FF and U+E000, and a
  `not` of it refuses them.
- A pattern with `\B` alone in one branch and text past ASCII in another finds each match. On valgebra
  0.0.45 and before `{"pattern": "\\B|é"}` refuses `"aéa"`, and a `not` of it admits it.

### Added

- `Compiler.failures(error, value)` returns the failures of a refusal, each as `located` returns it, and
  tells an `if` by the side it picks. valgebra reports the side nearer the value, which in 11,948 of
  23,260 refusals drawn is not the one picked: for `{"mode": "slow", "speed": 0.8}` past a slow limit of
  0.5 it says that `mode` is not `"fast"`, and `failures` that `speed` is past the `maximum` of `else`.
- A `pattern` holds the binary properties of ECMA-262, `\p{Alphabetic}`, `\p{White_Space}` and 50 more, by
  either name of each. They read as Node 26 reads them on every character that Unicode 16.0 and 17.0 both
  assign, but the ones 17.0 moved, which the conformance ledger counts.
- `Compiler.located` and `Compiler.failures` tell a repeated item: `expected a list that repeats no item, got
  ['a', 'b', 'a'], whose items 0 and 2 are equal`, with the two places in `repeated`. The code is
  `predicate_failed` whichever value repeats, and in 0.0.21 `unexpected_match` or `union_error` by the value.

### Fixed

- `Compiler.located` names a failure of a union in the branch it is of. In 0.0.21 it names the first
  branch that refuses the same value, so a walk past its bound of 1.5 is told the 0.3 of a turn. Of the
  failures of unions drawn with a tag it names 97% in their branch, and 66% in 0.0.21; with none, 87%
  and 70%. The rest are failures two branches share, which `failures` tells apart.
- The refusal of a schema that applies itself says so in the schema's terms, `$ref '#/$defs/x' reaches
  itself at one instance, with no property or item between`, where in 0.0.21 it names valgebra's set
  constructors.
- A failure of a keyword read by a function names the keyword, `a passing uniqueItems`, where in 0.0.21
  it names the function, as `a passing Compiler._registered.<locals>.<lambda>` for a registered keyword.
- `closed` keeps the keys the root's own `unevaluatedProperties` admits, as it keeps those of an
  `additionalProperties`. `{"unevaluatedProperties": {"type": "number"}}` read closed holds `{"a": 1}`,
  and `{}` alone among objects in 0.0.21.
- A keyword holding what no schema may is `Unsupported` in every function that reads it. In 0.0.21
  `{"unevaluatedProperties": false, "allOf": [{"properties": null}]}` raises `TypeError`, and the same
  keys in the other order `Unsupported`; `finite` and `renamed` raise a bare error for an `enum`, an
  `allOf` or a `properties` that is no list or object, so a caller that leaves out the tools it refuses
  loses the listing. `renamed` keeps a value it can read past, which `compile_schema` refuses of the
  result as it does of the schema.
- `$schema` names draft 2020-12 with an empty fragment, `https://json-schema.org/draft/2020-12/schema#`, as
  each older draft's does, where 0.0.21 raises `UnsupportedDialect` for it.
- A pattern this package does not read says so. In 0.0.21 a group that sets flags, `(?i:...)`, and the
  property `Changes_When_NFKC_Casefolded` are said to be what ECMA-262 refuses, and it reads both.
- `admitted` words a `type` list beside a bound: `{"type": ["number", "null"], "minimum": 0}` is `a number
  of at least 0`, `null`, and a `TypeError` in 0.0.21.
- An array of unique items compiles where the first of them holds many values: images of 64 by 64 by 32
  numbers, which 0.0.21 refuses as past valgebra's bound on a schema's size and 0.0.20 compiles. A first
  value of more than 256 values is not written out, and `[]` or `{}` stands for it, so an array of such
  images is `undecided` against the same array of unique ones. No answer about a value moves.

### Changed

- `upgrade(document)` reads the draft the document's `$schema` declares, and draft-07 where it holds none. In
  0.0.21 it reads draft-07 whatever the document declares: a draft 2019-09 `$ref` loses the keywords beside
  it, and a draft 2020-12 `prefixItems` is dropped.
- The least valgebra is 0.0.46, which walks a recursive value once and closes the two classes of pattern
  named under Security.
- `Compiler.evaluations(schema, keyword)` takes the keyword its cases are read for, `unevaluatedProperties`
  or `unevaluatedItems`, and returns the cases of that one. In 0.0.21 it takes the schema alone and
  returns the cases of both.
- `Compiler.located` and `Compiler.keywords_failed` name `minContains` or `maxContains` where the count
  is what refuses a list, at its own location, and `contains` where no item is in its subschema
  (draft 2020-12, validation, sections 6.4.4 and 6.4.5). In 0.0.21 all three are `contains`.
- `branches` splits a `type` list beside the keywords that read one kind, each kind beside its own: `{"type":
  ["array", "null"], "items": s}` is an array of `s`, or null (draft 2020-12, section 7.6.1). An `anyOf`
  beside a `format`, which may assert, is no union of its branches alone.
- `Compiler.located` and `Compiler.reworded` take fewer instructions. A failure among twelve tagged branches
  is named in 618,000 by a new compiler, where 0.0.21 takes 1,943,000, and in 75,000 by one that has named
  one, where it takes 354,000; a failure of an object of three keys in 7% fewer, and a refused `email` is
  worded in 6% fewer.
- `length` and `interval` read a schema in fewer instructions, a string of two bounds in 18% fewer and a
  range in 24%.
- An array of unique strings that asks for a length compiles in fewer instructions: of 20 characters or
  more in 2.2 million, and 11.3 on 0.0.21; of 100 or more in 0.7, and 185; and of 8 or more under
  `^[a-z]+-[0-9]+$` in 1.7, and 5.0. Unique grids of 64 by 64 numbers compile in 1.9 million, and 54.

## [0.0.21] - 2026-12-27

A release that decides most relations through a `format` a function reads, refutes an array inside the
same array of unique items, and compiles the schemas a document holds most for less. Each count below is
of instructions, read on CPython 3.15 beside 0.0.20, both on valgebra 0.0.45.

- 330 schemas of JSONSchemaBench compile in 800 million, and 872 on 0.0.20; with their formats asserted in
  806, and 861. Importing the package takes 226 million, and 217, most of the rise a collection of Python's
  that falls inside it.

### Added

- `Sampler` takes `assert_format`, as `compile_schema` does, and draws a `format` that asserts as one.
  Each of the sixteen formats of strings and the eight of integers is drawn on the first try, and beside
  a `pattern` a try is drawn from one of the two.

### Changed

- A relation through a `format` read by a function is decided by two patterns the function stands
  between, one whose every match is of the format and one that matches every string of it. Of 5,912
  questions one-step edits of the corpus's schemas ask with their formats asserted, 2 are left
  `undecided`, where 0.0.20 leaves 2,058. Each inclusion JSON Schema states between formats is proven:
  a `uri` is an `iri` and a `uri-reference`, and each of these an `iri-reference`. No answer about a
  value moves, and `Compiler.opaque` names the ten formats as before.
- A failure of one of the ten holds a pattern, and its code is `string_pattern_mismatch`, or
  `union_error` where the function alone refuses the text, where on 0.0.20 it is `predicate_failed`.
  `Compiler.reworded` words each as it does there, `a string of format 'uri'`, in 9,400 instructions,
  and 7,700 on 0.0.20, since the patterns are longer to read than the function's name.
- A valid `email` under a key is checked in 2,800 instructions, and 4,400 on 0.0.20: a string in the form
  most are written in is taken by a pattern, with no call of Python. A schema of one key that asserts one
  of the ten compiles in 5% to 10% more, `email` in 129,000 instructions and `uri` in 135,000, where
  0.0.20 takes 123,000.
- An array is refuted inside the same array of unique items by the first value its items' text says one
  may be, repeated: `"00"` under a `minLength` of 2, `"aa-0"` under `^[a-z]{2}-[0-9]+$`, an object of its
  required keys. Of 1,110 questions that asking `uniqueItems` of an array of the corpus poses, 4 are left
  `undecided`, where 0.0.20 leaves 251 and refutes a repeat of `0`, `""`, `[]` or `{}` alone. No answer
  about a value moves. A refused list that repeats this value alone fails with `unexpected_match`, as
  `["", ""]` does on 0.0.20, and `Compiler.located` names `uniqueItems` for it. What finds the
  value costs instructions: an array of unique objects of three required keys compiles in 255,000, and
  218,000 on 0.0.20; three strings under `items` of a string are checked in 6,600, and 5,900, a list of
  40 taking the same 600 more; and twelve strings under no `items` in 11,400, and 11,000. `uniqueItems`
  beside a `type` alone compiles in 79,000, and 87,000, and `sarif-2.1.0.json`, which holds 97 of them, in
  112 million, and 109.
- A schema object of one `type` beside its lengths, its order bounds, a `pattern`, `items` or the keywords
  of an object, a count of its items or keys among them, and an `enum` or a `const` of strings, compiles
  in fewer instructions: a tool of three parameters in 159,000, and 267,000 on 0.0.20. So does a `type`
  beside a keyword outside the vocabularies the document has held once: twenty strings under an `x-order`
  in 332,000, and 615,000.
- The least valgebra is 0.0.45, which decides more of what a schema compiles to here: of the 13,340
  questions one-step edits of the corpus ask, 7 are left `undecided`, and 10 on 0.0.44.
- `ignored_keywords` lists the same keywords in fewer instructions: those of `sarif-2.1.0.json` in 8.7
  million, and 13.5 on 0.0.20.

### Fixed

- `Sampler` proposes the empty string where a pattern draws it, as `^[a-z]*$` does one time in five. It
  put a random text in its place, which the pattern mostly refuses: 145 more values are drawn from the
  corpus.

## [0.0.20] - 2026-12-26

A release that reads seven more formats, `uri` among them, and names a failure's keyword in more cases
and for less. 0.0.1 to 0.0.19 admit under `format: email` an address RFC 5321 forbids, so asserting
`email` is a reason to upgrade. Each count below is of instructions, read on CPython 3.15 beside 0.0.19,
both on valgebra 0.0.44.

- A compile takes what it does on 0.0.19: 330 schemas of JSONSchemaBench 869 million, and 876 with their
  formats asserted. A process's first `email` or `ipv6` takes 1% more than importing the package and
  checking one takes there, for its pattern.

### Security

- `format: email` under `assert_format` refuses a quoted local part holding a control character or one
  outside ASCII, as `"\u0000"@example.com`: RFC 5321's section 4.1.2 lets a quoted string hold the
  printable ASCII characters and the space alone. 0.0.1 to 0.0.19 admit it.

### Added

- `assert_format` reads `uri`, `uri-reference`, `iri`, `iri-reference`, `uri-template`, `json-pointer`
  and `relative-json-pointer`, which 0.0.19 refuses: 24 formats in all, each by the grammar its
  specification gives. The two pointers are regular languages, so a relation through one is decided; the
  other five are functions `Compiler.opaque` names, as `email` is.
- `Compiler.reworded` names a `format` that asserts, `a string of format 'email'`, where valgebra's
  failure holds its pattern or its function's name.

### Changed

- `Compiler.located` takes 0.27 to 0.84 of what it does on 0.0.19, by the schema: it asks first the
  keywords the failure's code is of, and walks the schemas on the failure's path once. Four failures of
  a `filter` of two branches are named in 1,084,000 instructions on one compiler, and 2,220,000 there.
- `Compiler.reworded` looks for the schema's patterns only in a failure that names one: a wrong type
  beside sixteen patterns takes 2,200 instructions, and 33,700 on 0.0.19.
- `finite` reads each listed value once: an `enum` of 200 words takes 1.9 million instructions, and 50 on
  0.0.19.
- A `oneOf` of more than three strings whose patterns open with texts of their own compiles without
  asking valgebra of a pair: 32 branches in 2.2 million instructions, and 12.4 on 0.0.19. A `oneOf` of two
  formats over strings asks once a process whether they share one, and takes 0.23 of what it does there at best.
- A check of an `email`, `hostname`, `ipv6`, `time` or `date-time` takes 0.11 to 0.33 of what it does on
  0.0.19: each asks the pattern of its grammar.
- `upgrade(document, None)` returns a draft 2020-12 document itself where no schema inside names an older
  draft, and 0.0.19 returns a copy. `upgrade(document, older(document))` is the document a `Compiler`
  reads, whatever its draft, and a part of a current one is the object the caller holds.

### Fixed

- `finite(schema)` with no root given reads the references of an `allOf` member in the whole schema.
  0.0.19 reads them in the member, so it lists no value of a schema that admits one, or raises
  `Unsupported`.
- `keywords_failed` and `located` name the `const` or `enum` listing an object or an array, and the
  `unevaluated*` holding a schema, for a failure inside the value it refuses: `{"const": {"a": 1}}`
  refuses `{"a": 2}` by `const`. 0.0.19 names no keyword.
- `located` names the `not` that refuses a value, and the `type`, `const`, `enum` or `format` valgebra's
  code is of, where another keyword refuses the value too. 0.0.19 names the first of them.
- `format: email` admits an address literal whose numbers are written in three digits, as
  `a@[127.000.000.001]`, which RFC 5321's section 4.1.3 gives and 0.0.19 refuses.
- `ignored_keywords(schema, ("format",))` lists a `format` beside a `$ref` in drafts 4, 6 and 7, which read
  the `$ref` alone: `{"$ref": "#/definitions/to", "format": "email"}` admits any string of `to`,
  `assert_format=True` or not. 0.0.19 lists nothing there.

## [0.0.19] - 2026-12-26

A release that reads each schema in the draft it is written in, wherever it stands: inside a document
of another draft, below an `unevaluatedProperties`, behind a `$ref` into a place no keyword reads, or
as a part given to a `Compiler`. 0.0.1 to 0.0.18 read some of those as another draft and admit a value
the schema refuses, so an older schema, or a document holding one, is a reason to upgrade.
`ignored_keywords` says where each keyword a draft ignores stands. Each count below is of instructions,
read on CPython 3.15 beside 0.0.18, both on valgebra 0.0.44.

### Security

- The items a `contains` finds are left to `unevaluatedItems` in a draft 2019-09 document, whose section
  9.3.1.3 reads `items` and `additionalItems` alone: `{"contains": {"type": "integer"},
  "unevaluatedItems": false}` refuses `[1]`, which 0.0.1 to 0.0.18 admit as draft 2020-12 does. A
  `contains` in a supplied document of an older draft evaluates no item for a schema that refers to it
  either.
- A schema inside a document that declares a draft of its own is read in it, where a keyword applies it
  and where a reference names it, as draft 2020-12's section 9.3.2 lets an embedded resource be and as
  python-jsonschema and jsonschema-rs read one: a draft 2020-12 `{"prefixItems": [{"type": "integer"}]}`
  under the `allOf` of a draft-07 document refuses `["a"]`. 0.0.1 to 0.0.18 read it in the draft of the
  document, which does not define `prefixItems`, and admit `["a"]`; 0.0.18 refuses to compile a draft
  2020-12 document where an embedded resource declares an older draft. `ignored_keywords` lists a keyword
  by the draft of the schema holding it, and `upgrade(document, None)` rewrites the older schemas inside a
  draft 2020-12 document. A resource declaring a dialect that is none of the five drafts is read as on
  0.0.18, but that one inside a draft 2020-12 document compiles beside a resource that declares it, and a
  reference to the inner one is refused.
- A schema under `unevaluatedProperties` or `unevaluatedItems` is read in the draft of a draft 2019-09
  document, as one under any other keyword is, where 0.0.1 to 0.0.18 read it as draft 2020-12's:
  `{"unevaluatedProperties": {"prefixItems": [true], "unevaluatedItems": false}}` refuses `{"a": [1]}`,
  which they admit, since draft 2019-09 does not define `prefixItems`. An `items` array or a
  `$recursiveRef` there, which 0.0.18 refuses to compile, is read. A `$ref` to an `$anchor` or an `$id`
  under either keyword finds it, in draft 2020-12 as well, where 0.0.18 raises `Unsupported`. A value of
  either that is no schema is refused by its own name, where 0.0.18 names `additionalProperties` or none.
- An `unevaluatedItems` or an `unevaluatedProperties` beside a `$ref` to a schema whose `if`, `anyOf`,
  `oneOf` or `contains` holds it again is read, as python-jsonschema and jsonschema-rs do:
  `{"contains": {"$ref": "#", "unevaluatedItems": false}}` admits `[1]` and refuses `[[]]`, where
  compiling it on 0.0.1 to 0.0.18 raises `RecursionError`. More than four such keywords inside each
  other, and one held again at the same instance, raise `Unsupported`.
- A `$ref` whose JSON Pointer names a schema below a keyword no draft defines, or in a `default` or a
  `const`, reads it in the draft of the document, as python-jsonschema and jsonschema-rs do. In 0.0.1 to
  0.0.18 it is read as draft 2020-12's, and a value its own draft refuses may be admitted: with a draft-04
  `"x-a": {"not": {"const": 1}}`, whose `const` is an annotation there, `{"$ref": "#/x-a"}` admits `2`.
  An `items` array or a draft-04 `exclusiveMinimum: true` there, which 0.0.18 refuses to compile, is read.
- Every method of a `Compiler` made of an older draft's document raises `Unsupported` and names `upgrade`,
  as compiling its root does, and so does one made of a document that names an older draft inside. In
  0.0.1 to 0.0.18 a part of the first, `Compiler(root).compile(root["properties"]["a"])`, and the second
  are read as draft 2020-12, and a value the part's own draft refuses may be admitted.
  `Compiler(upgrade(root, older(root)))` reads both, and `compile_schema` is as before.

### Changed

- The least valgebra is 0.0.44, which proves no object below its split by a Python function, and keeps
  what it read of two sets between the questions about them: whether an object of two properties lies
  inside another takes 18,000 instructions asked again, where it takes 243,000 on 0.0.43.
- A compile asks the draft of each schema, and takes up to 2% more: an object of two properties in
  draft-07 129,000 instructions, where 0.0.18 takes 128,000, and 330 schemas of JSONSchemaBench 0.9%
  more. A document supplied by `documents` is held to the nesting bound as the compiled one is, and one
  of an object takes 186,000, where it takes 174,000. A new `Compiler` reads its whole document before
  it answers: what eight keys hold takes `below` 1,012,000 on a compiler each, where 0.0.18 takes
  748,000, and 660,000 on one held for all, where it takes 642,000. A check takes what it does on
  0.0.18.
- `ignored_keywords(schema)` lists each keyword a document's draft ignores with its location, a JSON
  Pointer from the root of the document as written: `[("maxLenght", "/properties/name/maxLenght")]`.
  It reads the text and compiles nothing, so a keyword in a definition no reference names is listed
  too, and `ignored_keywords(schema, keywords)` leaves out the ones the caller registers. It replaces
  `Compiler.ignored`, which on 0.0.18 holds the names of the compiled schema objects' alone, so a
  caller of that set reads `{keyword for keyword, _ in ignored_keywords(schema)}`. A keyword its draft
  gives no effect without another beside it is listed too: a `then` beside no `if`, a `minContains` beside
  no `contains`, and a draft-04 `exclusiveMinimum` beside no `minimum`. A schema below a
  keyword no draft defines, as OpenAPI's `components` holds, is read by a call of its own, where
  `Compiler.ignored` holds the names in one a reference reaches.

### Fixed

- An `$id` in a draft-04 document is an annotation, since that draft writes `id`, and `ignored_keywords`
  lists it. Seven schemas of JSONSchemaBench compile that 0.0.18 refuses, reading their `$id` as the base
  of a `$ref` below it.
- An `$anchor` is held to its own draft's names. Draft 2019-09's may hold a `:`, which 0.0.18 refuses,
  and starts with a letter, so `_a`, which 0.0.18 reads there, is refused. The fragment of an `$id` in
  drafts 07 and 06, and of an `id` in draft-04, may hold a `:` too.
- A `$ref` to an `$anchor` or an `$id` inside a `contentSchema` of draft 2019-09 or 2020-12 finds it,
  where 0.0.18 raises `Unsupported`. `contentSchema` asserts nothing, as before, and holds no schema in
  the drafts before, which do not define it, so `upgrade` drops it there. `ignored_keywords` reads the
  schema it holds, as it reads one in `$defs`.
- A `$ref` whose JSON Pointer passes a keyword the older draft of a document does not define, such as an
  `if` in draft-06, or a sibling of a `$ref`, a `dependencies` or an `additionalItems`, finds the schema
  there and reads it in that draft, as python-jsonschema and jsonschema-rs do. 0.0.18 refuses it, since
  `upgrade` drops the keyword or writes it under another name.
- A keyword of an older draft holding what no schema of it may, such as a number as draft-04's
  `exclusiveMinimum`, is refused where it is read, as in draft 2020-12: a document holding one in a
  definition no reference names compiles, which 0.0.18 refuses.
- A draft 2019-09 document with a `$recursiveAnchor: true` below the root of a resource compiles where no
  resource sets one on its root, since every `$recursiveRef` then names the root of its own (section
  8.2.4.2.2): `{"properties": {"a": {"$recursiveAnchor": true}}}`, which 0.0.18 refuses.

## [0.0.18] - 2026-12-24

A release of cheaper checks, and of a choice of strings read as one set however it is written. The
branches of a schema and its conditionals are read under the `type` around them, and the lengths and
the pattern of a kind in one test. The strings a `const` or an `enum` lists are one pattern, so an
`enum`, an `anyOf` of `const`s and a `pattern` of the same texts are one set, and a member of a
`StrEnum` is the text it holds. Of 6312 questions between a schema and its edit one is undecided,
where 26 are on 0.0.17. It asks valgebra 0.0.43, beside which 0.0.17 fails on some schemas, so the two
are upgraded together. Each count below is of instructions, read on CPython 3.15 beside 0.0.17 on
valgebra 0.0.42.

### Changed

- The least valgebra is 0.0.43, whose relations search for a value of one schema outside the other.
  Of 6312 questions between a real schema and the same schema edited once, one is undecided where 26
  are on 0.0.41: of the other 25, 24 are refuted and one is proved. An instance of a subclass of
  `int` or `float`, which `json.loads` never returns, meets a bound, and a `multipleOf` that is no
  predicate, where the number it holds does; 0.0.41 asks the comparisons the subclass writes.
  valgebra 0.0.43 has no `Validator.open`, which 0.0.17 calls: beside it 0.0.17 raises
  `AttributeError` for a `dependentRequired`, a `dependentSchemas` or a required key ending in `?`.
- A branch of `allOf`, `anyOf` or `oneOf`, and the schema of `not`, is read under the `type` of the
  schema holding it where it names none, and a schema of `dependentSchemas` as one of objects. The
  values admitted are the same. `{"type": "object", "oneOf": […]}` over twenty branches told by a
  `const` is a union of records, as it is with `type` in each branch: an object is admitted in 3,200
  instructions where 0.0.17 takes 56,800, and refused in 2,000 where it takes 28,100; the schema
  compiles in 3.45 million where it takes 9.86; and the object schema whose tag is an `enum` of the
  twenty is `subset` of it, where it is `undecided` on 0.0.17. A value `not` refuses is reported as
  `expected not dict`, where the report named `not (dict or not dict)`.
- A `not` beside a `type`, an `enum` or a `const` no longer reads the instance a second time to learn
  that it is JSON, and neither does a branch of an `allOf` there. `{"type": "object", "not":
  {"required": ["zz"]}}` admits fifty objects of a hundred integer keys in 738,000 instructions, where
  0.0.17 takes 2,096,000.
- Relations count the unique items drawn from a few values: `uniqueItems` beside an `items` of an
  `enum`, a `const`, `boolean` or `null` holds a list no longer than the values are many. An array of
  three unique items drawn from two strings is proved empty, and one of unique booleans lies inside
  `{"maxItems": 2}`; 0.0.17 leaves both undecided. The values are read through `anyOf`, `oneOf`,
  `allOf` and `$ref`, in `prefixItems` as in `items`, and neither their order nor their spelling
  parts two schemas: unique items of `{"enum": ["a", "b"]}` and of `{"enum": ["b", "a"]}` are each
  inside the other, where 0.0.17 leaves both questions undecided. The values admitted and the
  reports are the same.
- A pattern anchored at an end is written for valgebra with no text around it there, so the first
  question a relation asks of it takes fewer instructions: whether `^pcl_[0-9]+$` admits a string at
  all 23,000, where 0.0.17 takes 1,410,000, and whether it lies inside `^(?:pcl|abc)_[0-9]*$` 692,000,
  where it takes 2,951,000. The values admitted are the same. A failure valgebra words itself names
  the shorter text, `a string matching '[\x{61}-\x{66}]{2}'` for `^[a-f]{2}$`, and
  `Compiler.reworded` names the schema's as before.
- The schemas of an `if`, a `then` and an `else` are read under the `type` of the schema holding them,
  and an `if` with one branch is a union of two sets. `{"type": "object", "allOf": […]}` over eight
  conditionals, each a `kind` told by a `const` and the key it requires, admits an object in 20,400
  instructions, where 0.0.17 takes 36,700, refuses one in 11,600, where it takes 25,200, and compiles
  in 1.50 million, where it takes 2.03. A conditional every value passes is proved to hold them all in
  more places: `{"if": {"const": "a"}, "then": {"minProperties": 1}}` as a property leaves the property
  open. The values admitted are the same.
- The strings of a `const` or an `enum` are one pattern, which matches each of them and no other text,
  so a `const` and the `pattern` of its text are one set: `{"type": "string", "pattern": "^[sml]$"}` is
  `subset` of `{"enum": ["s", "m", "l"]}`, where 0.0.17 answers `not_subset`, and the branches of an
  `anyOf` or a `oneOf` that hold a string `const` each are that `enum`. A failure's code is
  `string_pattern_mismatch`, where it was `literal_error` for a `const` and `union_error` for an
  `enum`, and its text names the pattern, `expected a string matching 'celsius|fahrenheit'`;
  `Compiler.reworded` names the strings, `one of: the literal 'celsius', the literal 'fahrenheit'`,
  and `Compiler.patterns` holds the strings listed beside the schema's patterns. The strings a schema
  admits are the same. A check of a `const` takes 1,150 instructions, where 0.0.17 takes 890, and one
  of an `enum` beside `"type": "string"` 1,070, where it takes 1,050; an `enum` of two strings
  compiles in 65,000, where it takes 56,000. An object that a string `enum` of one property refuses,
  beside a string with a `minLength` and a bounded integer, is refused in 3,070, where it takes 1,450:
  valgebra reads a property of literals before the others, and one of a pattern in its place.
- The lengths and the pattern of a schema object are one refinement of their kind, and a `type` the
  rest of the object implies is left out: a string is admitted by a `type`, a `minLength`, a
  `maxLength` and a `pattern` in 1,280 instructions, where 0.0.17 takes 1,680, and an array of three
  strings under both lengths in 1,870, where it takes 2,330. The values admitted are the same. A value
  that fails several of them fails each in the report, where the report named the first alone: `"A"`
  is both `length >= 2` and `a string matching '^[a-z]+$'`.

### Fixed

- A `const` or an `enum` admits an instance of a subclass of `str`, such as a member of a `StrEnum`, by
  the text it holds, as `type`, `pattern` and `minLength` do, where 0.0.17 refuses it. A constant given
  as such a member is its text too: `{"const": Color.RED}` admits `"red"`.
- A number a `const` or an `enum` lists as an instance of a subclass, such as a member of an `IntEnum`,
  is the number it holds: `{"const": Priority.LOW}` admits `1`, and `constants` and `finite` list `1`,
  where 0.0.17 refuses every `1` and lists the member.
- `Compiler.located` names a failure of a length or a pattern by the keyword that made it. Of several
  keywords of one schema object a value failed, it named the one the object writes first: beside a
  `pattern` written before a `minLength`, a string too short was `length >= 2`, made by `pattern`.
- `Compiler.ignored` names a keyword an older draft ignores wherever the schema object holding it is
  compiled. Inside `not`, `oneOf`, `if` and `contains`, a `maximum` beside a draft-07 `$ref` was left
  out of it.
- A `Compiler` asked where failures lie keeps nothing for a value it is asked about. `located` and
  `keywords_failed` compiled the parts of the document they ask a value of again for each failure, and
  the compiler kept each one: 100,000 refusals of `{"id": "a", "n": -1}` by a schema of two properties
  held 26.8 MB more, and hold none. Each part is compiled once, so the keyword a value of a `filter`
  of two branches fails is named in 304,000 instructions, where 0.0.17 takes 885,000.

## [0.0.17] - 2026-12-19

A release of a security fix and of relations decided between a schema and its edits. A part of a
compiled schema that is compiled at the first value checked reads a copy of the document made with
the schema, so an edit its caller makes afterwards changes nothing it admits, and a keyword
registered with `Keyword` is given a copy of its value. Each of the 9543 schemas of JSONSchemaBench
that compile is a subset of its second compile, where twelve are undecided on 0.0.16, and 26 of the
6312 questions of the edits study are undecided where 28 are. `Compiler.ignored` names a keyword an
older draft ignores, and a compiler asked where failures lie keeps as many locations as the
document has paths. Each time below is the median of five rounds on one core of CPython 3.15,
beside two environments of 0.0.16 on valgebra 0.0.41.

The copy and the shared tests cost what they buy. The copy is made where such a part is met, in 2
of the 9543 schemas: `cloudformation.schema.json` compiles in 4,350 million instructions, and in
3,760 on 0.0.16, which reads the document again at the first check. A `$ref` read by its set finds
the test it shares with an equal set by the set's hash, so `service-schema.json` compiles in 377.5
million, and in 368.6 on 0.0.16, where each compile makes a test of its own. The record of what an
older draft ignores costs 399 schemas of `Github_medium` 1.1 to 1.7 million instructions of 1,546,
and a location through a recursion is walked again each time it is asked: `located` of a failure
20 levels deep reads 2.81 million instructions a call, and 2.54 on 0.0.16, which keeps every walk.
A `oneOf` counted at membership gets its sets once, and checks a value in 19,955 instructions, and
in 21,313 on 0.0.16.

### Security

- A compiled schema checked an edit its caller made after the compile, in 0.0.1 to 0.0.16, where a
  `minContains`, a `maxContains` (to 0.0.14), a `propertyNames` or a part read by predicate, as one
  past valgebra's limit is, stands inside a `$ref` that reaches itself: that part is compiled again
  at the first value checked, and read the document, and in 0.0.15 and 0.0.16 the mapping of
  registered keywords, as they were by then. So a `const` of 1 changed to `"x"` admitted `"x"`,
  though the schema was compiled with 1. It is compiled from a copy of both made with the schema.
- A keyword registered with `Keyword` read its value in the document itself, in 0.0.6 to 0.0.16 and
  in any schema: an `x-in` of `[1]` whose item was written over with 2 after the compile admitted 2
  and refused 1. It is given a copy of its value, made with the schema.

### Changed

- A schema compiled twice is proved below itself whatever it holds, and one past valgebra's limit or
  counting inside a `$ref` that reaches itself is related to an edit of it made elsewhere. The
  predicates of a `oneOf` and a `$ref` read past the limit, and those of `contains`, `propertyNames`
  and `patternProperties` inside such a `$ref`, were functions of their own at each compile, which
  no relation tells equal. Each of the 9543 schemas of JSONSchemaBench that compile is now a subset
  of its second compile, where twelve were left undecided. `cityjson.min.schema.json` with a
  property added is decided both ways in 0.7 ms, where it was left undecided after 2.2 s, and 26 of
  the 6312 questions of the edits study are undecided where 28 were. A part that reads the dynamic
  scope, a registered keyword or an annotation that is no JSON value is undecided still.

### Removed

- `valgebra_jsonschema.schema.ecma`, which rewrites an ECMA-262 pattern into valgebra's regex
  dialect: it is `valgebra_jsonschema.patterns.ecma`, and the package exports it as `ecma`, as it
  did.

### Fixed

- `Compiler.located` wrote no `absoluteKeywordLocation` for a reference's target, for the
  compiler's life, after the first read of where each schema object sits was stopped inside it,
  by a signal or by a second thread asking while the first read: the compiler kept what was read
  so far. It keeps the whole map or nothing, and the next question reads the document again.
- `Compiler.ignored` named no keyword an older draft ignores: a draft-07 `maximum` beside a `$ref`,
  which caps nothing as the draft says, or a `prefixItems` written into draft-07, was dropped by
  `upgrade` without a record, where a keyword misspelled in draft 2020-12 is recorded. Each one
  draft 2020-12 would read as an assertion is recorded where its schema object is compiled.
- A `Compiler` kept every location `at` and `located` walked, so one asked about the failures of a
  recursive schema grew with the values asked: 2.57 MiB over 4,000 refused values nested 20 levels
  deep. It keeps the locations that enter no reference's target twice, as many as the document's
  paths: 0.03 MiB over the same values. A location through a recursion is walked again each time it
  is asked.

## [0.0.16] - 2026-12-17

A release of one repair to 0.0.15: the guide's line that names the keyword a failure comes from
answers on a schema whose `$dynamicRef` the dynamic scope resolves. Every schema compiles to the set
it compiles to in 0.0.15, and every relation answers alike.

### Fixed

- `Compiler.located` and `Compiler.keywords_failed` raised an internal exception, `_DynamicScope`,
  in 0.0.15, on a schema whose `$dynamicRef` the dynamic scope resolves, where the compiler had not
  compiled the root: `Compiler(schema).located(failure, value)`, as the guide writes it. They name
  the keyword, as a compiler that has compiled the root does.

## [0.0.15] - 2026-12-16

A release of relations decided, of a faster compile and of two security fixes: of 6312 questions
between a real schema and the same schema edited once, 28 are left undecided where 180 were, and
none of the 10890 of the containment suite. The 9485 schemas of JSONSchemaBench that 0.0.14 compiles
compile in 2.7 s where they took 5.1. `dependencies` compiles in every draft, `assert_format` reads
an integer's width and takes the names to assert, and a list under `uniqueItems` is checked up to
3.5 times faster. It needs valgebra 0.0.41. Each time below is the median of five rounds on one core
of CPython 3.15, beside two environments of 0.0.14 on one valgebra, and the corpus's the least of
four rounds for each schema.

### Security

- A `propertyNames` listing its names beside a `format` that asserts admitted a name of another
  form, in 0.0.4 to 0.0.14: with `assert_format=True`, `{"propertyNames": {"enum": ["a@b.c", "x"],
  "format": "email"}}` admitted the key `x`, and `{"type": "object", "properties": {"x": true},
  "additionalProperties": false, "maxProperties": 1}` was proved inside it. So did one of a `const`,
  and a list read through `anyOf` or `oneOf` whose branches hold a `format`. Such a list is held to
  each `format` beside it, and a relation through one is undecided. With `assert_format` off, its
  default, a `format` annotates and every answer was right, and a `format` beside an `enum` anywhere
  else was read in every release.
- A keyword registered through `keywords` was ignored, in 0.0.6 to 0.0.14, in a definition that
  reaches itself through a keyword checked by a predicate: a `minContains` past one, a `maxContains`
  past zero, or a `patternProperties` of more than four patterns. The predicate compiles the
  definition again, and compiled it with no registered keyword, so a value the keyword refuses was
  admitted: with `x-positive` registered to hold a number above zero, `[1, -1]` was held by
  `{"$ref": "#/$defs/n"}` where `n` is `{"anyOf": [{"type": "number", "x-positive": true}, {"type":
  "array", "contains": {"$ref": "#/$defs/n"}, "minContains": 2}]}`. The second compile reads the
  registered keywords. A schema compiled with none registered is not affected.

### Added

- `dependencies` is read in a schema of draft 2020-12 or 2019-09, or one declaring no draft, as the
  `dependentRequired` and `dependentSchemas` it was split into, where a schema holding it was
  refused: the draft's meta-schema still defines it, and the official suite's 36 cases of
  `optional/dependencies-compatibility` pass. `additionalItems` beside an `items` of one schema, or
  none, is the annotation every draft reads there, and beside `prefixItems` it is refused as before.
  Of JSONSchemaBench's 9558 schemas 9544 compile, where 9486 did.
- A relation through a keyword checked by a predicate is decided where a set settles it, and
  answered `"undecided"` before: `{"type": "array"}` is not inside `{"uniqueItems": true}`, an array
  of two integers or more is inside `{"contains": {"type": "integer"}, "minContains": 2}`, and
  `{"type": "integer"}` is inside `{"multipleOf": 0.1}`. Two schemas asking one count of equal
  subschemas, or one `propertyNames` or `patternProperties` read by a predicate, are proved equal.
  Of the containment suite's 10890 questions none is undecided, where 181 were.
- A relation through a `patternProperties` of any number of patterns is read key by key, where one
  of more than four was a predicate: an object of 1,500 patterns is proved inside one whose value
  schemas are wider. So is one through a `propertyNames` that is a `$ref` to words or to a list of
  names, or holds any annotation beside them, as `examples`. `patternProperties` is a predicate only
  in a schema past valgebra's limit.
- An `anyOf` of a schema and its `not` is every JSON value and an `allOf` of the two none, whatever
  predicate the schema reads: `{"anyOf": [{"uniqueItems": true}, {"not": {"uniqueItems": true}}]}`
  is proved to hold `{}`, which was undecided. A schema read with registered `keywords` is not
  folded.
- `assert_format` reads the eight integer formats of the OpenAPI Format Registry, `int8` to `int64`
  and `uint8` to `uint64`, as the integers of each width, where a schema naming one was refused:
  `{"type": "integer", "format": "uint32", "minimum": 0}`, what schemars writes for a Rust `u32`,
  admits no integer past 4,294,967,295, and a relation through it is decided as a range's.
- `assert_format` takes the names to assert, any other format annotating, in `compile_schema`,
  `read_tool`, `Compiler` and `compile_with_fallbacks`; `INTEGER_FORMATS` maps the eight integer
  names to their least and greatest values. A name this package does not read raises `ValueError`.

### Changed

- The least valgebra is 0.0.41, whose relations decide more of what a schema compiles to here. Of
  6312 questions between a real schema and the same schema edited once, 28 are undecided where 180
  were: a `maxLength` beside a `pattern`, an object of `oneOf` and an edit some levels down are
  answered. Two object schemas of one `properties` and `required`, each with its own
  `minProperties`, `maxProperties` and `additionalProperties`, are told apart. Beside a
  `patternProperties` each inclusion is proved, and some that fail are undecided still.
- A `multipleOf` in halves, as `0.5` or `2.5`, and a `minContains` of one or a `maxContains` of zero
  are sets and not predicates: a relation through one is decided, and `Compiler.opaque` does not
  list it. A value is checked against `{"multipleOf": 0.5}` in 0.16 µs, where it took 1.8.
- A `patternProperties` of more than four patterns checks an object faster, the more so where the
  patterns have one value schema between them, or where no two open alike, as `^a_` and `^b_`. Ten
  keys against five patterns take 1.2 µs with one value schema and 2.0 with four, where they took
  6.1; against 400 patterns they take 84 and 99, where they took 391 and 401. A failure is at the
  key and no longer at the object. Patterns of equal value schemas are one set of keys, so fewer
  schemas pass valgebra's limit.
- A list under `uniqueItems` is checked up to 3.5 times faster: twelve integers in 0.54 µs, where
  they took 1.42, and twelve objects in 2.2 where they took 7.7. Few items are compared with each
  other, which ends at the first difference, and more are keyed. `json_key` returns a text, a number
  and a null as their own keys and builds an array's or an object's in 0.6 of the time. Lists whose
  items repeat a value are sets beside the predicate, which reads one item or none with no callback.
- A list whose every item is in `contains` meets a `minContains` in 0.15 µs where it took 0.46, with
  no callback. An integer is checked against a `multipleOf` of 0.1 in a sixth of the instructions,
  with no callback too, and a number with a fraction, which the predicate still reads, in a third.
- A schema compiles in about half the time: the median of those 9485 takes two thirds of the time it
  took, and `cloudformation.schema.json` half the instructions. A set is built once however often a
  document writes it. Whether two branches of a `oneOf` meet is read off the schemas, and valgebra
  is asked where they do not say. Closed objects of keys of their own share `{}` alone, and a schema
  past valgebra's limit hands the sets of one reading to the next. `travis.json` compiles in 3.9 ms
  where it took 5.2, `sarif-2.1.0.json` in 10.6 where it took 24.7, and `pyrseas-0.8.json` in 1.1
  where it took 1.9. A `oneOf` of three kinds compiles in 5.3 µs where it took 14.1, and a
  `uniqueItems` alone in 4.7 where it took 7.8. Two schemas of the corpus take longer: `o51177.json`
  by 2 µs in 76, whose patterns are sets and not a predicate, and `o75109.json` by 1 µs in 16.
- `Compiler` holds its attributes in slots, so a caller can set no other on one.
  `Compiler.by_clauses_read` is the number of reads, where it was whether there was one.

### Removed

- `Compiler.closed`, which returned the getter of a set a callback checks against:
  `Compiler.compile_closed` returns the set and that getter.

## [0.0.14] - 2026-12-13

A release of one security fix, two readings added, a faster compile and one fix, tested on
valgebra 0.0.39. `Compiler.below`, and `Compiler.properties()` through it, read a reference's
target once a step, where 0.0.4 to 0.0.13 read it once for each path reaching it: a fresh `below`
on a chain of 14 definitions each applying the next twice reads in 0.17 ms where 0.0.13 took
261 ms, which doubled with each definition more. `Compiler.replace` returns a compiler of the same
document read another way, and `compile_with_fallbacks` reads each way past valgebra's limit
through it, passing over a way the refused compile cannot tell apart. Every fourth schema of the
corpus study, 2,390, compiles cold in 2.26 s where 0.0.13 took 2.92 s. Each time is a median on
CPython 3.15 and valgebra 0.0.39, of five rounds against two environments of 0.0.13 that read
within 2.5% of each other.

### Security

- `Compiler.below` read a reference's target once for each path reaching it, in 0.0.4 to 0.0.13,
  and so did `Compiler.properties()` in 0.0.13, which reads each key's set through it, so a
  document of a few kilobytes cost time without bound. On a chain of n definitions each applying
  the next twice, through `allOf` or `anyOf`, a fresh `below` read the 2^n paths to the last,
  261 ms at n = 14 on 0.0.13 and twice as long for each definition more; a caller reading a
  schema it does not trust waited on it. `below` reads a reference's target once a step under one
  dynamic scope, however many branches reach it, and steps and compiles that reading once, so the
  chain of 14 reads in 0.17 ms and a definition more costs a step. Branches of a JSON document
  meet only at a reference's target. Every reading of the corpus study's 4,555 compiled schemas,
  67,879 paths, is the one 0.0.13 read. A schema applying itself in place, whose behavior the
  draft leaves undefined (draft 2020-12, section 9.4.1), may read its loop cut at another schema
  than 0.0.13 cut it, an upper bound still. `compile_schema` and `read_tool` call neither, in
  any release. A fresh `below` on the compiler guide's page reads 20.4 µs, and on the spec's
  strict tree 116 µs, as 0.0.13 does.

### Added

- `Compiler.replace(by_clauses=..., by_predicate=...)` returns a compiler of the same root,
  documents, registered keywords and `format` reading, with keys and definitions read as the two
  flags say, keeping what the first read of the document: whether the root's draft and nesting
  passed, whether each reference target reaches itself and the references under each node, none of
  which the flags change. `compile_with_fallbacks` reads each way past valgebra's limit through it,
  so a schema read the third way checks its root and walks each target once, where it did so once
  a way.
- `Compiler.by_clauses_read` says whether a compile has read `by_clauses`, which it reads where
  a key narrowed by up to four patterns or a `propertyNames` could be a clause, and where a
  predicate valgebra runs during a decision compiles a set again (`Compiler.closed`). Where none
  has, the other setting compiles each schema the compiler compiled as it did, so
  `compile_with_fallbacks` passes over the way turning off only `by_clauses` after a refused
  compile that never read it: that way would be refused as the first was, after building the same
  nodes.

### Changed

- Compiling takes less time. An enum of strings alone is one `Literal` of them, kept by its tuple
  for the process; a keyword is read by one table lookup; a pattern's translation into
  valgebra's dialect is kept by its text for the process; and the upgrade of an older draft's
  document copies each keyword no draft changed with one lookup. Every fourth schema of the
  corpus study, 2,390, compiles cold in 2.26 s where 0.0.13 took 2.92 s. Compiled again in one
  process, a schema holding three patterns takes 21.7 µs where 35.0 µs, an enum of eight strings
  5.0 µs where 6.8 µs, a draft-07 document 49.9 µs where 53.7 µs, and compiler.md's plain page
  27.8 µs where 29.1 µs.

### Fixed

- An order bound written as an integral float is read as its integer, as a length and an
  integral `multipleOf` are. `typing.Annotated` keeps a subscript by its arguments' equality, and
  `Ge(0) == Ge(0.0)`, so a bound held the spelling its process built first: `{"minimum": 0,
  "maximum": 1}` refused 3 as `>= 0.0 and <= 1.0` in a process that had compiled the bounds as
  `0.0` and `1.0`, and as `>= 0 and <= 1` in one that had not. Both spellings build one bound and
  word an error alike. No set moves: valgebra orders an int against a float exactly.

## [0.0.13] - 2026-12-03

A release of one reading added, one change to the tools read, one fix and a faster compile, tested
on valgebra 0.0.39. `Compiler.properties()` lists each key a branch of a root names with the set a
member holds at it, so a caller lists a tool's arguments through `allOf`, a `$ref` beside other
keywords or `dependentRequired` without merging branches, which admits records the root refuses.
`read_tool` reads an `inputSchema` only where its root states `type: "object"` itself, as the MCP
SDK client does, and refuses a bare `$ref` root or `type: ["object"]`, which 0.0.12 read.
`Compiler.below` holds every value a member holds at a path below which a `$dynamicRef` is reached,
read under the dynamic scope the path entered, on the spec's strict tree in 113 µs where 0.0.12 took
72 µs and read the tree. Every fourth schema of the corpus study, 2,390, compiles in 3.03 s where
0.0.12 took 4.43 s. Each time is a median on CPython 3.15 and valgebra 0.0.39, of five rounds
against two environments of 0.0.12 that read within 2.4% of each other, and for the corpus against
0.0.12's code.

### Added

- `Compiler.properties()` lists each key a branch of the root names, in `properties`, `required`
  or `dependentRequired` of the root or of a schema an applicator or a `$ref` applies in place,
  each with the set `below` reads at it: the meet of what every branch says there,
  `additionalProperties` and `patternProperties` included. A `$ref` beside other keywords applies
  beside them (draft 2020-12, section 8.2.3.1), and a root valgebra proves to admit no object
  lists none, where merging its branches' `properties` would admit a record one branch refuses.

### Changed

- `read_tool` reads an `inputSchema` only where its root states `type: "object"` itself, the literal
  the protocol's schema gives it (MCP 2026-07-28, `Tool.inputSchema`), whatever stands beside it, a
  `$ref` among them. A root that is a bare `$ref`, a chain of them as zod's named schemas are, or
  one listing `type: ["object"]` raises `Unsupported`, where 0.0.12 followed the chain and read the
  list as the kind alone: the MCP SDK client refuses a listing holding either, so no client's caller
  is shown such a tool. `"type": "object"` written beside a reference to an object schema reads the
  same set. The message says the root does not state `type: "object"`, where it said the schema
  names no object.
- Compiling takes less time, and so does reading below a path. A `oneOf` asks valgebra whether two
  of its branches meet once for each pair of equal sets, where it asked once for each pair of
  objects, so a schema compiling one `oneOf` again around each fixpoint asks once: the corpus
  study's `cityjson.min.schema.json` asks 728 pairs where 58,656 and compiles in 0.58 s where
  1.72 s, medians of nine compiles. A pattern's set, a constant's set and a URI resolved against a
  base are each kept for the process in a cache of 4096 entries, a compiler reads its root once, the
  nesting check reads a level at a time, and a product of `unevaluated*` cases by the case of no
  condition builds none. `compile_schema` of the spec's strict tree takes 119 µs where 172 µs, of
  compiler.md's plain page 29.6 µs where 35.8 µs, `below` on that page 20.1 µs where 23.6 µs, and
  `read_tool` of a plain root 9.0 µs where 10.0 µs. `Compiler.asked` maps a pair of sets to the
  answer, where it mapped a pair of ids to the two sets and the answer.

### Fixed

- `Compiler.below` holds every value a member holds at the path where a `$dynamicRef` is reached
  below it, directly or through a `$ref`: the schema at the path's end, and a `propertyNames` read
  on the way, compiles under the dynamic scope the path entered, each resource it passed through
  entered in order (draft 2020-12, sections 7.1 and 8.2.3.2). Under the scope of its own resource
  alone, `{"not": {"$dynamicRef": "#node"}}` inside an embedded resource refused a value a member
  holds there, so the set was no upper bound; and a child of the spec's strict tree read as a tree.

## [0.0.12] - 2026-11-30

A release of two fixes to what a refusal is located by, tested on valgebra 0.0.38. `Compiler.at`
returns the schema object a keyword sits in at a location ending on that keyword, one holding a
subschema as `additionalProperties` does among them, since a location names the validating keyword;
0.0.11 gave the `false` it held. `Compiler.located` names no keyword for a failure no schema makes,
a value nested past valgebra's depth bound, one holding itself, one changed while the walk read it
or a document the parser refused, and returns it without a search: on a value 400 levels deep it
answers in 0.12 µs where 0.0.11 took a millisecond and named a keyword that did not make the
failure. A failure a keyword made is located 1.4% slower, 0.2 µs of 14.7, for that check.

### Fixed

- `Compiler.at` returns the schema object a keyword sits in at a location ending on that keyword,
  one holding a subschema as `additionalProperties`, `items`, `not`, `contains` or
  `unevaluatedProperties` does among them, as its docstring and the recipes page state and
  python-jsonschema's `ValidationError.schema` gives: a location names the validating keyword
  (draft 2020-12, section 12.3.1). `at("/additionalProperties")` returned the `false` it holds;
  a location ending on a member of a map or a list of subschemas, or on `$ref`, still returns the
  subschema it names.
- `Compiler.located` names no keyword for a failure no schema makes, a value nested past
  valgebra's depth bound, one holding itself, one changed while the walk read it or a document the
  parser refused, and returns it without searching the schema. It named `type` for a JSON document
  the parser refused, and a keyword deep in the walk for a value past the bound, read again on a
  value no keyword had refused; on a filter nested 95 levels the search took 2.4 ms where the
  check takes 0.4.

## [0.0.11] - 2026-11-29

A release of four fixes, tested on valgebra 0.0.37. A schema holding an object key that is no
string, in a `const`, an `enum` or a keyword naming fields, is refused as `Unsupported` naming the
key, where 0.0.10 raised `AttributeError` or `TypeError`; `finite` lists nothing at the first depth
the compiler refuses, where it raised at one; a `contains` with no `minContains` or `maxContains` is
decided against a list of subschemas, where the relation declined; and `Compiler.located` gives
`absoluteKeywordLocation` for a failure in an object a `$ref` names inside a value no keyword reads
as a schema, as draft 2020-12's output format asks. The window also holds the mutation sweep's
tests: every function of the package swept at once leaves one survivor outside the baseline,
`compile_closed`'s rebuild read without the compiler's clause reading, left open since no schema the
search built tells the two apart.

### Fixed

- A schema holding an object key that is no string, in a `const` or an `enum`, or naming a field
  of `properties`, `patternProperties`, `dependentSchemas` or `dependentRequired`, is refused as
  `Unsupported`, naming the key, since no JSON object holds one, where 0.0.10 raised
  `AttributeError` or `TypeError`; `Compiler.below` and `keywords_failed` refuse a
  `patternProperties` key alike.
- `finite` lists nothing for an `allOf` nested 128 deep, the first depth the compiler
  refuses, where 0.0.10 raised `Unsupported` from that compile; 127 deep it lists the values,
  and past 128 it listed nothing already.
- A `contains` without `minContains` or `maxContains` compiles to the arrays holding an item
  of its subschema with no meet with the arrays of JSON values, the same set, so a relation
  reads it beside a list of subschemas: `{"contains": {"type": "integer"}}` is decided no
  subset of the same with `"items": {"type": "integer"}`, which 0.0.10 left undecided. The
  containment and corpus studies read no difference.
- `Compiler.located` gives `absoluteKeywordLocation` for a failure in an object a `$ref` names
  inside a value no keyword reads as a schema, as `#/default/x`, placed in the resource around
  the value (draft 2020-12, section 12.3.2), where 0.0.10 gave none; an `$id` inside such a
  value names no resource.

## [0.0.10] - 2026-11-29

A release of one security fix, nine fixes, an answer added and a writer changed, tested on
valgebra 0.0.37. A subschema compiled apart from its root reads its references under the base it
sits under, where every earlier release read them against the root and admitted values its schema
refuses, and `Compiler.resolve` takes the schema object holding a reference. `finite` lists an
infinity and every spelling of a listed zero; `read_tool` reads a root reference through any
chain, beside a keyword asserting nothing and through an embedded resource; `keywords_failed`
reads the fields a `$dynamicRef` evaluates; the sampler's type meet and pattern readers draw what
they read; and `dumps` writes only a study its loader reads. Every case of the suite gets the
verdict it got and the containment study reads no difference; the corpus study's values checked
move by 3 of 418,210 with the draws. Each time below is the median of five rounds on CPython 3.15,
against two environments of 0.0.9 on valgebra 0.0.37 that read within 1.6% of each other;
`compile_schema` and `finite` read no difference beyond it.

### Added

- `Compiler.resolve(reference, within=schema)` resolves a reference against the base URI of the
  schema object of the document holding it, as its `$ref` resolves (draft 2020-12, section
  8.2.3.1); without `within`, against the root's, as before. A call without `within` takes 2.59 µs
  where 0.0.9 took 2.52, the parameter's cost.

### Changed

- `study.dumps(study, load)` takes the study's loader where it took its validator, and reads the
  text it writes back through it, so a study `--json` writes is one `--check` reads: a corpus
  subset whose outcomes miss its schemas or that disagrees on more values than it checks, and a
  containment row whose answers miss its questions or that counts more answers against a label
  than it gave, raise `StudyError` before a byte is written, where 0.0.9 checked the shape alone
  and wrote them. Writing the corpus study takes 17.1 µs where 10.3, its text read back.

### Fixed

- Two `type` lists the sampler merges meet on `integer` only where one names an integer and the
  other a number: `["integer", "number", "null"]` beside `["string", "null"]` draws `null` on its
  first try, where 0.0.9 proposed an integer the set refuses. Drawing under it takes 97.7 µs where
  122.
- The sampler reads a word boundary, `\b` or `\B`, in a pattern of literals as the nothing it
  matches, so `\bfoo\b` draws `"foo"`, where 0.0.9 drew the letter `b` beside it and found no
  value.
- The sampler closes a character class at its first `]` no backslash escapes, as ECMA-262 reads
  one: `[\]]` draws `]`, where 0.0.9 ended the class at the escaped bracket and found no value.
  The corpus study's values checked move with the draws, Github_easy from 86,280 to 86,274,
  Github_medium from 87,753 to 87,755 and JsonSchemaStore from 19,646 to 19,647, and the
  disagreements are the 13 they were. Drawing under `^[a-z\]][0-9]{2}\bx$`, where 0.0.9 found no
  value, takes 662 µs where it took 492 to find none.
- `read_tool` reads an `inputSchema` that is a chain of bare references ending at an object schema
  however long the chain runs, where 0.0.9 followed eight and refused a longer one as naming no
  object.
- `finite` lists an infinity a schema lists, `json.loads`'s reading of a number past the float
  range such as `1e400`, which the compiled set admits: `finite({"const": 1e400})` is `[inf]`,
  where 0.0.9 gave `[]` and a cell holding it could be called empty.
- `Compiler.keywords_failed` and `located` read `unevaluatedProperties` and `unevaluatedItems`
  beside a `$dynamicRef` with the fields and items its target evaluates, as beside a `$ref` (draft
  2020-12, section 11): a value failing a count beside one names the count alone, where 0.0.9
  named `unevaluatedProperties` too. Naming the failures of `{"a": 1}` there takes 76.5 µs where
  61.3, the reference compiled beside the keyword.
- `finite` lists each spelling of zero for a listed `-0.0`, the JSON text `-0.0`:
  `finite({"const": -0.0})` is `[0.0, 0, -0.0]`, where 0.0.9 gave `[-0.0, 0]`, missing the `0.0`
  the compiled set admits.
- `read_tool` reads an `inputSchema` whose root `$ref` stands beside keywords that assert nothing,
  an `x-` key, an `$anchor` or a keyword the compiler does not read, as the object schema it
  names, where 0.0.9 refused it as naming no object.
- `read_tool` follows a chain of bare references through an embedded resource as each `$ref`
  resolves, where 0.0.9 read a relative one against the root's base. Reading a tool through one
  reference takes 188 µs where 185, the walk placing its target.

### Security

- A subschema compiled apart from its root resolved its references against the root, admitting
  values its schema refuses, in 0.0.1 to 0.0.9: with the root's `$defs/x` an integer and an
  embedded resource's a string, `Compiler(root).compile(...)` of the resource's property holding
  `{"$ref": "#/$defs/x"}` admitted `1`, and under a root declaring an absolute `$id` such a
  subschema was refused. `compile`, `compile_body` and `compile_with_body` read a schema object of
  the document under the base URI it sits under, and an object it does not hold, or holds under
  two bases, under the root's. `compile_schema` and `read_tool` read the whole document right in
  every release. Compiling a subschema on a new compiler takes 18.6 µs where 0.0.9 took 15.6, the
  walk placing it.

## [0.0.9] - 2026-11-28

A release of two answers to ask for, two readings changed and two fixes, tested on valgebra
0.0.37. `admitted` words what a schema admits, and `Compiler.at` gives the schema object a
failure's keyword sits in, with `absoluteKeywordLocation` beside it where a resource declares an
absolute `$id`. `keywordLocation` is a JSON Pointer, without the `#` it began with, and `constants`
reads a `type` beside an `enum`. An asserted `format` names the failure it makes, a schema
asserting a format a regular expression reads compiles 14 times faster, and an `enum` too large
for valgebra is refused before it is built. Every case of the suite gets the verdict it got, and
the corpus and containment studies read no difference on 0.0.37. Each time below is the median of
five rounds on CPython 3.15, against two environments of 0.0.8 on valgebra 0.0.37 that read within
1.5% of each other.

### Added

- `admitted(schema)` words what a schema admits, one phrase for each value or branch, from the
  four readers: each listed value as its JSON text, a number as `a number from 0.2 to 0.6`, a
  string as `a string of 1 to 300 characters matching ^[a-z]+$`, an object by its kind, and `None`
  past them, a `format` among them. Joining the phrases is the caller's, as `one of "mug",
  "bottle", "box"` or as `"mug", "bottle" or "box"`.
- `Compiler.at(location)` returns the schema object holding the keyword a location along the
  evaluation path names, each `$ref` on the way resolved as evaluation resolved it, which a plain
  JSON Pointer walk does not do (draft 2020-12, section 12.3.1): the object python-jsonschema
  gives as `ValidationError.schema`. `located` adds `absoluteKeywordLocation`, the canonical URI of
  the keyword's resource and a pointer fragment (section 12.3.2), where that resource declares an
  absolute `$id`. Finding that resource walks each location once a compiler: a repeated `located`
  takes 12.8 µs where 0.0.8 took 12.6, and 14.3 where 14.2 past a `$ref` into a resource with an
  absolute `$id`; a compiler's first takes 16.4 where 14.8, and 19.3 where 16.3.

### Changed

- `constraints.txt`, the set this release is tested with, pins valgebra 0.0.37. The floor stays
  at 0.0.36, which nothing here needs past.
- `constants` reads a `type` beside an `enum` or a `const`, keeping the listed values of its
  kinds: `{"type": "string", "enum": ["mug", "box"]}`, the spelling pydantic writes for a
  `Literal`, lists `["mug", "box"]` where it read nothing. That schema reads in 0.44 µs, each
  value asked of its kind, where 0.0.8 read no listing in 0.26, and an `enum` alone in 0.29 where
  0.0.8 took 0.31.
- `keywordLocation` is a JSON Pointer, as draft 2020-12 asks (section 12.3.1) and prints
  (section 12.4.2): `/properties/pos/$ref/maximum` where it was `#/properties/pos/$ref/maximum`.
  The `#` made it a URI fragment, which percent-encodes a key as a pointer does not, so a key
  holding `%41` read back as one named `A`; a pointer walk reads each location back to the
  keyword it names.

### Fixed

- A `format` the compiler asserts is named by `keywords_failed` and `located` where it refuses a
  value, as draft 2020-12's format-assertion vocabulary makes it an assertion: a date refusing
  `"soon"` is named `format` at `/properties/at/format`. It was read as the annotation it is
  otherwise, and the failure was named by no keyword. Naming it compiles the format, and each
  format a regular expression reads, `date`, `duration`, `ipv4` and `uuid`, is built once a
  process: `keywords_failed` of that date takes 11.6 µs where 0.0.8 took 7.0 and named nothing, of
  a format read as an annotation 7.0 µs as before, and `{"type": "string", "format": "date"}`
  compiles under `assert_format` in 5.3 µs where 0.0.8 took 73.9.
- An `enum` or a `const` whose values span more nodes than valgebra builds, `MAX_SCHEMA_NODES`,
  is refused before it is built: each scalar counts its spellings, an integer two, and the union
  of several values one, so an `enum` of 50,000 integers, 100,001 nodes, is refused in 0.05 s
  where valgebra refused it after 3.0 s of building. A container's own nodes are not counted, so
  nothing valgebra holds is refused: 49,999 integers compile as before. The count is bounded
  first, every scalar at two nodes, and taken only past the bound: `{"enum": ["mug", "bottle",
  "box"]}` compiles in 10.8 µs where 0.0.8 took 10.4, a `const` of an object in 18.0 where 17.1,
  and an `enum` of 1,000 integers in 9.31 ms where 9.30.

## [0.0.8] - 2026-11-26

A release on valgebra 0.0.36, with no change to the compiler. An excluded middle,
`{"anyOf": [{"not": C}, C]}`, leaves no array out under emptiness as under the relation, with
`C` a list `const` or an `enum` of lists, and a meet no reading decides is declined at a cost
bounded a complement. Every case of the suite gets the verdict it got, and the corpus and
containment studies read no difference on 0.0.36.

### Changed

- valgebra is required from 0.0.36, which reads a meet below an excluded middle empty as its
  relation proves it. `{"anyOf": [{"not": C}, C]}` holds every JSON value, and with `C` a list
  `const` or an `enum` of lists the arrays' meet with its complement was not read empty, though
  the arrays were `subset` of it; it is now, for `{"const": [1]}` and `{"enum": [[1], [2]]}`. A
  meet no reading decides is declined at a cost bounded a complement.

## [0.0.7] - 2026-11-25

A release of three readings made exact and two answers to ask for, on valgebra 0.0.35. An asserted
`format` alone, a constant past the float range and an integral step past `2**53` each admitted a
value the schema refuses or proved an inclusion that does not hold, and no longer do. A failure
names the keyword that made it, held to the locations `jsonschema` reports, and a sized schema
reads as its length range. valgebra's newer floor decides a relation between two bounds past
`2**120`. Every case of the suite gets the verdict it got, and the corpus and containment studies
read no difference on 0.0.35.

### Security

- An integral `multipleOf` is decided exactly. A step past `2**53` has no float equal to it, and
  valgebra's `MultipleOf` read a float instance against the float nearest the step, so `1e16`
  passed `multipleOf: 10000000000000001`. And `typing.Annotated` caches a subscript by its
  arguments' equality, where `MultipleOf(2) == MultipleOf(2.0)`, so in a process that had built
  `Annotated[int, MultipleOf(2.0)]` first, `multipleOf: 2` held the float step and admitted
  `2**53 + 1`. A step up to `2**53` is a class of its own that no float step stands for, and one
  past it is checked in exact rational arithmetic, as a fractional step is. The exact check costs
  more: under `{"type": "integer", "multipleOf": 10000000000000001}`, `is_valid` of the step
  itself takes 0.72 µs where 0.0.6 took 0.09, on CPython 3.15, and 14 under `multipleOf: 7` takes
  60 ns in both.

- A constant past the float range is its infinity. `json.loads` reads `1e400` as `inf`, in a
  schema and in an instance alike, and `type` and `maximum` read it so, but a `const` or an `enum`
  of it compiled to the empty set: `{"const": 1e400}` refused the instance written the same way,
  and was `subset` of every schema, `false` among them. An infinity compiles to its literal, so
  the constant holds the infinity of its sign and nothing else, and is `not_subset` of
  `{"const": 0}` and of `false`; a constant of `nan`, which JSON holds none of, stays empty.

- An asserted `format` alone admits only JSON values. Its set was the strings of the format beside
  every value that is no string, met with nothing, so `{"format": "date"}` read with
  `assert_format=True` admitted `nan`, a tuple, bytes and a set, on the root and under a tool's
  arguments, and `{"format": "uuid"}` was `not_subset` of `true`. A format is guarded as every other
  keyword is, so a schema holding it is met with the JSON values: the four are refused under each
  format, and a format alone is `subset` of `true`. Beside `"type": "string"`, a string the format
  refuses fails with the format's own code, `string_pattern_mismatch` for a regular one, as a
  `minLength` fails with its own, where it failed with `union_error`.

### Added

- `length(schema)` reads a length range beside `interval`'s numeric one: a schema that is `type`
  and its two length keywords alone, a string's `minLength` and `maxLength`, an array's
  `minItems` and `maxItems` or an object's `minProperties` and `maxProperties`, is a `Length` of
  its kind and its bounds, `2.0` read as 2, and anything else is `None`.

- A failure names the keyword that made it. valgebra reports a failure's instance path and the set
  the schema compiled to, so `{"type": "integer", "minimum": 1}` refused `0` as `union_error` over
  `int and >= 1, float and >= 1`, with no keyword. `Compiler.located(failure, value)` adds
  `keyword` and `keywordLocation`, the keyword's location along the evaluation path through each
  `$ref` (draft 2020-12, section 12.3.1): `minimum` at `#/minimum` there, `type` where a value of
  the wrong kind, `nan` among them, is refused, and `enum` where a listed value is missed.
  `Compiler.keywords_failed(value, path)` lists every keyword refusing the value at a path, the
  ones pinning a kind first. Each is asked of the value again beside the keywords it depends on,
  and named where it refuses what they admit: a branch of an `anyOf` that holds, an `if`, the
  branch it does not pick and a dependent schema of a key the object lacks name nothing, and a
  missing key is named by the `required` or `dependentRequired` asking for it. Over 600 drawn
  schemas of several keywords, every keyword named is one `jsonschema` reports.

### Changed

- A schema object's order bounds compile to one interval a kind. `{"type": "number", "minimum": 0,
  "maximum": 100}` was the meet of the kind and a guarded set per bound, each a union of an `int`
  and a `float` refinement, so a value walked the two kinds once per bound. The bounds of one
  object compile together, the integers and the floats each under all of them, with the same
  members: `is_valid` on it takes 76 ns where it took 101 on `50.5`, and 4,559 instructions for
  three calls where it took 5,174, on CPython 3.15. The kind stays in the meet, where a relation
  finds its refutation: without it, `{"type": "number"}` is `undecided` below the numbers under a
  bound of more than 1,024 bits, which `inf` refutes.

- valgebra is required from 0.0.35, which holds an integer bound to 1,024 bits where one past
  `2**120` declined. `{"type": "integer", "minimum": 2**121}` is `not_subset` of the integers from
  `2**121 + 1` and `{"maximum": 1e101}` of `{"maximum": 1e100}`, each `undecided` before, and the
  integers up to `1e100` are `subset` of the numbers up to it. No study's count moves.

- The ledger of differences names valgebra's walk depth. A value nested past valgebra's walk is
  refused by every schema, `is_valid` answering `False` and `validate` raising `recursion_limit`:
  under `true` and `{}`, 127 lists around a number are admitted and 128 refused, and a `not` takes
  a level, where the specification admits a JSON value at any depth.

### Fixed

- A tool's `inputSchema` naming `type: "object"` beside a `$ref` is read. `read_tool` followed a
  root's `$ref` first and refused one with any sibling but an annotation, so `{"type": "object",
  "$ref": "#/$defs/Q"}` was refused as naming no object while the same set through `allOf` was
  read. A `$ref` is an applicator its siblings meet (draft 2020-12, section 8.2.3.1), so a root
  naming `type: "object"` is an object schema whatever stands beside it.

## [0.0.6] - 2026-11-22

A release of three readings and the tested set, on valgebra 0.0.32: a schema read closed at its
root, the assumption that a server sends no key its schema does not name; a keyword a caller
registers, which asserts where draft 2020-12 makes an unknown one an annotation; a meta-schema's
vocabularies read through the registered ones; and a constraints file naming the versions a
release ran on. Every case of the suite gets the verdict it got, and the corpus and containment
studies read no difference on 0.0.32.

### Added

- `closed(schema)` reads a schema closed at its root: its members holding no key that no
  keyword of the root evaluates, the root with `unevaluatedProperties: false` (draft 2020-12,
  section 11.3). A key a `$ref` or an `allOf` declares counts as evaluated, where
  `additionalProperties: false` sees its sibling `properties` alone and empties a result whose
  keys a definition declares. The reading is narrower than the schema, never wider, so it states
  an assumption about a server that sends no other key; a record under a property stays as
  written, an older draft's document is upgraded first, and the compiler refuses the closing
  where it refuses `unevaluatedProperties` beside the root's other keywords. Over 300 drawn
  schemas, the closing is below each and holds what `jsonschema` reads it to hold, and narrows
  205.

- A caller may register a keyword outside the vocabularies: `compile_schema(schema,
  keywords={name: Keyword(kind, holds)})`, and `Compiler` and `compile_with_fallbacks` alike, read
  it as an assertion on its kind, `holds(instance, value)` answering for an instance, every other
  kind passing. Draft 2020-12 makes such a keyword an annotation "save for explicit agreement"
  (section 6.5), and registering it is that agreement. It is an opaque predicate, recorded in
  `Compiler.opaque`: a unit quaternion is exact on membership, and a relation through it is
  `undecided`. An unregistered keyword stays in `Compiler.ignored`, and a keyword draft 2020-12
  defines is not registered.

- A schema whose `$schema` names its own meta-schema, passed among `documents`, is read through
  the meta-schema's `$vocabulary`: `compile_schema(..., vocabularies={uri: {name: Keyword}})`
  reads each vocabulary outside draft 2020-12's through the keywords registered for it. A
  required vocabulary no caller registers is refused with `UnsupportedDialect` naming it, as
  draft 2020-12 has an implementation refuse it (section 8.1.2); an optional one's keywords stay
  annotations; and a dialect leaving out core, applicator, unevaluated or validation is refused,
  since the compiler would assert keywords it makes annotations. `dialect` answers which keywords
  a schema's meta-schema registers. The suite reads no difference.

- The recipes hold "a number that is finite": `{"type": "number"}` admits `1e400`, which
  `json.loads` reads as infinity, and the float range as bounds is the decided "finite", a bounded
  number `subset` of it and a plain one `not_subset`.

- The README names the schemas pydantic's `model_json_schema()` emits, as the MCP Python SDK and
  FastMCP publish a tool's, as compiling as written, which the suite holds, and counts the
  recipes, eight.

- `constraints.txt` holds the tested set, every dependency at the lock's version, as
  `uv export --locked --no-dev --no-emit-project --no-hashes` writes it, and a test holds its pins
  to the lock's. The README says to pin the file at a release's tag, and carries the license
  under its title.

## [0.0.5] - 2026-11-22

A release of one reading and one wording, on valgebra 0.0.32: a schema read over another
record's keys, so a step's result is asked against a later step's input in one inclusion, and a
failure naming each pattern in the schema's own text. Every case of the suite gets the verdict
it got, and the corpus and containment studies read no difference on 0.0.32.

### Added

- `renamed(schema, names)` reads a schema over another record's keys: its members, each key `k`
  written as `names[k]`, so a step's result is asked against a later step's input written over
  other names in one inclusion. It renames what `properties`, `required`, `dependentRequired`,
  `dependentSchemas`, `dependencies`, an object `const` or `enum` and a `propertyNames` list
  name, through `allOf`, `anyOf`, `oneOf`, `not` and `if`, and leaves a property's value, an
  item and a definition as written; a keyword naming keys by a pattern or a reference reaching
  the renamed schema is refused. With valgebra 0.0.32 a result whose two keys agree reads
  `subset` below an input whose `if` reads that agreement.
- `Compiler.reworded(failure)` names each pattern a failure names in the schema's text,
  `a string matching '^[a-f0-9]{24}$'` where valgebra names the text it was given, the pattern
  unanchored and its classes written out; `Compiler.patterns` holds the texts. A part a
  lookahead is read as, and a text two patterns translate to, are named as valgebra gave them.

### Changed

- valgebra is required from 0.0.32, which asks a meet holding a union as its clauses once every
  other reading declines: a result whose `oneOf` pairs two keys is `subset` of an input whose
  `if` reads the pair, read over the result's keys. The suite, corpus and containment studies
  read no difference on it.

## [0.0.4] - 2026-11-21

A release of three readings, on valgebra 0.0.31: what a member holds at a path inside a schema, a
`propertyNames` spelling its names out as the record of those keys, and a conjunction drawn
merged. Every case of the suite gets the verdict it got, and the corpus disagrees with the
`jsonschema` package on the same 13 values; the containment study decides 65 questions more, 29
as the suite labels them and 36 against labels the `jsonschema` package's validator for the
draft shows wrong.

### Added

- A page follows a schema from its document to its two answers, membership and inclusion, with a
  diagram for each step: what the compiler reads, what valgebra decides, and where a keyword
  read as a predicate leaves a relation `undecided`.

- `Compiler.below(path)` returns the values a member of the root holds at a path of keys and
  `ITEM`, any element of an array, read through every keyword that narrows them and a `$ref`
  resolved against the base URI it sits under: an upper bound, holding every value a member holds
  there. A consumer reading one field's schema itself, as through `properties` alone or a `$ref`
  from the document's root, reads less, or another resource's schema.

### Fixed

- `Sampler` draws a conjunction merged keyword by keyword: an `allOf` with the schema around it,
  an `anyOf` or `oneOf` branch with its siblings, and a reference's target with the keywords
  beside it, `properties` met key by key, `required` united, `type` keeping the kinds both name
  and each bound the tighter. A member's `properties` replaced the outer schema's, so a record an
  `allOf` narrows drew no member. A required key `properties` does not name is drawn from
  `additionalProperties`, a pattern holding a group, an alternation or `.` is drawn inside it,
  and a schema naming no `type` draws the container kind its keywords read beside the scalars.

### Changed

- The documentation site is built by Zensical, Material for MkDocs' maintained successor, from
  `mkdocs.yml` as written under `zensical build --strict`: its own search, the redirects from
  each page's former address, `llms.txt` and `llms-full.txt`, the Mermaid diagrams and the API
  reference through the mkdocstrings Python handler. No page moves.

- A `propertyNames` spelling its names out, an `enum`, a `const`, or an `anyOf` or `oneOf` of
  them, compiles to the closed record of those keys, each optional, rather than to an opaque
  predicate: `{"propertyNames": {"enum": ["k", "j"]}}` is `subset` of the object whose
  `properties` are `k` and `j` with `additionalProperties: false`, and the converse too, where
  both read `undecided`. Membership is unchanged; the suite's `propertyNames` cases going
  through an opaque predicate fall from 7 to 0 in drafts 2020-12, 2019-09, 07 and 06.

- The package requires valgebra 0.0.31 or later, which counts a record's keys under
  `minProperties` and `maxProperties`: `{"propertyNames": {"enum": ["k", "j"]}, "minProperties":
  2}` is `subset` of the object requiring `k` and `j`, and `{"required": ["k"], "maxProperties":
  1}` of the closed record of `k`, where both read `undecided`. The suite and corpus studies
  read no difference. The containment study decides 65 questions more, a proof and 64
  refutations, 36 of them against the suite's labels: 35 in draft 4 stand on a `const`, which
  draft 4 does not have, and one in draft 2020-12's `unsatisfiable/dynamicRef.json` on
  `{"bar": {"baz": {}}}`, which the meet it labels empty holds.

## [0.0.3] - 2026-11-19

A release of the dependency range: the compiler is 0.0.2's, and every published count is the one
0.0.2 recorded, read again on valgebra 0.0.30.

### Changed

- The package requires valgebra 0.0.30 or later, with no upper bound: a valgebra release
  installs beside this package the day it is published, with no release of this package.

## [0.0.2] - 2026-11-18

A release of the user guide, with no change to the compiler: every schema compiles to the set
0.0.1 compiled it to, and every published count is the one 0.0.1 recorded.

### Added

- The user guide is published at <https://ppigazzini.github.io/valgebra-jsonschema/>, with
  `llms.txt` and `llms-full.txt` for a reader that is not a browser, and the API reference read
  from the package's docstrings.
- A recipes page does five tasks end to end: a model's tool call checked against the schema it
  was shown, a schema change checked before release, a schema split across documents, files
  checked against a schema, and what a schema asserts, keyword by keyword.

### Changed

- The package's `Documentation` link and the README's links go to the published guide. Each
  page's address is its topic, `/mcp/` and `/compiler/`, and an address the site has served
  before answers with a page that sends the reader on.
- The package requires valgebra 0.0.29 and below 0.0.30, whose release changes no answer of
  0.0.28.

## [0.0.1] - 2026-11-17

### Added

- `compile_schema` reads JSON Schema drafts 2020-12, 07, 06 and 04 into valgebra's sets over
  the values `json.loads` returns, and raises `Unsupported` naming a keyword it does not read.
- Draft 2019-09 reads through `upgrade`, and a document naming any other dialect raises
  `UnsupportedDialect`, a kind of `Unsupported`, whose message says it is not supported.
- A `$ref` resolves against the base URI it sits under: an embedded `$id` starts a resource,
  and a reference names a resource of the document by its URI, then a schema in it by a JSON
  pointer or an `$anchor`. An older draft's `$id` fragment that is a plain name reads as the
  `$anchor` it names. A URI two schema objects of one document claim, and an anchor two of one
  resource set, name neither, and a `$ref` or `$dynamicRef` naming one is refused, as draft
  2020-12 asks for an error (sections 8.2.2 and 9.1.2).
- `compile_schema(schema, documents={uri: document})` takes the documents a reference may name
  beside the one compiled, and `Sampler` takes them too. Each is a resource at its URI, read
  in its own dialect or, declaring none, in the compiled document's; one in a dialect not read
  is refused only where a reference names it, and no document is fetched. The compiled
  document names its own URI throughout a compile, as draft 2020-12 makes the root's `$id` its
  canonical URI (section 9.1.1), so a document supplied at that URI is not read.
- `$dynamicRef` reads the dynamic scope across every document: where its target sets a
  `$dynamicAnchor` of its fragment's name, it names the outermost schema object of the scope
  that sets one (draft 2020-12, sections 7.1 and 8.2.3.2), and `$dynamicAnchor` names its
  schema object as `$anchor` does. Draft 2019-09's `$recursiveAnchor: true` on a resource's
  root is a dynamic anchor with no name, and its `$recursiveRef: "#"` the `$dynamicRef: "#"`
  that reads it, as the draft 2020-12 release notes say the two pairs agree.
- `unevaluatedProperties` and `unevaluatedItems` are read on each case of which in-place
  subschemas hold, as the object group or the array that leaves the keys or items nothing
  evaluates there to the subschema.
- `patternProperties` up to four patterns, and a `propertyNames` of words, are clauses over keys
  narrowed by a pattern, so a relation reads them. `propertyNames: true` names every key, and
  `propertyNames: false` none, so it admits the empty object alone.
- A `pattern` opening with lookaheads, `^(?!A)(?=C)B`, and one tempering its dot,
  `^((?!A).)*$`, are the sets they denote, meets of patterns with complements, which a
  relation reads. Any other lookaround is outside valgebra's dialect.
- A property name ending in `?` is that name. valgebra's record literal reads the suffix as
  "optional", so such a key is written with one more and, where it is required, met with its
  presence, which a `TypedDict` names whole.
- `uniqueItems` is one predicate in every schema, and a fractional `multipleOf` one per step,
  so a schema holding either is proved below itself.
- `oneOf` leaves out the complement of a branch valgebra proves disjoint from another, which
  holds none of its values: each branch is spelled once per branch it may meet.
- A schema past valgebra's node limit with keys read by predicate reads each `oneOf` as its
  union met with a count of the branches that hold, and each reference to a definition that
  does not reach itself through the definition's own set: membership stays exact, and a
  relation reading inside those parts declines. `compile_with_fallbacks` is the cascade
  `compile_schema` and `Sampler` share.
- `constants(schema)` lists the values a schema spells out with `const`, `enum`, or an `anyOf`
  or `oneOf` of them, and such a schema lies inside another exactly where each value is a
  member of it, over a predicate as well.
- NaN is a value of no schema, since JSON has none (RFC 8259 §6). An infinity is a number,
  as `json.loads` reads one past the float range.
- `read_tool` reads an MCP server's tool listing into its two contracts.
- `assert_format=True` reads `date`, `duration`, `ipv4`, `uuid`, `date-time`, `time`, `email`,
  `hostname` and `ipv6` as assertions, and refuses any other `format`. It is off by default.
- The package requires valgebra 0.0.28 and below 0.0.29, since a `0.0.x` minor of valgebra
  is a breaking release here: each is taken by a release of this package, with its suite run on
  it.
- Measured on this release, each figure in [the results page](https://ppigazzini.github.io/valgebra-jsonschema/results/): the
  official JSON-Schema-Test-Suite passes the 1393 draft 2020-12 cases it runs and the 1256 of
  2019-09, each skipping the five that name a custom meta-schema, and every case of drafts 07,
  06 and 04, 929, 841 and 618. 9486 of JSONSchemaBench's 9558 schemas compile, and membership
  differs from the `jsonschema` package's on 13 of 404720 values, each a reading the ledger
  records. Of the containment test suite's 10890 questions, 7048 are proven, 3560 refuted,
  246 undecided and 36 refused.

[Unreleased]: https://github.com/ppigazzini/valgebra-jsonschema/compare/v0.0.23...HEAD
[0.0.23]: https://github.com/ppigazzini/valgebra-jsonschema/compare/v0.0.22...v0.0.23
[0.0.22]: https://github.com/ppigazzini/valgebra-jsonschema/compare/v0.0.21...v0.0.22
[0.0.21]: https://github.com/ppigazzini/valgebra-jsonschema/compare/v0.0.20...v0.0.21
[0.0.20]: https://github.com/ppigazzini/valgebra-jsonschema/compare/v0.0.19...v0.0.20
[0.0.19]: https://github.com/ppigazzini/valgebra-jsonschema/compare/v0.0.18...v0.0.19
[0.0.18]: https://github.com/ppigazzini/valgebra-jsonschema/compare/v0.0.17...v0.0.18
[0.0.17]: https://github.com/ppigazzini/valgebra-jsonschema/compare/v0.0.16...v0.0.17
[0.0.16]: https://github.com/ppigazzini/valgebra-jsonschema/compare/v0.0.15...v0.0.16
[0.0.15]: https://github.com/ppigazzini/valgebra-jsonschema/compare/v0.0.14...v0.0.15
[0.0.14]: https://github.com/ppigazzini/valgebra-jsonschema/compare/v0.0.13...v0.0.14
[0.0.13]: https://github.com/ppigazzini/valgebra-jsonschema/compare/v0.0.12...v0.0.13
[0.0.12]: https://github.com/ppigazzini/valgebra-jsonschema/compare/v0.0.11...v0.0.12
[0.0.11]: https://github.com/ppigazzini/valgebra-jsonschema/compare/v0.0.10...v0.0.11
[0.0.10]: https://github.com/ppigazzini/valgebra-jsonschema/compare/v0.0.9...v0.0.10
[0.0.9]: https://github.com/ppigazzini/valgebra-jsonschema/compare/v0.0.8...v0.0.9
[0.0.8]: https://github.com/ppigazzini/valgebra-jsonschema/compare/v0.0.7...v0.0.8
[0.0.7]: https://github.com/ppigazzini/valgebra-jsonschema/compare/v0.0.6...v0.0.7
[0.0.6]: https://github.com/ppigazzini/valgebra-jsonschema/compare/v0.0.5...v0.0.6
[0.0.5]: https://github.com/ppigazzini/valgebra-jsonschema/compare/v0.0.4...v0.0.5
[0.0.4]: https://github.com/ppigazzini/valgebra-jsonschema/compare/v0.0.3...v0.0.4
[0.0.3]: https://github.com/ppigazzini/valgebra-jsonschema/compare/v0.0.2...v0.0.3
[0.0.2]: https://github.com/ppigazzini/valgebra-jsonschema/compare/v0.0.1...v0.0.2
[0.0.1]: https://github.com/ppigazzini/valgebra-jsonschema/releases/tag/v0.0.1
