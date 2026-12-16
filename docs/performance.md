---
description: What compiling, checking and relating a schema cost, how to count it, how to write a schema that is cheap to check, how the speed is made, and what is measured and not taken.
---

# Performance

A schema is compiled once and then asked. The compile is Python, and reads the document; a check
is valgebra's walk of one value, in Rust, and calls Python only for a keyword read by
[a predicate](compiler.md#opaque-keywords). So a program spends little by compiling each schema
once, and a schema is cheap to check where no keyword of it is a predicate.

The counts here are instructions, read on CPython 3.15 with valgebra 0.0.41. They move with the
interpreter and the release, so read them against each other. The
[release notes](changelog.md) give what a version changed.

## Counting a call

```bash
count() {  # count SETUP CALL: the instructions of one call
  for n in 200 1200; do
    PYTHONHASHSEED=0 setarch -R valgrind --tool=cachegrind --cache-sim=no \
      --cachegrind-out-file=/dev/null python -c "
from valgebra_jsonschema import compile_schema
$1
for _ in range($n): $2" 2>&1 | grep -oE 'refs: +[0-9,]+' | tr -dc '0-9\n'
  done | paste -sd' ' | awk '{ print ($2 - $1) / 1000 }'
}
count 's = compile_schema({"type": "integer", "minimum": 0})' 's.is_valid(5)'
```

It needs valgrind on Linux. Two runs of unequal length leave the process's start out of the
difference, which holds where the two start alike: one hash seed and no address randomization.
A loaded machine reads the same count as an idle one. A time is read in environments taking
turns, as [the releasing
page](https://github.com/ppigazzini/valgebra-jsonschema/blob/main/docs/dev/releasing.md#before-the-bump)
says.

## Spending less

**Compile once and hold the set.** Compiling an object of two properties costs 164,000
instructions and checking a value against it 1,836. A process compiles at its start, at module
level or behind `functools.cache`.

**Ask one `Compiler` every question about one document.** It keeps what it read: where each
reference points, the sets built, the pairs of branches compared. Reading what eight keys hold
with `below` takes 360,000 instructions on one compiler and 587,000 on a new one for each key.

**Write a keyword so a set reads it.** A predicate runs Python for each value it is asked.

| Schema | Value | Instructions a check |
|---|---|---:|
| `{"type": "number", "multipleOf": 2}` | `6` | 1,771 |
| `{"type": "number", "multipleOf": 0.5}` | `6.5` | 3,214 |
| `{"type": "number", "multipleOf": 0.01}` | `6` | 2,373 |
| `{"type": "number", "multipleOf": 0.01}` | `6.25` | 32,434 |
| an array, `contains` integers | `[1, "a", 2]` | 1,839 |
| the same, `"minContains": 2` | `[1, 2, 3]` | 3,237 |
| the same, `"minContains": 2` | `[1, "a", 2]` | 8,363 |

- A step that is an integer, or a half of one as `0.5` and `2.5`, is a set. Another fraction is
  compared in exact rationals, which costs ten times as much on a number with a fraction. An
  amount of money held in integer cents is a set.
- `minContains` past one is counted in Python, except on a list whose every item is in `contains`.

**Keep the items of a `uniqueItems` plain.** Strings and numbers are compared as they are. A
boolean, an array or an object is given a key first, since JSON tells `true` from `1` and Python
does not.

| Twelve items under `uniqueItems` | Instructions a check |
|---|---:|
| strings | 9,650 |
| integers | 9,978 |
| integers and a boolean | 17,244 |
| objects of one integer | 99,425 |
| objects of one array | 170,291 |

Where an object has an `id`, an array of the ids is checked for a tenth of what the objects cost.

**Name a key in `properties` where it is known, and give patterns few value schemas.** A named key
is one lookup. A `patternProperties` matches each key against the patterns, and patterns whose
value schemas are equal are read as one.

| An object of ten keys | Instructions a check |
|---|---:|
| ten names in `properties` | 3,009 |
| one pattern | 17,589 |
| five patterns, one value schema | 20,939 |
| five patterns, four value schemas | 73,125 |
| 400 patterns, one value schema | 1,007,800 |
| 400 patterns, four value schemas | 1,803,300 |

**Tell the branches of a `oneOf` apart by a required `const`.** valgebra then proves them disjoint,
and a check goes to the one the value names. Where the branches cannot overlap, `anyOf` is the
same set and compiles for half as much, since nothing asks whether two of them meet.

| Eight object branches | Instructions to compile | To check |
|---|---:|---:|
| `anyOf`, a required `const` in each | 1,163,000 | 2,791 |
| `oneOf`, a required `const` in each | 2,234,000 | 2,792 |
| `oneOf`, nothing telling them apart | 3,936,000 | 9,250 |

**State `type` beside a keyword.** `{"minimum": 0}` admits every string, and a check reads that
too: 1,874 instructions, where 1,652 with `"type": "integer"`. Beside `items`, the `type` tells
`uniqueItems` which repeats a list may hold, which every `oneOf` around it reads.

**Write a schema in draft 2020-12.** An older document is written again in it before it compiles:
206,000 instructions for the object above in draft-07, where 164,000.

## How the speed is made

Each technique changes how a set is built or asked, and never the set. A test holds the cheap
reading to the one it stands for, or counts the work it leaves out. Each lives in
`valgebra_jsonschema/schema.py` and its tests in `tests/test_schema.py`, where no other file is
named.

### Checking a value

- **A set stands beside each predicate.** valgebra asks a union's sets before its predicate, so a
  value the set settles calls no Python: a list of one item under `uniqueItems`, and a list whose
  every item is in `contains` (`_distinct`, `_contains`,
  `TestWhatAPredicateLeavesDecided`). The first takes half the time the predicate alone
  does, and the second a third.
- **A predicate gives way to the set it computes**, where one exists for that argument: a
  `multipleOf` in halves, a `minContains` of one, a `maxContains` of zero. `3.5` against a step of
  `0.5` is checked in a tenth of the time.
- **Plain values are compared as themselves.** Where each item is exactly a `str`, `int`, `float`
  or `None`, Python's equality is JSON Schema's, so a set of the items answers `uniqueItems`
  (`_PLAIN`, `_unique`). Twelve integers take a third of the time that a key for each takes.
- **A key tags only what needs a tag.** `json_key` returns a plain value as its own key, and an
  object of plain values as its pairs, so only a boolean, an array and an object are wrapped
  (`test_a_value_s_key_is_equal_to_its_equals_alone` in `tests/test_properties.py`). Three
  integers take 0.57 of the time.
- **A count maps the check.** `sum(map(set.is_valid, items))` runs no generator frame for an item
  (`_counted`).
- **Keys that take one schema are one set of keys.** Patterns with equal value schemas are joined,
  so a key is asked once for each value schema and not once for each pattern (`_object_by_each`,
  `test_patterns_of_one_value_schema_split_the_keys_once`). Ten keys against five patterns take a
  fifth of the time that a predicate over the patterns takes.
- **A keyword's scope is read off the value's type.** `minItems` admits every value that is no
  array. Its guard complements the bare `list` and not the list of JSON values, which agree inside
  the universe, so no item is read to learn that a value is an array (`FAMILIES`,
  `Compiler.guard`, `test_a_keyword_admitting_every_value_compiles_to_the_universe`). `{"minItems": 1}` over 100,000 records takes a ninth of the time.
- **A kind another set implies is not met again.** `items` compiles to a list whose every item is a
  JSON value, so the `array` a `type` names adds nothing to it, and an item is read once
  (`_implied`, `test_a_schema_of_one_kind_lies_inside_the_kind`).
- **The bounds on a number are one interval.** `minimum`, `maximum` and their exclusive forms are
  one group, so a number is compared with one interval a kind and not once a keyword (`_bounds`,
  `TestOrderBounds`). `50.5` between two bounds takes three quarters of the time.

### Compiling a schema

- **What is built from text alone is kept for the process**: a string, a number, a pattern, its
  translation, a format's language, a reference joined to a base. Each is a least-recently-used
  cache of 4,096 entries around a function of that text (`_literal_set`, `_number_set`, `_regex`,
  `_ecma`, `_language`, `_joined`, `test_a_pattern_named_at_many_keys_is_translated_once`). A
  number's cache is typed, since `1` and `1.0` hash alike. JSONSchemaBench names 17,958 patterns,
  2,369 of them distinct.
- **A set with no argument is built once**, and one for each kind of item once a kind (`_distinct`,
  `_twice_each`).
- **An `enum` of strings is one `Literal`**, where the union of each string's set has the same
  normal form (`_strings_set`, `test_an_enum_of_strings_is_one_literal_of_them`). Eight strings
  take a fifth of the time.
- **A meet or a union of one set is that set** (`_body`, `_type`). valgebra copies a lone operand,
  and most schema objects hold one keyword. The corpus compiles in 0.90 of the time.
- **Two branches of a `oneOf` are compared once.** `exactly_one` leaves out the complement of a
  branch proved disjoint, so a `oneOf` nested in its own branches stays small
  (`test_a_one_of_nested_in_its_disjoint_branches_stays_under_the_node_bound`), and `_meets` keeps
  each answer by the two sets, which hash and compare by their normal form, so equal sets built
  apart ask once (`test_a_one_of_written_twice_asks_once_whether_its_branches_meet`).
  `cityjson.min.schema.json` asks 58,656 pairs, 728 of them distinct.
- **Two branches that share a small value are known to meet.** A meet that is not empty can be the
  longest for valgebra to read, so `_meets` tries `{}` and `[{}]` first (`SAMPLES`,
  `test_a_pair_holding_one_sample_meets_with_valgebra_not_asked`). A branch of objects naming a
  required key holds neither and is not tried: the first value a set is asked of has valgebra build
  what its walk reads (`Compiler.may_hold_a_sample`). None is tried once a predicate stands that
  compiles its subschema when first asked
  (`test_a_predicate_compiling_its_subschema_when_asked_is_tried_on_no_sample`). `travis.json`
  compiles in 0.45 of the instructions, and `pyrseas-0.8.json`, whose patterns are built for the
  trial, in 1.04.
- **A schema and its body are read in one pass.** A `oneOf` branch is used whole and complemented
  without the universe, and two passes would compile one nested d deep 2ᵈ times
  (`Compiler.compile_with_body`).
- **A set beside a predicate holds only what its siblings admit.** Every relation and every `oneOf`
  around `uniqueItems` reads the repeated lists it leaves out, so it leaves out those of the kinds
  `items` names (`_repeating`, `test_a_list_of_any_items_may_repeat_one` in
  `tests/test_properties.py`). `sarif-2.1.0.json` compiles in 0.67 of the instructions that leaving
  out every kind takes.
- **A reference is followed once.** Where one points from each base (`_locate`), which references a
  subtree holds (`test_a_chain_of_references_reads_each_subtree_once`), the root's draft, nesting
  and dialect (`test_a_root_compiled_again_as_a_target_is_read_once`), and the walk to a failure's
  location (`test_a_location_is_walked_once_a_compiler`) are each read once a compiler.
- **A path is read once a step.** `below` reads each reference's target once a step under one
  dynamic scope, however many branches reach it, so a chain of n definitions each applying the
  next twice costs n readings and not 2ⁿ
  (`test_below_reads_each_schema_once_a_step_however_many_paths_reach_it`).
- **The dynamic scope is kept only where a `$dynamicRef` needs it.** A document is compiled without
  it, and again with it where two schema objects set the anchor a reference names
  (`_keep_the_dynamic_scope`).
- **A fallback keeps what the way before it read.** A schema past valgebra's limit is read up to
  three ways. `Compiler.replace` hands on what the document alone decides
  (`test_each_fallback_reads_the_root_and_its_references_once`), and a way that would be refused
  at the same node is passed over, which a property recording each read of the flag tells
  (`Compiler.by_clauses_read`,
  `test_a_way_the_refused_compile_cannot_tell_apart_is_passed_over`). `cityjson.min.schema.json`
  compiles in 0.55 of the time.
- **A refusal comes before the work.** The nodes of an `enum` or a `const` are counted, by a bound
  first and one at a time only past it, before any is built (`_within_budget`, `TestNodeBudget`):
  50,000 integers are refused in 0.05 s and not 3.
- **A keyword is one lookup.** `_READS` maps each keyword to its group, or to none for an
  annotation, so only a keyword outside it is asked whether it is registered, refused or ignored.
  `upgrade` copies a keyword no draft changed with one lookup too (`_REWRITTEN`,
  `test_upgrade_rewrites_only_the_keywords_a_draft_changed_or_that_hold_subschemas`).
- **The common case is tested first.** A name that is ASCII holds no lone surrogate and is not
  scanned (`_field`), a product by the case of no condition is the other list
  (`test_a_product_by_the_case_of_no_condition_is_the_other_list_as_it_stands`), an empty base
  joins nothing (`test_a_document_naming_no_id_resolves_its_references_without_a_join`), a failure
  valgebra's walk made is searched for in no schema (`_NO_KEYWORD`), and names given to
  `assert_format` are sorted only to say which is wrong.
- **The nesting check keeps containers alone.** It reads a document a level at a time, and a scalar,
  most of a document, is read once and held nowhere (`_check_nesting`). It takes half the time.

### Relating two schemas

- **A meaning is a set wherever one spells it.** valgebra decides a relation between sets and reads
  no predicate, so each set written beside a predicate above decides relations as well as checks.
- **One question has one callable.** valgebra relates a predicate to itself alone, so
  `uniqueItems` is one function in every schema, a step one for each fraction, and a count of equal
  subschemas one while a schema holds it (`_unique`, `_multiples`, `Compiler.shared`,
  `test_two_schemas_asking_one_count_or_one_name_hold_one_predicate`).
- **A schema past valgebra's limit keeps its membership.** It is read by predicate, which costs
  relations and no answer about a value ([what is opaque](compiler.md#opaque-keywords)).

## Measured and not taken

- **Kinds read through the branches of `items`.** `uniqueItems` beside an `items` of `anyOf` leaves
  out a repeat of every kind. Reading the branches' kinds moves no schema of the corpus: with one
  kind left out in place of six, `travis.json` takes 4% fewer instructions.
- **A memo of the shapes checked**, by the identity of each schema object: 3.9% fewer instructions
  on `cloudformation.schema.json`, whose objects compile three times, and 1.0% more on the corpus
  without its heaviest schemas, whose objects compile once.
- **References that reach themselves, found in one pass** as strongly connected components. A
  subtree read under two base URIs is two nodes there and one here, so an answer could change.
- **The dynamic scope kept from the first walk.** It spares a schema with a `$dynamicRef` the walk
  that finds it, 12% of `below` there, and costs every document that duplicates an anchor.
- **Record splits alone for `patternProperties`**, with no cells for a few patterns. A check against
  one or two patterns takes twice as long, and five of 16,624 relations are lost.
- **A typed number without its kind**, which its bounds imply. A float takes 14% fewer instructions
  and a refused string 12% more, and fifteen of 6,000 drawn pairs lose their answer.
