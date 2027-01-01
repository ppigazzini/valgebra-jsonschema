# The theory

The published results the compiler rests on, and which code each one holds up. A citation here
is a claim that a named item of `valgebra_jsonschema` exists because of a numbered result, not
a reading list. What a keyword means is the specification's, cited by its section where the
code reads it and held by the official test suite, as
[the conformance page](../conformance.md) records; what a set denotes and how valgebra decides
it is valgebra's theory page. This page holds what lies between: the formal semantics the
translation reads the specification through.

A citation is a key and a place, `(Attouche et al. 2024, §4.2)`, as
[the rule for citing a paper](writing.md#citing-a-paper) says, and the place is the number the copy in the
table below prints, which the ledger reads where the papers are at hand.

Each claim ends in a tag. **LOAD-BEARING**: code here implements the result. **DEVIATION**: the
code departs from its source on purpose, and the claim names the cost. Each is followed by an
`IMPLEMENTED-BY:` line naming the items resting on it, a module as `schema.py` or an item in it
as `schema.py::Compiler._index`, under `valgebra_jsonschema/`, and a `HELD-BY:` line naming the
tests that fail when the claim is false. `tests/test_theory_ledger.py` holds the page, the
table and the package to each other.

## Works cited

| Key | Work | Read in | Identifier |
|---|---|---|---|
| Attouche et al. 2022 | L. Attouche, M.-A. Baazizi, D. Colazzo, G. Ghelli, C. Sartiani, S. Scherzinger. Witness generation for JSON Schema. PVLDB 15(13), 4002-4014, 2022 | the published article | [doi:10.14778/3565838.3565852](https://doi.org/10.14778/3565838.3565852) |
| Attouche et al. 2024 | L. Attouche, M.-A. Baazizi, D. Colazzo, G. Ghelli, C. Sartiani, S. Scherzinger. Validation of modern JSON Schema: formalization and complexity. PACMPL 8(POPL), Article 49, 2024 | the published article | [doi:10.1145/3632891](https://doi.org/10.1145/3632891) |
| Attouche et al. 2026 | L. Attouche, M.-A. Baazizi, D. Colazzo, G. Ghelli, S. Klessinger, C. Sartiani, S. Scherzinger. Elimination of annotation dependencies in validation for Modern JSON Schema. Theoretical Computer Science 1063, Article 115645, 2026 | the preprint, arXiv:2503.11288v1 | [doi:10.1016/j.tcs.2025.115645](https://doi.org/10.1016/j.tcs.2025.115645) |
| Baazizi et al. 2023 | M.-A. Baazizi, D. Colazzo, G. Ghelli, C. Sartiani, S. Scherzinger. Negation-closure for JSON Schema. Theoretical Computer Science 955, Article 113823, 2023 | the preprint, arXiv:2202.13434v1 | [doi:10.1016/j.tcs.2023.113823](https://doi.org/10.1016/j.tcs.2023.113823) |
| Habib et al. 2021 | A. Habib, A. Shinnar, M. Hirzel, M. Pradel. Finding data compatibility bugs with JSON subschema checking. ISSTA 2021, 620-632 | the published article | [doi:10.1145/3460319.3464796](https://doi.org/10.1145/3460319.3464796) |
| Castagna and Duboc 2024 | G. Castagna, G. Duboc. Guard analysis and safe erasure gradual typing: a type system for Elixir. 2024 | the preprint, arXiv:2408.14345v6 | [arXiv:2408.14345](https://arxiv.org/abs/2408.14345) |
| Frisch et al. 2008 | A. Frisch, G. Castagna, V. Benzaken. Semantic subtyping: dealing set-theoretically with function, union, intersection, and negation types. JACM 55(4), Article 19, 2008 | the published article | [doi:10.1145/1391289.1391293](https://doi.org/10.1145/1391289.1391293) |
| Viotti and Mior 2025 | J. C. Viotti, M. J. Mior. Blaze: compiling JSON Schema for 10× faster validation. PVLDB 19(2), 279-291, 2025 | the published article | [doi:10.14778/3773749.3773764](https://doi.org/10.14778/3773749.3773764) |

## The keyword-wise semantics

**A schema object is the meet of its keywords, each guarded by its kind.** A typed terminal
assertion is trivially satisfied by an instance not of its type, and otherwise checks its
condition on it (Attouche et al. 2024, §4.2); a schema object applies its keywords in turn, and
an instance is valid where every keyword holds (Attouche et al. 2024, §4.5). So a keyword
compiles to the guarded set `complement(kind) | refined`, `{"minimum": 3}` admits `"a"`, and a
schema object compiles to the meet of its keywords and the universe of what `json.loads`
returns. On that universe the translation is exact for the keywords it accepts, which is what
lets valgebra decide inclusion, equivalence and emptiness between two compiled schemas. `allOf`,
`anyOf`, `oneOf` and `not` apply a schema to the instance itself and combine the answers as Boolean
operations (Attouche et al. 2024, §4.3), so beside a `type` naming the kinds `T` a subschema `B` may
be compiled to any set agreeing with it on `T`: `T & (B | C)` is `T & ((T & B) | (T & C))`, and
`T & ~B` is `T & ~(T & B)`.
**[LOAD-BEARING: keyword-wise-semantics]**

IMPLEMENTED-BY: schema.py

HELD-BY: test_an_assertion_passes_every_other_kind, test_a_type_list_keeps_the_guard_of_each_other_kind, test_the_universe_is_refuted_below_a_keyword_of_one_kind, test_a_format_alone_admits_only_json_values, test_a_number_lies_within_every_bound_the_object_writes, test_an_integral_step_agrees_with_exact_arithmetic, test_a_schema_applied_under_a_type_is_its_meet_with_the_type, test_membership_agrees_with_the_jsonschema_package_on_random_schemas, test_every_case_the_compiler_accepts_gets_the_specified_verdict

**A constant is the set the other keywords of its kind write.** An `enum` is the union of its
constants; a string is the pattern that matches it alone, an array the arrays of its length whose
every element is a constant, and an object the one that requires its keys, admits no other and holds
a constant at each (Baazizi et al. 2023, Fig. 3). An `enum` of strings is so one pattern of them
(Habib et al. 2021, §3.2), and branches of a string `const` each are that `enum`. A `str` that is an
instance of a subclass then meets a `const` where it meets the `pattern` of its text, and a `pattern`
that three strings match lies inside the `enum` of the three. `null` and the booleans are constants of
valgebra's. The rule writes a number as the range from it to itself, and the compiler as the union of
its spellings, `1` and `1.0`, since valgebra tells the branches of a union by the constants a key they
all require is given, and no range is one. Of objects each with a `version` of its own, a value whose
`version` is 3 is reported by the branch of 3, where by ranges it is told of a key the first branch
requires. The cost is a relation that turns on an instance of a subclass of `int` or `float`, which no
JSON text decodes to: `{"type": "integer", "minimum": 1, "maximum": 2}` is `not_subset` of
`{"enum": [1, 2]}`. A string holding a lone surrogate is a constant too, since no pattern matches one.
**[DEVIATION: constants-by-kind]**

IMPLEMENTED-BY: schema.py::_constant, schema.py::_strings_set, schema.py::_in_any

HELD-BY: test_a_list_of_strings_holds_each_text_it_lists_and_no_other, test_a_constant_given_as_an_instance_of_a_subclass_is_the_value_it_holds, test_a_pattern_few_strings_match_lies_inside_the_enum_of_them, test_a_choice_of_constants_described_one_by_one_is_the_enum_of_them, test_a_number_constant_admits_no_instance_of_a_subclass, test_a_number_tells_the_branch_a_value_is_of, test_a_string_that_is_no_unicode_text_is_the_constant_of_it, test_enum_compares_numbers_by_value_and_never_equals_a_boolean, test_membership_agrees_with_the_jsonschema_package_on_random_schemas

**The keywords of one kind are one refinement of it, and a kind the rest implies is left out.** A
validator that runs one instruction for a string's type and both its lengths checks faster than one
running three (Viotti and Mior 2025, §2.5). So `minLength`, `maxLength` and `pattern` are one refinement
of the strings, `minItems` and `maxItems` one of the arrays, `minProperties` and `maxProperties` one of
the objects, and a value that fails two of them fails each. A set lies inside another exactly where
their meet is the set, so a `type` whose kinds hold what the rest admits adds a check and no meaning.
The strings under a `pattern` or a length lie in `string`, an array of `items` in `array` and an object
of `properties` in `object`; the values an `enum`, a `const` or a choice of them lists lie in the kinds
where each value does (Frisch et al. 2008, §4.1). **[LOAD-BEARING: one-refinement-a-kind]**

IMPLEMENTED-BY: schema.py::_of_length, schema.py::_implied, schema.py::Compiler._contained

HELD-BY: test_the_keywords_of_a_kind_are_one_refinement_of_it, test_an_array_or_an_object_of_its_own_keywords_is_the_set_of_their_group, test_a_kind_the_rest_implies_is_not_met, test_the_kind_a_keyword_lies_inside_is_not_met_again, test_the_keywords_of_a_string_are_met_whatever_is_beside_them, test_two_keywords_of_a_kind_a_value_fails_are_each_named

## Keywords read together

**A keyword whose meaning rests on its siblings is translated with them, and a redundant one by
the others.** Some assertions are modified by the ones beside them and are grouped, and some are
mapped to simpler operators (Attouche et al. 2022, §3.5). `additionalProperties` gives its schema to
each key no `properties` names and no `patternProperties` matches, and each pattern gives its own to
the keys it matches, so a key two patterns match takes both: a record a value schema, met. An `if`
is `(if & then) | (~if & else)`, and `~if | then` where no `else` is written, since `C | (~C & B)` is
`C | B`. A `oneOf` is the union, over its branches, of each met with the
complements of the others. A `propertyNames` refuses an object holding a key its schema refuses,
which is a clause over the keys where the schema is words or a list of names. `dependencies`, and the
two keywords it was split into, ask for their names or their subschema where the object holds the
key. A `prefixItems` schema constrains its position and admits a shorter array, and `items` every
position past the prefix (Attouche et al. 2022, §3.3). A complement is left out of a `oneOf` where
the two branches are proved disjoint, by the kinds, keys and values their schemas name or else by
valgebra, which leaves the set as it is.
**[LOAD-BEARING: keywords-read-together]**

IMPLEMENTED-BY: schema.py::_object, schema.py::_object_by_each, schema.py::_if, schema.py::_property_names, schema.py::_dependent, schema.py::_items, _valgebra.py::exactly_one

HELD-BY: test_a_required_key_outside_properties_takes_the_additional_schema, test_a_value_passes_the_branch_its_condition_picks, test_a_branch_left_out_leaves_one_union, test_what_a_text_tells_of_schemas_drawn_at_random_holds_of_their_sets, test_a_one_of_is_one_set_whether_or_not_its_text_is_read, test_a_key_takes_each_schema_the_keywords_give_it_by_records_and_by_cells, test_a_one_of_whose_branches_meet_holds_a_value_in_exactly_one, test_a_one_of_whose_branches_are_disjoint_is_their_union, test_property_names_spelled_out_are_the_keys_of_a_closed_record, test_property_names_of_any_other_schema_are_checked_key_by_key, test_dependencies_assert_what_the_two_keywords_it_was_split_into_do, test_membership_agrees_with_the_jsonschema_package_on_random_schemas, test_every_case_the_compiler_accepts_gets_the_specified_verdict

**The keys are split by the patterns they match.** The characteristic pattern of a set of patterns is
the strings every one of them matches and none of the others does (Attouche et al. 2022, Def. 8), so
no two sets' patterns share a string. valgebra reads two clauses over one key as a disjunction, where
the keyword is a conjunction, so up to four value schemas an object is one clause a characteristic
pattern, under the meet of the schemas in the set. The sets number two to the patterns, so past four
the object is the records above. Where no string is matched by two patterns, the characteristic
pattern of a set of two or more is empty and that of one is the pattern itself, so any number of them
is one clause each and one for the strings none matches. **[LOAD-BEARING: characteristic-patterns]**

IMPLEMENTED-BY: schema.py::_object_by_cells

HELD-BY: test_patterns_sharing_no_key_are_told_by_their_openings, test_patterns_sharing_no_key_are_a_clause_each_and_one_for_every_other_key, test_a_key_takes_every_pattern_it_matches, test_a_key_takes_each_schema_the_keywords_give_it_by_records_and_by_cells

**A count past one is checked, and what it implies is a set.** The algebra holds the arrays with from
`i` to `j` elements in a schema, and writes "some element" as the complement of "every element
outside it" (Attouche et al. 2022, §3.3). valgebra has no set that counts, so `contains` alone, a
`minContains` of one and a `maxContains` of zero are decided, and any other count is a predicate
beside the sets it implies: a least length, a list whose every element counts. The cost is a relation
that has to count, which is undecided: a `minContains` of 3 is not proved inside one of 2 over the
same subschema. **[DEVIATION: counts-by-predicate]**

IMPLEMENTED-BY: schema.py::_contains

HELD-BY: test_a_count_is_decided_as_the_lists_holding_it_say, test_a_relation_the_sets_beside_the_predicate_settle, test_two_schemas_asking_one_count_or_one_name_hold_one_predicate, test_a_count_no_list_fails_asserts_nothing

**Unique items drawn from one schema lie inside those drawn from a larger one.** An array schema
lies inside one asking for unique items where its items do and it asks for them too, or where no
two of its items can be equal (Habib et al. 2021, Fig. 4). The compiler applies no rule: it leaves
out of the predicate, as sets, lists that repeat an item, and valgebra's relation reads them. The
first premise is decided where each list the larger schema leaves out is one the smaller leaves out
or refuses for an item, so what is left out is read off the values an item may be and not off their
spelling. Of each kind they are the lists of two items or more, all the first value in one order over
JSON values, and a value that comes first among more comes first among fewer. Each set of values has a
first in that order: strings by their length and then their characters, numbers by their denominator
and then their distance to 0, arrays and objects by how much they hold and then what. The first of a
pattern is read off its text with no automaton, since a string before another stays before it with
one text put at either end of both. A keyword bounds the first from below, and several bound it by
the last of their bounds, so what the text says is the first value or one before it, which the items
refuse: then the relation of an array to the same array of unique items is undecided, as for
`{"allOf": [{"pattern": "^a"}, {"pattern": "b$"}]}`. Of `k` scalars they are every list longer than
`k`, by the pigeonhole principle, and a list longer than the larger count is longer than the smaller.
The second premise is not read, and
`{"prefixItems": [{"const": 0}, {"const": 1}], "items": false}` is undecided against
`{"uniqueItems": true}`. **[DEVIATION: unique-items-by-repeats]**

IMPLEMENTED-BY: schema.py::_repeating

HELD-BY: test_unique_items_drawn_from_one_schema_lie_inside_those_of_a_larger, test_unique_items_of_a_schema_lie_inside_those_of_one_around_it, test_an_array_that_may_repeat_an_item_is_outside_unique_items, test_a_string_first_among_some_is_first_with_one_text_put_beside_each, test_unique_items_are_one_set_however_their_values_are_spelled, test_the_first_value_of_a_kind_is_first_among_fewer, test_unique_items_drawn_from_a_few_values_are_no_more_than_the_values

## What is evaluated

**`unevaluated*` is read case by case, over cases that cover each other.** `unevaluatedProperties`
and `unevaluatedItems` read what the keywords beside them, and the in-place subschemas that hold,
evaluate. That is in the subschemas' text and not in their sets, so the keyword is not pushed
through a logical operator in general (Attouche et al. 2026, §4): `{"properties": {"a": true}}` and
`{}` are one set, and under an `allOf` beside `"unevaluatedProperties": false` the first admits
`{"a": 1}` and the second refuses it. The compiler splits a schema object into cases, each the
subschemas it takes as holding and what they evaluate, reads the keyword on each as
`additionalProperties` past the keys evaluated there or as `items` past the evaluated prefix, and
reads the schema as their union. The schema holds on every case, so what an `allOf` and a `$ref`
apply is evaluated on each, and a schema two references name is read once for one keyword
(Attouche et al. 2026, §6.5). Only a keyword that applies one of several is a choice, and the
choices multiply (Attouche et al. 2026, Def. 13).

The cases need not exclude each other. Any two an instance is in are covered by a third, which
holds there and evaluates what either does (Attouche et al. 2026, Def. 10), and through cases so
covered, each evaluating what it states, the keyword is pushed exactly (Attouche et al. 2026,
Def. 11, §6.6). Two branches of an `anyOf` are met only where neither evaluates what the other
does, since the one that does covers the pair (Attouche et al. 2026, Def. 12, §6.4). The branches
that evaluate least, and alike, are one case of no condition: one of the branches holds wherever
the schema does, and evaluates that much. An `if` gives two cases no instance shares, which need no
cover.

Eliminating the keyword can need an exponentially larger schema whichever is done (Attouche et al.
2026, Thm. 1): a schema of more than `_EVALUATION_CASES` cases and a `$ref` reaching itself at one
instance are refused.
**[LOAD-BEARING: evaluation-cases]**

A case compiles the subschemas it takes as holding, and a reference in one may lead back to the
schema object the keyword is read of. The paper names every object holding the keyword as a
definition before it eliminates one (Attouche et al. 2026, §6.6), so that each is eliminated once.
The compiler does so where the reading comes back: the keyword's set is then a fixpoint, and inside
itself it is that fixpoint. Each turn goes a level down the value, or valgebra refuses the fixpoint,
so a value of finite depth is in it or is not. Such sets hold each other, and each is built again
inside every other, so more than `_HELD` of them inside each other are refused.

IMPLEMENTED-BY: schema.py::Compiler.evaluations, schema.py::Compiler._always, schema.py::_past_the_least, schema.py::_some_of, schema.py::Compiler.unevaluated, schema.py::_unevaluated_properties, schema.py::_unevaluated_items

HELD-BY: test_unevaluated_a_reference_leads_back_to_is_a_fixpoint, test_unevaluated_read_inside_each_other_are_bounded, test_a_key_is_evaluated_where_a_holding_subschema_names_it, test_branches_that_evaluate_no_more_than_every_other_are_one_case, test_unevaluated_beside_definitions_that_share_a_base_reads_each_once, test_unevaluated_keywords_agree_with_the_jsonschema_package_on_random_schemas, test_sixty_four_cases_are_read, test_a_key_an_if_and_its_branches_evaluate_through_references_is_evaluated, test_every_case_the_compiler_accepts_gets_the_specified_verdict

## What a check costs

**A check asks each test once of each part of the value.** A keyword read by a function asks its
sets of the items or of the value, and a set that holds such functions asks each of them of the
parts below, so the asking multiplies with every level of the value. Validation that keeps each
answer beside its schema and its instance answers alike (Attouche et al. 2024, Thm. 8), and in time
polynomial in the two sizes where no reference is dynamic (Attouche et al. 2024, Cor. 10). A
function around two or more that stand inside each other, or around a fixpoint that holds it, keeps
its answers for as long as the outermost one runs. **[LOAD-BEARING: tests-asked-once]**

One function around another asks it as often as keywords are written around them, which the schema
bounds and the value does not, so it keeps nothing. A part no set answers for is kept as an answer
is, since a set and its complement both ask of it: asked again by each, it would cost a factor of
three a level. No answer outlives the check, since the caller
may change the value after it.

IMPLEMENTED-BY: schema.py::_asked_once

HELD-BY: test_a_test_is_asked_once_of_a_value_while_another_runs, test_the_answers_kept_are_of_one_test_and_of_one_value, test_a_test_keeps_answers_where_two_stand_inside_each_other_below_it, test_a_test_in_a_fixpoint_keeps_answers, test_a_count_inside_itself_is_the_specified_one, test_a_part_that_stops_is_asked_once, test_a_stop_below_many_levels_costs_no_factor_a_level

## Values spelled out

**A schema spelling its values out is inside another where each value is.** One set lies inside
another exactly where no value of the first lies outside the second (Frisch et al. 2008, §4.1), so
the membership of each value decides a relation whose subject lists finitely many, the pairs
valgebra leaves undecided on a predicate among them. `constants` returns the values of a `const`, an
`enum` and a union of either, the ones its `type` admits, and None for any other schema, whose
values it does not enumerate. **[LOAD-BEARING: values-spelled-out]**

IMPLEMENTED-BY: schema.py::constants

HELD-BY: test_a_finite_set_is_related_by_the_membership_of_each_value, test_the_values_a_schema_spells_out

## A test between two sets

**A format a function reads lies between two patterns.** Where no type denotes the values a guard
passes, a type system takes the type of the values it surely passes and the type of those it
possibly does, and reads the guard by the two (Castagna and Duboc 2024, §3.1). The strings of a
format whose grammar is too long to print, or leaves a test open, are such values: every match of
`INSIDE` is of the format and every string of the format matches `AROUND`, both proven by valgebra
over the grammar. The set is the pattern around met with the union of the pattern inside and the
function, so it is the format's own, and a relation the two patterns settle is decided. A string of
a format that lies inside another by the specification is one of the wider's too, so the narrower
one's function is met with the wider one's, and the inclusion is proven among the functions
themselves. **[LOAD-BEARING: a-format-between-two-patterns]**

IMPLEMENTED-BY: schema.py::_asked

HELD-BY: test_a_function_s_format_lies_between_two_patterns, test_two_formats_of_functions_are_related, test_each_grammar_a_table_names_wider_is, test_a_function_is_asked_of_the_strings_between_its_patterns

## Failures

**A failure is made by the keywords that refuse the value, each read beside the ones it depends
on.** A schema object's result is the conjunction of its keywords', and a dependent keyword is
read after the ones it depends on, `additionalProperties` after the adjacent `properties` and
`patternProperties`, `unevaluatedProperties` after every keyword that evaluates a child (Attouche
et al. 2024, §4.5); a boolean applicator combines its subschemas' results, so a branch that holds
leaves an `anyOf`'s others out of the failure (Attouche et al. 2024, §4.3). valgebra reports a
failure's path and no keyword, so each keyword that applies at the path is asked of the value
alone, its dependencies beside it, and named where it refuses what they admit. A failure of a
branch that does not apply is named by none. **[LOAD-BEARING: failing-keywords]**

IMPLEMENTED-BY: schema.py::Compiler.keywords_failed

HELD-BY: test_every_keyword_named_is_one_the_jsonschema_package_reports, test_a_failure_is_named_by_the_keywords_that_fail, test_a_key_or_an_item_refused_is_named_by_the_keyword_refusing_it, test_a_dependent_key_is_asked_for_by_the_key_the_object_holds

## References

**A URI names one schema.** Before validation every resource a document embeds moves into one
`$defs` entry named by its absolute URI, and a reference that crosses a resource's boundary is
rewritten to that URI (Attouche et al. 2024, §3.1), so a URI names one schema object. A URI two
schema objects of one document claim names neither, and a reference to it is refused, beside
draft 2020-12's own reading, which asks for an error where two schemas claim one URI.
**[LOAD-BEARING: one-uri-one-schema]**

IMPLEMENTED-BY: schema.py::Compiler._index

HELD-BY: test_a_uri_two_schema_objects_of_one_document_claim_names_neither, test_a_reference_reached_through_a_pointer_resolves_in_its_own_resource

**A schema that applies itself to one instance is refused.** The graph of references has an edge from
a schema to each one a reference under it names with no keyword between that steps into the instance,
and a `$dynamicRef` leads to every schema setting its anchor (Attouche et al. 2024, Def. 1, Def. 2). Where the graph has no cycle, checking any value ends (Attouche et al. 2024, Thm. 3),
and draft 2020-12 leaves a cycle undefined (section 9.4.1). A target that reaches itself by any path is
compiled as a fixpoint, and valgebra refuses a fixpoint that holds itself with no property or item
between. So each such target has to be found: one missed is checked by a predicate, which asks it again
with no end. One walk finds the strongly connected components of the graph, a `$dynamicRef` followed to
every schema a scope may bind it to. A cycle the root does not reach is no part of its set and is not
refused, nor one the set does not depend on, as of `S | ~S | X`.
**[LOAD-BEARING: no-schema-applies-itself]**

IMPLEMENTED-BY: schema.py::Compiler._named_under, schema.py::Compiler._fixpoint

HELD-BY: test_a_schema_that_applies_itself_alone_is_refused_and_every_check_ends, test_a_loop_only_the_scope_closes_is_refused_in_every_reading

## Below a schema

**A member's field lies in the meet of what each keyword says of it.** A schema object holds
where each of its keywords does (Attouche et al. 2024, §4.5), so the values a member holds at a
key are the meet of what each keyword says of them. A field `properties` or a pattern matches
satisfies that subschema (Attouche et al. 2024, §4.4), and one neither matches satisfies
`additionalProperties` (Attouche et al. 2024, §4.5); `allOf` meets and `anyOf` unites (Attouche
et al. 2024, §4.3); a `$ref` is its target, resolved against the base URI it sits under
(Attouche et al. 2024, §4.6). An array's element is read the same way through `items` and
`prefixItems`. The reading is an upper bound, not the least set holding every value there: a
keyword no subschema reads off at a step, `not`, a lone `if`, `$dynamicRef` or
`unevaluatedProperties`, narrows nothing there, so the set may hold a value no member holds, and
never leaves out one a member does. The schema a reading ends on, and a `propertyNames` read on
the way, are compiled under the dynamic scope that reading entered, the ordered resources of its
branch of the evaluation (Attouche et al. 2024, §4.6), where a schema reaching a `$dynamicRef`
directly or through a `$ref` behaves as its context-injected version (Attouche et al. 2024, §8).
Under the root's scope alone the anchor it binds may be another, and a `not` or a `oneOf` around
it then leaves out a value a member holds. **[LOAD-BEARING: field-reading]**

IMPLEMENTED-BY: schema.py::Compiler.below, schema.py::Compiler.properties

HELD-BY: test_below_reads_what_each_keyword_says_of_a_field_or_an_item, test_below_reads_no_keyword_it_cannot_narrow_by_as_narrowing, test_every_value_a_member_holds_below_lies_in_what_below_reads, test_below_reads_a_dynamic_reference_under_the_scope_its_path_entered, test_below_holds_what_a_valid_instance_of_the_dynamic_reference_cases_holds, test_every_key_a_branch_names_is_listed_and_holds_what_a_member_holds_there, test_properties_lists_each_key_a_branch_names_with_what_it_holds

## Witnesses

**A conjunction is drawn merged, a member per required key.** A witness of a conjunction is not
found by drawing one conjunct and hoping it meets the others: generation limits conjunctions to
assertions of one kind and merges them first, an and-elimination (Attouche et al. 2022, §4). An
object is built member by member until every requirement holds (Attouche et al. 2022, §6.3.1),
and a required key's member is drawn under the conjunction of every constraint on that key
(Attouche et al. 2022, §6.3.2). So the sampler merges an `allOf` with the schema around it, an
`anyOf` or `oneOf` branch with its siblings and a reference's target with the keywords beside it,
keyword by keyword, and draws a required key no `properties` names from `additionalProperties`.
A `format` that asserts is drawn from the pattern inside it, which
[a test between two sets](#a-test-between-two-sets) proves of the format, or from a `pattern` beside
it. Membership in the compiled set judges every value drawn, so a merge that keeps too much costs a
rejection and never a wrong witness. **[LOAD-BEARING: conjunctions-merged]**

IMPLEMENTED-BY: sample.py, sample.py::Sampler._object

HELD-BY: test_an_all_of_is_drawn_as_the_conjunction_of_its_members, test_a_branch_is_drawn_with_the_keywords_beside_it, test_a_reference_is_drawn_with_the_keywords_beside_it, test_a_required_key_no_property_names_takes_the_additional_schema, test_types_and_bounds_two_members_both_write_meet
