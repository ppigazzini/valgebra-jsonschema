---
description: What compiling, checking and relating a schema cost, how to count it, how to write a schema that is cheap to check, how the speed is made, and what is measured and not taken.
---

# Performance

A schema is compiled once and then asked. The compile is Python, and reads the document; a check
is valgebra's walk of one value, in Rust, and calls Python only for a keyword read by
[a predicate](compiler.md#opaque-keywords). So a program spends little by compiling each schema
once, and a schema is cheap to check where no keyword of it is a predicate.

The counts here are instructions, read on CPython 3.15: the tables on valgebra 0.0.46, and the two
counts of a technique on one valgebra, 0.0.41 or later. They move with the interpreter and the
release, so read them against each other. The [release notes](changelog.md) give what a version
changed.

## Counting a call

```bash
count() {  # count SETUP CALL [CALLS]: the instructions of one call, over 1,000 or as many as given
  local calls=${3:-1000}
  for n in $((2 + calls / 5)) $((2 + calls / 5 + calls)); do
    PYTHONHASHSEED=0 setarch -R valgrind --tool=cachegrind --cache-sim=no \
      --cachegrind-out-file=/dev/null python -c "
import json
from valgebra_jsonschema import compile_schema
$1
for _ in range($n): $2" 2>&1 | grep -oE 'refs: +[0-9,]+' | tr -dc '0-9\n'
  done | paste -sd' ' | awk -v calls="$calls" '{ print ($2 - $1) / calls }'
}
count 's = compile_schema({"type": "integer", "minimum": 0})' 's.is_valid(5)'
count 's = json.load(open("travis.json"))' 'compile_schema(s)' 4
```

It needs valgrind on Linux. Two runs of unequal length leave the process's start out of the
difference, which holds where the two start alike: one hash seed and no address randomization.
A loaded machine reads the same count as an idle one. Where objects lie in memory moves a check of
some 2,000 instructions by up to a tenth, as a class added to the package and never used does, so
a smaller difference between two such checks says nothing. A time is read in environments taking
turns, as [the releasing
page](https://github.com/ppigazzini/valgebra-jsonschema/blob/main/docs/dev/releasing.md#before-the-bump)
says.

A file named here is a document of JSONSchemaBench, which `tools/corpus.py` fetches. "The sample"
is every 29th of them by path, 327 documents with `cityjson` left out, each compiled once.

## Spending less

**Compile once and hold the set.** Compiling an object of two properties costs 106,000
instructions and checking a value against it 1,800. A process compiles at its start, at module
level or behind `functools.cache`.

**Ask one `Compiler` every question about one document.** It keeps what it read: where each
reference points, the sets built, the pairs of branches compared, the parts of a schema object
`located` asks a value of, the locations `at` walked that enter no reference's target twice. Each is
bounded by the document, whatever values are asked about: a location through a recursion is walked
again each time. Reading what eight string keys, each under a `maxLength`, hold with `below` takes 408,000
instructions on one compiler and 732,000 on a new one for each key, and naming with `located` the
keyword a `filter` of two branches fails for four values takes 949,000 on one compiler and 1,458,000
on a new one for each value: a compiler reads its whole document once, to refuse one that names an
older draft inside.
A compiler answers one thread at a time, since a question compiles on stacks it holds: a server
answering in a pool of threads keeps one compiler a thread, in a `threading.local`, or a lock
around one.

**Write a keyword so a set reads it.** A predicate runs Python for each value it is asked.

| Schema | Value | Instructions a check |
|---|---|---:|
| `{"type": "number", "multipleOf": 2}` | `6` | 1,600 |
| `{"type": "number", "multipleOf": 0.5}` | `6.5` | 3,100 |
| `{"type": "number", "multipleOf": 0.01}` | `6` | 2,200 |
| `{"type": "number", "multipleOf": 0.01}` | `6.25` | 10,900 |
| an array, `contains` integers | `[1, "a", 2]` | 1,800 |
| the same, `"minContains": 2` | `[1, 2, 3]` | 3,100 |
| the same, `"minContains": 2` | `[1, "a", 2]` | 8,200 |

- A step that is an integer, or a half of one as `0.5` and `2.5`, is a set. Another fraction is
  compared in exact integers, which costs four times as much on a number with a fraction. An
  amount of money held in integer cents is a set.
- `minContains` past one is counted in Python, except on a list whose every item is in `contains`.

**Keep the items of a `uniqueItems` plain.** Strings and numbers are compared as they are. Arrays
and objects are compared pair by pair while they are 24 or fewer, and given a key each past that,
since JSON tells `true` from `1` and Python does not.

| Twelve items under `uniqueItems`, in an array | Instructions a check |
|---|---:|
| strings | 11,400 |
| integers | 11,800 |
| eleven integers and `true` | 18,400 |
| objects of one integer, `{"a": 0}` | 45,500 |
| objects of one array, `{"a": [0]}` | 57,700 |

Where an object has an `id`, an array of the ids is checked for a quarter of what the objects cost.

**Name a key in `properties` where it is known, and let patterns open differently.** A named key
is one lookup. A `patternProperties` matches each key against the patterns. Patterns whose value
schemas are equal are read as one, and so are patterns no key can share: `^a` and `^b` open with
different texts, where `a` and `b` found anywhere both match `ab`.

| An object of the ten keys `a0` to `j9`, each holding a string | Instructions a check |
|---|---:|
| ten names in `properties` | 3,000 |
| one pattern, `^a` | 11,900 |
| five patterns, `^a` to `^e`, one value schema | 37,700 |
| five patterns, `^a` to `^e`, four value schemas | 40,600 |
| five patterns, `a` to `e`, four value schemas | 91,500 |
| 400 patterns, `^x000` to `^x399`, one value schema | 2,319,000 |
| 400 patterns, `^x000` to `^x399`, four value schemas | 2,328,000 |

**Tell the branches of a `oneOf` apart by a required `const`.** The schema's text then shows them
disjoint, and a check goes to the one the value names. Where the branches cannot overlap, `anyOf`
is the same set and compiles for two thirds as much, since nothing asks whether two of them
meet.

| Eight object branches of one or two keys | Instructions to compile | To check a value of the sixth |
|---|---:|---:|
| `anyOf`, a required `const` in each | 746,000 | 2,500 |
| `oneOf`, a required `const` in each | 1,091,000 | 2,500 |
| `oneOf`, a required key of its own in each | 2,085,000 | 6,400 |

Closing the objects tells them apart too, where no two name a key alike: `"additionalProperties":
false` on eight objects of one optional key each is checked in 3,800 instructions.

**State `type` beside a keyword.** `{"minimum": 0}` admits every string, and a check reads that
too: 1,700 instructions, where 1,500 with `"type": "integer"`. Beside `allOf`, `anyOf`, `oneOf` and
`not`, one `type` serves every branch that names none. Beside `items`, the `type` tells
`uniqueItems` which repeats a list may hold, which every `oneOf` around it reads.

**Write a schema in draft 2020-12.** An older document is written again in it before it compiles:
126,000 instructions for the object above in draft-07, where 106,000.

## How the speed is made

Each technique changes how a set is built or asked, and never the set. A test holds the cheap
reading to the one it stands for, or counts the work it leaves out. Each lives in
`valgebra_jsonschema/schema.py`, unless its name carries another module, as `patterns.search`
does, and its tests in `tests/test_schema.py`, where no other file is named.

### Checking a value

- **A set stands beside each predicate.** valgebra asks a union's sets before its predicate, so a
  value the set settles calls no Python: a list of one item under `uniqueItems`, and a list whose
  every item is in `contains` (`_distinct_but`, `_contains`,
  `TestWhatAPredicateLeavesDecided`). The first takes half the time the predicate alone
  does, and the second a third.
- **A predicate gives way to the set it computes**, where one exists for that argument: a
  `multipleOf` in halves, a `minContains` of one, a `maxContains` of zero. `3.5` against a step of
  `0.5` is checked in a tenth of the time.
- **A fraction is compared in integers.** `multipleOf: 0.01` reads a number's shortest decimal as
  one integer over another and takes one remainder, with nothing reduced to lowest terms
  (`_multiples`). `6.25` takes 10,800 instructions, and 30,200 as a quotient of two `Fraction`s.
- **Plain values are compared as themselves.** Where each item is exactly a `str`, `int`, `float`
  or `None`, Python's equality is JSON Schema's, so a set of the items answers `uniqueItems`
  (`_PLAIN`, `_unique`). Twelve integers take a third of the time that a key for each takes. A
  boolean among them equals a number in Python alone, so it is set apart in the same pass
  (`test_a_boolean_beside_plain_items_is_no_number`): eleven integers and `true` take 18,100
  instructions, and 46,000 read as arrays and objects are.
- **A few items are compared before any is keyed.** A key costs a walk of its whole item, where
  two items most often part at their first difference. So up to 24 are compared pair by pair, and
  the keys settle a longer list and one holding an equal pair (`_COMPARED`,
  `test_items_are_one_json_value_however_many_stand_beside_them`). Twelve objects of one integer
  take 45,000 instructions, and 101,000 by their keys; twelve of one array 57,200, and 172,000.
- **A key tags only what needs a tag.** `json_key` returns a plain value as its own key, and an
  object of plain values as its pairs, so only a boolean, an array and an object are wrapped
  (`test_a_value_s_key_is_equal_to_its_equals_alone` in `tests/test_properties.py`). Three
  integers take 0.57 of the time.
- **A count maps the check.** `filterfalse(set.is_valid, items)` runs no Python frame for an item, and
  one walk of the complement reads the refused ones together (`_counted`). Among 300 numbers one of
  which is counted, that is 120,000 instructions, and a question for each of them 425,000.
- **No two branches are told by their complements.** A value outside every branch but one is in no two,
  so `oneOf` read by a function asks each complement once and the branches only of a value two
  complements refuse (`_in_one_at_most`). Sixty objects beside three branches take 368,000
  instructions, and 597,000 where the branches are asked first.
- **A test keeps its answers while a check runs.** Two keywords that count one schema's items ask
  everything below an item twice, and twice again at each level under it. A function around two
  more, or around the fixpoint that holds it, keeps each answer beside its part of the value until
  the outermost one returns (`_asked_once`, `Compiler.shared_beside`,
  `test_a_test_keeps_answers_where_two_stand_inside_each_other_below_it`). On valgebra 0.0.46, in a
  value twelve levels deep whose every level is a `contains` with a `maxContains` of itself, the
  count runs 78 times, and 4,095 with none kept. It is keyed by an object of its own and not by
  itself, which would leave each set to the collector and add 23% to a compile. A function around
  one other, or around none, asks as often as keywords are written and keeps nothing, which spares
  a count of counts 7% of its check.
- **Keys that take one schema are one set of keys.** Patterns with equal value schemas are joined,
  so a key is asked once for each value schema and not once for each pattern (`_object_by_each`,
  `test_patterns_of_one_value_schema_split_the_keys_once`). Ten keys against five patterns take a
  fifth of the time that a predicate over the patterns takes.
- **Patterns that open differently split the keys in one clause each.** A key two patterns match
  takes both their schemas, so n patterns split the keys 2ⁿ ways, or are met as a record each.
  Where the text each pattern opens with opens no other, no key is matched twice, and n clauses
  hold every matched key with one more for the rest (`_opening`, `_none_opens_another`,
  `_object_by_cells`, `test_patterns_sharing_no_key_are_told_by_their_openings`,
  `test_patterns_sharing_no_key_are_a_clause_each_and_one_for_every_other_key`). The ten keys
  above against `^a` to `^e` of four value schemas take 45,900 instructions, and 87,000 with a
  record each; the schema compiles in 586,000, and 1,408,000.
- **A keyword's scope is read off the value's type.** `minItems` admits every value that is no
  array. Its guard complements the bare `list` and not the list of JSON values, which agree inside
  the universe, so no item is read to learn that a value is an array (`FAMILIES`,
  `Compiler.guard`, `test_a_keyword_admitting_every_value_compiles_to_the_universe`).
  `{"minItems": 1}` over 100,000 records takes a ninth of the time.
- **A branch is read under the `type` around it.** A branch of `properties` that names no `type`
  admits every value that is no object, and a union of such branches is no union of records for
  valgebra to dispatch on. Beside a `type` those values are in no set the schema admits, so the
  branch leaves them out (`Compiler.confined`, `TestABranchUnderTheTypeAroundIt`). `"type":
  "object"` beside a `oneOf` of twenty branches told by a `const` admits an object in 3,200
  instructions and refuses one in 2,000, where the branches read alone take 56,800 and 28,100, and
  compiles in 3.45 million, where those take 9.86.
- **The universe is met once, and not where a sibling pins the kind.** The complement a `not` is
  holds values outside JSON, as a guard does. The schema object holding it is met with the JSON
  values for all of them together, and a `type`, `enum` or `const` beside it leaves that meet out
  (`Compiler.escape`, `Compiler.applied`, `TestTheUniverseIsMetOnce`). `{"type": "object", "not":
  {"required": ["zz"]}}` over fifty objects of a hundred integer keys takes 738,000 instructions,
  and 2,096,000 with the universe met in the `not`.
- **An `if` with no `else` is a union of two sets**, `~if | then`, and one with no `then` is `if | else`
  (`implies`, `test_a_branch_left_out_leaves_one_union`). Its three schemas are read as the branches of
  an `anyOf` are, under the `type` around them and with the universe met once (`TestAConditional`).
  An `allOf` of eight, each a `kind` told by a `const` and the key it requires, admits an object in
  20,400 instructions and refuses one in 11,600, where each `if` written as its two halves over the
  universe takes 37,500 and 25,900.
- **A kind another set implies is not met again.** `items` compiles to a list whose every item is a
  JSON value, so the `array` a `type` names adds nothing to it, and an item is read once
  (`_implied`, `test_a_schema_of_one_kind_lies_inside_the_kind`). A `pattern` or a length holds
  strings alone, and an `enum` the kinds of the values it lists, so `"type": "string"` beside either
  adds nothing (`test_a_kind_the_rest_implies_is_not_met`): `{"type": "string", "enum": ["a", "b",
  "c"]}` takes 1,070 instructions, and 1,210 with the kind met.
- **The lengths of one kind are one refinement of it.** `minLength`, `maxLength` and `pattern` are
  markers of one `Annotated[str, …]`, `minItems` and `maxItems` of one `list`, and `minProperties`
  and `maxProperties` of one `dict`, so a value's type is read once and its length once
  (`_of_length`, `test_the_keywords_of_a_kind_are_one_refinement_of_it`). A string under all three
  takes 1,280 instructions beside its `type`, and 1,680 as a set for each keyword; without a `type`,
  where each set is guarded, 1,830 and 2,730. An array of three strings between two lengths takes
  1,870, and 2,340.
- **The bounds on a number are one interval.** `minimum`, `maximum` and their exclusive forms are
  one group, so a number is compared with one interval a kind and not once a keyword (`_bounds`,
  `TestOrderBounds`). `50.5` between two bounds takes three quarters of the time.
- **A pattern is valgebra's to match, never `re`'s.** Its text is written again in valgebra's
  dialect (`patterns.search`), whose engine reads a text in time linear in its length. The
  `jsonschema` package searches with `re`, which backtracks: `o90939.json`'s
  `^([A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*)*)*$` refuses 18 letters and a `!` in
  252,000,000 instructions there, four times as many for each two letters more, and in 2,100
  here. 100,000 letters take 777,000
  (`test_a_pattern_re_backtracks_on_is_matched_in_time_linear_in_the_text`).

- **A pattern between its anchors is matched as itself, not searched for.** `^p$` finds a match in
  the strings `p` matches whole, so no text of any kind is written on either side of it
  (`patterns._found`, `test_a_pattern_between_its_anchors_is_matched_whole`). valgebra matches a
  string alike, and answers the first question a pattern is asked from fewer states: whether
  `^pcl_[0-9]+$` admits a string at all takes 23,000 instructions, and 1,410,000 with the search
  written around it; `^[a-z0-9]{1,63}$` 22,000, and 4,474,000. 1,834 of the 2,471 patterns
  JSONSchemaBench names are anchored at both ends, and 182 at one.

### Loading the package

- **A pattern few documents need is compiled where one is met.** Python compiles a regular expression
  in 250,000 to a million instructions. The ones that read a Script property, a group that sets flags,
  a range `ecma` wrote, the text an anchored branch opens with, a list of words and an older draft's
  anchor are held as their texts, and `patterns.expression` compiles each at its first use
  (`test_the_import_compiles_no_pattern_and_loads_no_module_few_documents_need`): the import takes 70.3
  million instructions beside valgebra's and annotated-types' own, and 73.7 with the six compiled in
  it. `expression` keeps what it compiled, since `re.fullmatch` of a text looks it up in 2,000
  instructions a call.
- **A module is not loaded for one name another holds.** The thread a check runs in is told by
  `_thread`, which the interpreter has loaded. `threading`, which reads the name from there, takes 4.2
  million instructions to load.

### Compiling a schema

- **Which definitions reach themselves is read in one walk.** The strongly connected components of the
  graph of references answer for every target the walk meets, and a target that names no other is
  answered with none (`Compiler._read_cycles`, `test_each_definition_is_walked_once`). A union of 100
  kinds of node, each with two children of the union, compiles in 31.6 million instructions, and 55.1
  million with a walk from each; two unions of 60 kinds naming each other in 45.5 million, and 87.4
  million. A list naming itself pays 3% more for the one walk.
- **A definition that names itself alone needs no walk.** It reaches itself, and one that names
  definitions already answered does not (`Compiler._reaches_itself`,
  `test_each_definition_is_walked_once`): a tree compiles in 204,000 instructions, and 214,000 with a
  walk for its one definition.
- **The first string of a pattern is read at the lengths that can answer**, each length once
  (`patterns.first`, `test_the_first_text_of_a_pattern_reads_no_length_twice`): none where more than 48
  characters are asked for, which no string read to 48 has. A repeated character is written as the one
  string of each length, and the strings of a join are held in one table. An array of unique strings of
  20 characters or more compiles in 2.2 million instructions, and 11.3 million with each table copied
  for each pair of lengths; of 100 characters or more in 0.7 million, and 185 million.
- **What a set writes out has a bound of its own**, `_VALUES` through every level, beside the bound at
  each (`Compiler.first`, `test_a_first_value_holds_so_many_values_at_most`). An array of unique grids
  of 64 rows of 64 numbers compiles in 1.9 million instructions, and 54 million with the 4,096 written.
- **What is built from text alone is kept for the process**: a string, a number, a pattern, its
  translation, a format's language, a reference joined to a base. Each is a least-recently-used
  cache of 4,096 entries around a function of that text (`_literal_set`, `_number_set`,
  `patterns._regex`, `patterns._text`, `_language`, `_joined`,
  `test_a_pattern_named_at_many_keys_is_translated_once`). A number's cache is typed, since `1`
  and `1.0` hash alike. JSONSchemaBench names 17,958 patterns, 2,369 of them distinct.
- **A set a schema repeats is built once**: the lists that repeat an item, once for each kind of
  item, and the whole of `uniqueItems`, once for each set of repeats (`_repeats`,
  `_distinct_but`,
  `test_the_set_of_unique_items_is_built_once_for_the_values_items_names`). `sarif-2.1.0.json`,
  which holds 97 `uniqueItems`, compiles in 119 million instructions, and 122 with the second built
  each time.
- **An `enum` of strings is one pattern of them**, which valgebra looks a value up in as it does in
  a table (`_strings_set`, `patterns.words`, `test_an_enum_of_strings_is_one_pattern_of_them`).
  Eight strings compile in 320,000 instructions, and 774,000 with a pattern each; a check takes
  1,150 either way, and as many for five hundred. The text lists them sorted, so one list of
  strings is one set whatever its order, and a set asked again is one asked before.
- **A meet or a union of one set is that set** (`_body`, `_type`). valgebra copies a lone operand,
  and most schema objects hold one keyword. The sample compiles in 742 million instructions, and
  788 with the copies.
- **A record is handed to valgebra once.** The entries of an object are one `Validator` of a
  `dict`, where a meet of that one record reads them and copies what it read (`_of_record`). Two
  keys take 11,300 instructions, and 16,500 as a meet.
- **The largest operand goes first.** valgebra takes the first operand of a meet or a union as it
  stands, and rebuilds each later one whose constants move to another place, a node at a time. So
  the set with the most nodes leads (`Compiler.all_of`, `Compiler.named`, `_patterns`,
  `test_the_largest_operand_is_handed_to_valgebra_first`). A compiled set's size is the count of
  schema objects in it, a reference counting as the set it names. The sample compiles in 742
  million instructions, and 805 in the order written; `sarif-2.1.0.json` in 119, and 218.
- **Equal sets are found by their size, then by their hash.** The patterns of equal value schemas
  are one set of keys. A set is compared only with those of its size, and where several are of one
  size a `dict` finds the equal ones: a hash reads a set once, and a comparison with each of the
  others reads it every time (`_patterns`,
  `test_equal_schemas_of_several_patterns_are_one_set_of_keys`).
  `strmprivacy.api.entities.v1.DataConnector.json` compiles in 46 million instructions, and 60 with
  each pair compared. A set alone in its size is never hashed.
- **A schema of one keyword is read at once.** A `type` or a `$ref` alone, or beside annotations, is
  the set kept for it and passes no table of groups (`Compiler._at_once`,
  `test_a_type_alone_is_the_set_kept_for_it`,
  `test_a_type_or_a_reference_alone_is_refused_as_beside_another_keyword`). The sample compiles in
  742 million instructions, and 819 with every schema read whole. A keyword outside the vocabularies,
  as `x-order`, is an annotation wherever one document holds it, so a compile reads it as one from the
  second `type` it stands beside
  (`test_a_keyword_outside_the_vocabularies_is_met_once_and_kept_as_an_annotation`): twenty strings
  holding one compile in 310,000 instructions, and 742,000 with each read whole.
- **A scalar under one refinement is read at once.** A `type` beside its lengths, its order bounds or
  a `pattern`, and an `enum` or a `const` of strings, is told by few values, so its set is kept for the
  process by them, and the object that writes them passes no table of groups (`Compiler._refined`,
  `test_one_refinement_of_a_scalar_is_read_at_once_and_kept`,
  `test_a_refinement_no_schema_may_hold_is_refused_in_the_words_of_its_keyword`). A tool of three
  parameters, a string of one character or more, an integer between two bounds and a list of strings,
  compiles in 178,000 instructions, and 268,000 with each read a keyword at a time; an object of twenty
  strings, each of one character or more, in 446,000, and 1,039,000. The first keyword held that tells a
  refinement names the one reader asked, and an object of none, as an `anyOf`, asks no reader
  (`test_a_reading_at_once_is_asked_of_the_objects_it_may_read`,
  `test_the_first_refinement_an_object_holds_tells_the_one_reader_asked`): twenty `anyOf` of a string
  or `null` compile in 1,083,000 instructions, and 1,224,000 with each reader's keywords compared.
- **An array or an object of one group is read with no table.** `items` beside `"type": "array"`, and
  `properties`, `required` and `additionalProperties` beside `"type": "object"`, are one group whose set
  lies inside the kind, so the set is the group's and no meet is asked for, or the group's met with the
  counts of its items or keys beside it (`Compiler._contained`,
  `test_an_array_or_an_object_of_its_own_keywords_is_the_set_of_their_group`). An object of twenty
  objects of two keys compiles in 1,570,000 instructions, and 1,906,000 read a keyword at a time; one of
  twenty lists of strings in 717,000, and 1,046,000; one of twenty under a `minItems` in 1,273,000, and
  1,618,000.
- **The text tells whether two branches of a `oneOf` meet.** A proof that two sets meet is the
  longest valgebra gives, and the schemas most often show it: one reads the kinds each branch
  admits, the keys it requires, the values it lists for a key, and which of seven small values,
  `{}`, `[]` and `[{}]` among them, it holds (`_Outline`, `Compiler.outline`, `Compiler.meeting`,
  `tests/test_outline.py`). "Apart" is a proof, and leaves a complement out; "meet" needs none,
  since it keeps a complement that changes no set. Over the 9,558 documents of JSONSchemaBench
  valgebra is asked of 520 pairs, and of 16,783 with no text read. `travis.json` compiles in 39
  million instructions, and 135; `pyrseas-0.8.json` in 13, and 69.
- **A key is matched against a pattern before two objects are compared.** A closed object refuses
  each key no pattern of it matches, so two objects are apart where one requires such a key. The
  match reads one string, and valgebra's proof both objects whole (`Compiler._matched_at`,
  `test_two_schemas_are_told_to_meet_or_apart_by_their_text`). `o37787.json` compiles in 33 million
  instructions, and 79 with valgebra asked.
- **No predicate runs while a schema compiles.** Trying a value on a set asks its predicates, and
  one under a fixpoint compiles its subschema when first asked. The text holds no set, so it is
  read and nothing runs (`test_a_predicate_is_run_on_no_value_while_a_schema_compiles`).
- **Many branches are told apart in one count.** Eight branches make 28 pairs. Where each requires
  one key and lists its own values for it, or each is of its own kind, the values or the kinds are
  counted once: no two share one where as many stand in their union as in all of them
  (`Compiler.apart`, `_disjoint`,
  `test_schemas_no_two_of_which_meet_are_told_by_one_count`). The sample compiles in 742 million
  instructions, and 748 pair by pair.
- **Strings are told apart by the texts they open with, sorted once.** Two strings that open with two
  texts differ where neither text opens the other, and among sorted texts one that opens another
  opens the next, so n branches of a `pattern` each take one sort where valgebra would read
  n(n - 1)/2 pairs (`_opens_with`, `_none_opens_another`,
  `test_a_one_of_of_many_patterns_asks_valgebra_of_no_pair`). Eight such branches compile in 596,000
  instructions, and 1,147,000 a pair at a time; 32 in 2.2 million, and 12.4.
- **Listed values are kept by what tells them apart.** One Python value is one type, equality and
  sign, so a table drops a value listed twice where a list compares it with each kept before it
  (`finite`, `test_the_values_listed_are_read_once_each_however_many_stand_beside_them`). An `enum`
  of 200 words is listed in 1.9 million instructions, and 50 value by value.
- **What one count reads of a key serves each pair after it.** Where the values do not part all the
  branches, the kinds of the value each gives the key part most pairs, with neither object read
  again (`Compiler.tag`, `Compiler.meeting`,
  `test_a_key_every_branch_requires_tells_two_apart_by_the_kinds_of_its_value`). `o48770.json`, a
  `oneOf` of 17 branches, compiles in 8.8 million instructions, and 12.7 with each pair read whole.
- **Closed objects of keys of their own meet at `{}` alone**, whatever their values are, so a
  `oneOf` of them is their union less `{}`: each branch is written once, where each less every
  other writes it once a branch. The keys are read as one list, a name or the text a pattern opens
  with, and no two open a key alike (`Compiler.share_no_key`, `_none_opens_another`,
  `test_closed_objects_of_keys_of_their_own_share_the_empty_object_alone`,
  `test_a_one_of_of_closed_objects_writes_each_branch_once`). Eight closed objects of one optional
  key each compile in 811,000 instructions, and 1,229,000 a pair at a time, and one is checked in
  3,600, and 6,400; `pyrseas-0.8.json` compiles in 13 million, and 39.
- **A question whose answer changes no set is not asked.** An empty clause of a record may stay:
  it holds no key. It is left out where the text shows it empty, and valgebra is not asked of the
  rest (`Compiler.holds_none`, `test_an_empty_clause_is_left_out_of_a_record_split_by_patterns`).
  `pyrseas-0.8.json` compiles in 13 million instructions, and 20 with the question; the sample in
  742, and 751.
- **A pair of sets is asked of once.** `exactly_one` leaves out the complement of a branch known
  disjoint, so a `oneOf` nested in its own branches stays small
  (`test_a_one_of_nested_in_its_disjoint_branches_stays_under_the_node_bound`), and `_meets` keeps
  each answer by the two sets, which hash and compare by their normal form, so equal sets built
  apart ask once (`test_a_one_of_written_twice_asks_once_whether_its_branches_meet`).
- **A document asks four undecided questions and no more.** An undecided one takes the longest, up to
  a second, and a pair left unasked keeps its complement, which changes no set
  (`test_a_one_of_is_one_set_however_many_questions_it_may_ask`). A value a branch lists by `enum` or
  `const` that both branches hold answers first, with no question. Sixteen properties, each a `oneOf`
  of a list of values and a `uniqueItems`, compile in 2 ms, and in 4.6 s with each pair asked; sixteen
  that list none in 1.8 s, as sixty-four do, and in 7.7 s. No document of JSONSchemaBench asks more
  than two undecided.
- **A schema and its body are read in one pass.** A `oneOf` branch is used whole and complemented
  without the universe, and two passes would compile one nested d deep 2ᵈ times
  (`Compiler.compile_with_body`).
- **A set beside a predicate holds only what its siblings admit.** Every relation and every `oneOf`
  around `uniqueItems` reads the repeated lists it leaves out, so it leaves out those of the kinds
  an item may be of (`_repeating`, `test_a_list_of_any_items_may_repeat_one` in
  `tests/test_properties.py`). `sarif-2.1.0.json` compiles in 119 million instructions, and 175
  with every kind left out.
- **Values left out together are told by one item.** Where an item may be of several kinds, the lists
  repeating a value of each stand behind one test of the first item, so a list opening with none of the
  values is read once and not once a kind (`_repeats`,
  `test_the_repeats_of_several_values_are_told_by_the_first_item_of_a_list`). Twelve strings are checked
  in 11,400 instructions, and 13,700 with each kind's lists read. The set of `uniqueItems` leads a `type`
  alone, and its values are kept where an item may be any
  (`test_unique_items_are_handed_to_valgebra_before_a_type_and_after_larger_items`): the two compile in
  79,000 instructions, and 108,000 with the set last and the values read off the text.
- **A list is told by its length first.** A bound on a list stands on the list itself and not beside
  it in a meet (`_valgebra.each`), so a list of one item is known to repeat none before its item is
  read, and the set is one part and not two. `sarif-2.1.0.json` compiles in 119 million instructions,
  and 122 with the bound beside the list.
- **A reference is followed once.** Where one points from each base (`_locate`), which references a
  subtree holds (`test_a_chain_of_references_reads_each_subtree_once`), the root's draft, nesting
  and dialect (`test_a_root_compiled_again_as_a_target_is_read_once`), and the walk to a failure's
  location (`test_a_location_is_walked_once_a_compiler`) are each read once a compiler.
- **A part a failure is named by is compiled once.** `located` asks the value of each keyword beside
  those it depends on, of an `if` and of the branches of an `anyOf`, each a schema made for the
  question. Its set is kept by the object, the part and the base around it (`_holds`), so the
  next value asked pays the check alone, and the compiler keeps nothing for it
  (`test_a_compiler_compiles_each_part_it_asks_a_value_of_once`).
- **A failure's code says which keywords to ask first.** A pattern's mismatch is of `pattern`,
  `format`, `const` or `enum`, so `located` asks those of the value and stops at the first that
  refuses it, and asks the rest only where none does (`_OF_CODE`,
  `test_a_failure_is_named_by_asking_the_keywords_its_code_is_of_first`).
- **The schemas on a failure's path are walked once.** The walk that finds those of the value keeps
  those of each value around it, where a missing key is named and a `const` refusing the value whole
  (`Compiler._sites`, `test_a_failure_is_named_by_one_walk_of_the_schemas_on_its_path`). A failure
  eight keys deep is named in 168,000 instructions, and 547,000 with a walk for each.
- **A schema object is read once for a value.** The steps left on a failure's path name the value, so
  an object met again with as many left under one base answers as it did (`Compiler._apply`,
  `test_a_failure_deep_in_a_recursion_reads_as_many_schemas_a_level`). Where three branches each
  refer back to their union, a walk of every branch triples at each level. A failure six levels deep
  is named in 3.5 million instructions, and 163 million with every branch walked.
- **A chain is walked in a loop, and remembers nothing.** One schema object below another is met
  once, so `Compiler._apply` steps down it in place, and keeps what it read from the first object
  that leads to several (`test_a_schema_object_two_keywords_hold_is_read_once_at_a_value`). The
  failures of an object of three keys are named in 148,000 instructions, and 160,000 with a call and
  an entry for each object.
- **A class is asked before an abstract one.** `isinstance(value, (dict, Mapping))` tells a `dict` by
  its class, where `Mapping` alone runs Python to say so (`_MAPPINGS`,
  `test_a_mapping_is_walked_as_the_object_it_holds`): the same failures take 152,000.
- **A recursive walk writes to one list.** A generator that yields from itself passes each result
  through every level above it, the square of the depth in all. `_apply` appends to a list the walk
  holds, and naming a failure takes 27 calls a level at any depth (`_Asked.sites`).
- **A cheap test goes before the exact one.** A failure of a union is of the branch that makes it when
  checked alone, which costs a report for each branch. The tags are read first, once a schema
  (`Compiler._tags_of`), and settle most unions: a failure among twelve tagged branches is named in
  76,000 instructions on one compiler, and 1,747,000 with each of the twelve checked.
- **A question of a union goes to the branch its tag names.** Every other branch refuses the tag, so
  the one it names answers for the union, and no other is compiled (`Compiler._told`,
  `test_a_branch_the_tag_names_is_compiled_and_no_other`). The same failure is named on a new compiler
  in 619,000 instructions, and 1,832,000 with the union compiled. Where no tag tells and a few
  branches are compiled already, each is asked with no union built.
- **A tag is read off the text that lists it.** A branch that applies no schema in place lists its
  values in its own `properties`, and an outline is read of any other alone (`Compiler._listed_at`,
  `test_the_values_a_schema_lists_are_read_off_its_text_as_off_its_outline`): 619,000 instructions
  again, and 1,351,000 with an outline of each branch.
- **A failure's text is searched for what it can hold.** `reworded` reads the patterns a schema wrote
  only for a failure naming one, and keeps what a text of formats reads as by the text
  (`Compiler.reworded`, `_formats_worded`). A wrong type beside sixteen patterns is worded in 2,200
  instructions, and 33,700 with every pattern looked for.
- **A message is worded where its lengths put the set.** valgebra ends one with the set, the value and
  the code that the failure holds, so their lengths tell where the set stands, and `reworded` neither
  searches the message nor builds its end to compare
  (`test_a_message_is_renamed_beside_a_path_that_says_expected`, `test_the_value_is_never_renamed`). A
  refused `email` is worded in 8,700 instructions, 10,000 with the end built and 12,900 with the set
  searched for.
- **A path is read once a step.** `below` reads each reference's target once a step under one
  dynamic scope, however many branches reach it, so a chain of n definitions each applying the
  next twice costs n readings and not 2ⁿ
  (`test_below_reads_each_schema_once_a_step_however_many_paths_reach_it`).
- **The dynamic scope is kept only where a `$dynamicRef` needs it.** A document is compiled without
  it, and again with it where two schema objects set the anchor a reference names
  (`_keep_the_dynamic_scope`).
- **A fallback keeps what the way before it built.** A schema past valgebra's limit is read up to
  three ways: keys split in clauses, then read by a predicate, then each `oneOf` and reference a
  predicate too. Each set compiled records whether its compile read the flag that tells two ways
  apart, and `Compiler.replace` hands on the sets that did not, with what the document alone
  decides (`Compiler.by_clauses`, `Compiler.by_predicate`,
  `test_a_reading_takes_over_each_set_it_would_build_alike`,
  `test_a_reading_handed_sets_is_the_one_read_anew`,
  `test_each_fallback_reads_the_root_and_its_references_once`). `cloudformation.schema.json`
  compiles in 4,350 million instructions, and 5,883 with each way building its own sets;
  `service-schema.json` in 377, and 729. A way that would be refused at the same node is passed
  over (`test_a_way_the_refused_compile_cannot_tell_apart_is_passed_over`).
- **A refusal comes before the work.** The nodes of an `enum` or a `const` are counted, by a bound
  first and one at a time only past it, before any is built (`_within_budget`, `TestNodeBudget`):
  50,000 integers are refused in 0.05 s and not 3.
- **A schema object is read in one pass over its keywords.** `_KEYWORDS` maps each to the test of
  its shape and to its group, so one lookup checks a keyword and names what reads it, and only a
  keyword outside the table is asked whether it is registered, refused or ignored (`_checked`,
  `test_what_reads_a_schema_names_each_group_once_and_no_annotation`).
- **A location is written for a keyword listed alone.** `ignored_keywords` keeps each schema object
  with the places around it, and few documents list a keyword, so few write a JSON Pointer
  (`_pointer`). An object of known keywords that hold no schema, as most are, is told by two
  comparisons of sets, in C. `sarif-2.1.0.json` is read in 8.6 million instructions, and 13.5 with a
  pointer written for each keyword.
- **The types of many values are one set.** `set(map(type, values)) <= {dict, bool}` runs in C and
  settles a list of schemas, where `isinstance` is a call for each; a subclass, which the set does
  not show, is asked one by one (`_each_is_schema`, `_LEAVES`). The sample compiles in 742 million
  instructions, and 782 asked each time.
- **A compiler keeps its attributes in slots.** It holds more than CPython keeps inline in an
  object, and past that each read goes through a `dict` (`Compiler.__slots__`). The sample takes
  742 million instructions, and 793 with the `dict`.
- **An older schema no draft changed is not copied.** `upgrade` returns an object holding no changed
  keyword and no changed subschema as it stands, and copies a keyword no draft changed with one
  lookup (`_CHANGED`, `_REWRITTEN`,
  `test_an_older_schema_whose_meaning_no_draft_changed_is_the_same_object`,
  `test_upgrade_rewrites_only_the_keywords_a_draft_changed_or_that_hold_subschemas`). The sample
  takes 742 million instructions, and 753 with each object copied.
- **A refusal is asked for where a reading fails.** An `unevaluated*` reads its subschemas before they are
  compiled. A clause that catches the error of a malformed one and names its keyword (`_checked`)
  costs a schema nothing, where a test of each keyword's kind costs 0.5% of its compile. `renamed`
  reads its keywords so too: an object of three keys is renamed in 51,000 instructions, and 68,000
  with each keyword tested first. A text or an object raises nothing where a list is iterated, so a
  `required` and an `enum` are tested where they are read
  (`test_a_keyword_holding_what_no_schema_may_is_refused_by_it`).
- **The common case is tested first.** A name that is ASCII holds no lone surrogate and is not
  scanned (`_field`), a product by the case of no condition is the other list
  (`test_a_product_by_the_case_of_no_condition_is_the_other_list_as_it_stands`), an empty base
  joins nothing (`test_a_document_naming_no_id_resolves_its_references_without_a_join`), a failure
  valgebra's walk made is searched for in no schema (`_NO_KEYWORD`), and names given to
  `assert_format` are sorted only to say which is wrong.
- **The nesting check keeps containers alone, and tests each once.** It reads a document a level at a
  time, and a scalar, most of a document, is read once and held nowhere (`_check_nesting`), which takes
  half the time. What it keeps is told an array or an object where its values are read and not where
  it is kept too, which costs the compile of a small schema 1.9%. A
  document `upgrade` read is nested no deeper once written again, and is not read twice: the sample
  takes 742 million instructions, and 779 with the second reading.

### Relating two schemas

- **A meaning is a set wherever one spells it.** valgebra decides a relation between sets and reads
  no predicate, so each set written beside a predicate above decides relations as well as checks.
- **One question has one callable.** valgebra relates a predicate to itself alone, so
  `uniqueItems` is one function in every schema, a step one for each fraction, and a count of equal
  subschemas one while a schema holds it (`_unique`, `_multiples`, `Compiler.shared`,
  `test_two_schemas_asking_one_count_or_one_name_hold_one_predicate`). Inside a fixpoint being
  built, where the sets are not there to compare, a count is one by the text it is read from and
  the schemas that text reaches (`Compiler._source`, `TestAPartInsideAFixpoint`).
  `cityjson.min.schema.json` and itself with a property added are related both ways in 0.7 ms, and
  left undecided after 2.2 s with a function made at each compile.
- **A long pattern is asked by a function, and printed by none.** A failure prints each pattern of
  the set that refused, and a union those of every branch: an `email` refused where `null` is the
  other branch is worded in 239,700 instructions with its 1,814 characters in the set, and in 24,100
  as a function asking them. A format whose pattern is whole in some 200 characters is a set
  (`LANGUAGES`, `PREDICATES`, `test_a_format_a_function_holds_is_opaque`).
- **A function is asked of the strings two patterns leave.** One matches the form most strings of
  the format are written in, and one every string of the format, so valgebra answers for the rest
  with no call of Python: a valid `email` takes 3,066 instructions, and 4,626 where the function is
  asked of each. The two decide the relations the function leaves open (`INSIDE`, `AROUND`,
  `test_a_function_is_asked_of_the_strings_between_its_patterns`). A failure names them beside the
  function, so the set an `email` or `null` is refused by is named in 432 characters, and in 51 by
  the function alone.
- **Two formats are told apart once a process.** No string is of an `email` and of an `ipv6`, which
  valgebra proves from the two patterns, and the answer is kept by the two names (`Compiler.hold`,
  `_apart`, `test_two_formats_are_asked_of_once_a_process_and_not_by_a_compile`). A `oneOf` of the
  two compiles in 190,000 instructions, and in 274,000 as two functions valgebra looks inside
  neither of.
- **A reader asks one set whether it knows every key.** The keys a range or a length may hold, the
  annotations among them, are one set for each kind, asked whether it holds each key of the schema
  (`_RANGE_KEYS`, `_LENGTH_KEYS`). `length` reads a string of two bounds in 10,100 instructions, and in
  12,300 where each call builds the set of the schema's keys and takes two sets from it; `interval` reads
  a range in 27,300, and in 32,300.
- **A schema past valgebra's limit keeps its membership.** It is read by predicate, which costs
  relations and no answer about a value ([what is opaque](compiler.md#opaque-keywords)).

## Measured and not taken

- **A format of a long pattern as a set**, which would decide `iri` inside `uri-template`. A failure
  prints the pattern, at some 60 instructions a character, and `reworded` reads it back: a refused
  `email` is worded in 121,600 instructions, and 15,500 through a function.
- **A closing written around the root for every schema**, with no document searched for a reference to
  it. `closed` reads a document of 96 strings in twelve definitions in 356,000 instructions, and the
  keyword around the root costs the compile 2,140,000 more than beside it.
- **String branches told apart a pair at a time by the texts they open with.** It asks valgebra of 72
  pairs over JSONSchemaBench where 98 are asked, and costs each pair it does not settle: two of its
  documents compile in 7% more.
- **A compiler's tables made at their first use.** That spares at most 6,700 of the 43,900
  instructions the smallest schema compiles in, and 0.3% of a document of the sample.
- **The nesting check in one call of C**, by the text `json` writes of the document or by the types of
  each object's values, `_LEAVES.issuperset(map(type, …))`: a tool of three parameters is read in
  31,000 instructions either way, where the walk takes 24,000. Its objects hold two values or three,
  fewer than a call costs.
- **An older schema refused where it is read**, one object at a time, in place of the walk over the
  document each compiler makes. It spares a new compiler 33,000 instructions on eight keys, and every
  method that reads the document has to ask, where one that does not reads an older schema as draft
  2020-12 and admits what it refuses.
- **A memo of the shapes checked**, by the identity of each schema object and read by a fallback
  alone: 7% fewer instructions on `cloudformation.schema.json`, whose objects compile three times,
  and 1% more on the sample, whose objects compile once.
- **The lists repeating one value written a place at a time**, `[c, c, c, ...]`, in place of a list of
  two or more. Three strings are checked in 200 instructions fewer and three integers in 140 more, and
  three questions of the [edits study](results.md) more are left undecided.
- **Every set told from the others by its hash**, with no size read first. A hash reads the whole
  set, and one alone in its size needs none: `pyrseas-0.8.json`, whose patterns hold large objects,
  compiles in 1.1 ms more.
- **A value tried on the built set** in place of the text. The first value a set is asked of has
  valgebra build what its walk reads, and a set holding a predicate runs it.
- **References that reach themselves, found in one pass** as strongly connected components. A
  subtree read under two base URIs is two nodes there and one here, so an answer could change.
- **The dynamic scope kept from the first walk.** It spares a schema with a `$dynamicRef` the walk
  that finds it, 12% of `below` there, and costs every document that duplicates an anchor.
- **Record splits alone for `patternProperties`**, with no cells for a few patterns. A check against
  one or two patterns takes twice as long, and five of 16,624 relations are lost.
- **A number constant as the range from it to itself**, which would hold what `minimum` and `maximum`
  of it hold. valgebra looks a constant up in a table and reads ranges one at a time: an `enum` of
  500 integers admits its last in 870 instructions, and in 505,000 as ranges.
- **A typed number without its kind**, which its bounds imply. A float takes 14% fewer instructions
  and a refused string 12% more, and fifteen of 6,000 drawn pairs lose their answer.
