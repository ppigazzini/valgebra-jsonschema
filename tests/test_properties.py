"""Properties checked over many random cases rather than a few chosen ones."""

import itertools
import json
import random
from pathlib import Path
from typing import Any

import jsonschema
import pytest
from valgebra import ValidationError, intersection

from valgebra_jsonschema import closed
from valgebra_jsonschema.errors import Unsupported
from valgebra_jsonschema.schema import ITEM, Compiler, compile_schema, json_key
from valgebra_jsonschema.suite import remotes

SUITE = Path(__file__).parent / "data" / "json-schema-test-suite"
REMOTES = Path(__file__).parent / "data" / "json-schema-test-suite-remotes"

SCALARS = [None, True, False, 0, 1, -1, 1.0, 2.5, -7, 10**6, "", "a", "ab", "abc", "Z9"]


def _value(rng, depth=2):
    kind = rng.randrange(7 if depth > 0 else 5)
    if kind < 5:
        return rng.choice(SCALARS)
    if kind == 5:
        return [_value(rng, depth - 1) for _ in range(rng.randrange(4))]
    keys = rng.sample(["a", "b", "c", "d"], rng.randrange(4))
    return {k: _value(rng, depth - 1) for k in keys}


def _schema(rng, depth=2):
    """Draw a schema over the keywords whose meaning `jsonschema` shares exactly.

    Patterns are left out (`jsonschema` reads them with Python's `re`, not ECMA-262) and
    so is a fractional `multipleOf` (it divides binary floats).
    """
    leaf = [
        lambda: {
            "type": rng.choice(
                ["null", "boolean", "integer", "number", "string", "array", "object"]
            )
        },
        lambda: {"type": rng.sample(["null", "integer", "string", "array"], 2)},
        lambda: {"enum": rng.sample(SCALARS, 3)},
        lambda: {"const": rng.choice(SCALARS)},
        lambda: {"minimum": rng.randrange(-3, 4)},
        lambda: {"exclusiveMaximum": rng.randrange(-3, 4)},
        lambda: {"multipleOf": rng.choice([1, 2, 3])},
        lambda: {"minLength": rng.randrange(3)},
        lambda: {"maxLength": rng.randrange(3)},
        lambda: {"minItems": rng.randrange(3)},
        lambda: {"maxProperties": rng.randrange(3)},
        lambda: {"required": rng.sample(["a", "b", "c"], rng.randrange(1, 3))},
        lambda: {"propertyNames": {"enum": rng.sample(["a", "b", "c", "d", 1], 2)}},
        lambda: {"propertyNames": {"const": rng.choice(["a", "b", 1])}},
    ]
    if depth == 0:
        return rng.choice(leaf)()
    nested = [
        lambda: {"items": _schema(rng, depth - 1)},
        lambda: {"prefixItems": [_schema(rng, depth - 1)], "items": _schema(rng, depth - 1)},
        lambda: {"contains": _schema(rng, depth - 1)},
        lambda: {
            "properties": {"a": _schema(rng, depth - 1), "b": _schema(rng, depth - 1)},
            "additionalProperties": rng.choice([True, False, _schema(rng, depth - 1)]),
        },
        lambda: {"anyOf": [_schema(rng, depth - 1), _schema(rng, depth - 1)]},
        lambda: {"allOf": [_schema(rng, depth - 1), _schema(rng, depth - 1)]},
        lambda: {"oneOf": [_schema(rng, depth - 1), _schema(rng, depth - 1)]},
        lambda: {"not": _schema(rng, depth - 1)},
        lambda: {"if": _schema(rng, depth - 1), "then": _schema(rng, depth - 1)},
        lambda: {"dependentRequired": {"a": ["b"]}},
    ]
    return rng.choice(leaf + nested)()


@pytest.mark.parametrize("seed", range(10))
def test_membership_agrees_with_the_jsonschema_package_on_random_schemas(seed):
    rng = random.Random(f"diff:{seed}")
    for _ in range(40):
        schema = _schema(rng)
        compiled = compile_schema(schema)
        reference = jsonschema.Draft202012Validator(schema)
        for _ in range(25):
            value = _value(rng)
            assert compiled.is_valid(value) == reference.is_valid(value), (schema, value)


@pytest.mark.parametrize("keyword", ["allOf", "anyOf", "oneOf", "not", "if"])
def test_a_schema_applied_under_a_type_is_its_meet_with_the_type(keyword):
    # The one compile reads each subschema under `type`, the other reads none so.
    rng = random.Random(keyword)
    for _ in range(60):
        named = {"type": rng.sample(["null", "integer", "string", "array", "object"], 2)}
        if rng.random() < 0.7:
            named = {"type": rng.choice(["integer", "number", "string", "array", "object"])}
        if keyword == "not":
            applied = {"not": _schema(rng)}
        elif keyword == "if":
            applied = {"if": _schema(rng, 1), "then": _schema(rng, 1), "else": _schema(rng, 1)}
        else:
            applied = {keyword: [_schema(rng) for _ in range(rng.randrange(1, 6))]}
        together = compile_schema({**named, **applied})
        apart = intersection(compile_schema(named), compile_schema(applied))
        for value in [_value(rng) for _ in range(60)]:
            assert together.is_valid(value) == apart.is_valid(value), (named, applied, value)
        assert together.relation_to(apart) != "not_subset", (named, applied)
        assert apart.relation_to(together) != "not_subset", (named, applied)


@pytest.mark.parametrize("seed", range(10))
def test_every_inclusion_and_emptiness_valgebra_proves_holds_on_every_drawn_value(seed):
    rng = random.Random(f"proof:{seed}")
    schemas = [compile_schema(_schema(rng)) for _ in range(24)]
    values = [_value(rng) for _ in range(200)]
    for a, b in itertools.combinations(schemas, 2):
        if a.is_subtype_of(b):
            assert not [v for v in values if a.is_valid(v) and not b.is_valid(v)]
        if intersection(a, b).is_empty():
            assert not [v for v in values if a.is_valid(v) and b.is_valid(v)]


def _held(value, depth=2):
    """Yield each path below ``value`` to ``depth`` steps, with the value there."""
    if depth == 0:
        return
    if isinstance(value, dict):
        steps = value.items()
    elif isinstance(value, list):
        steps = [(ITEM, item) for item in value]
    else:
        return
    for step, below in steps:
        yield (step,), below
        for path, deeper in _held(below, depth - 1):
            yield (step, *path), deeper


@pytest.mark.parametrize("seed", range(10))
def test_every_value_a_member_holds_below_lies_in_what_below_reads(seed):
    # An upper bound: no keyword's reading may leave out a value a member holds there.
    rng = random.Random(f"below:{seed}")
    for _ in range(30):
        schema = _schema(rng)
        compiled, compiler, read = compile_schema(schema), Compiler(schema), {}
        for member in (v for v in (_value(rng) for _ in range(60)) if compiled.is_valid(v)):
            for path, held in _held(member):
                if path not in read:
                    read[path] = compiler.below(path)
                assert read[path].is_valid(held), (schema, member, path)


def _forms(rng, schema):
    """Return the roots that apply ``schema`` to the root's object: as it is, and as each form
    a tool's or a task's root takes around it."""
    other = _schema(rng)
    return [
        schema,
        {"$defs": {"s": schema}, "$ref": "#/$defs/s"},
        {"$defs": {"s": schema}, "$ref": "#/$defs/s", "type": "object"},
        {"type": ["object"], "allOf": [schema, other]},
        {"anyOf": [schema, other]},
    ]


@pytest.mark.parametrize("seed", range(10))
def test_every_key_a_branch_names_is_listed_and_holds_what_a_member_holds_there(seed):
    # python-jsonschema is the oracle: a member's value at a listed key lies in its set, and a
    # key the drawn schema names is listed wherever some member is an object.
    rng, checked = random.Random(f"properties:{seed}"), 0
    for _ in range(15):
        drawn = _schema(rng)
        for root in _forms(rng, drawn):
            oracle, listed = jsonschema.Draft202012Validator(root), Compiler(root).properties()
            objects = (_object(rng) for _ in range(40))
            members = [
                v for v in (*objects, *(_value(rng) for _ in range(10))) if oracle.is_valid(v)
            ]
            if any(isinstance(member, dict) for member in members):
                assert _top_names(drawn) <= set(listed), (root, sorted(listed))
            for member in (m for m in members if isinstance(m, dict)):
                for key in member.keys() & listed.keys():
                    assert listed[key].is_valid(member[key]), (root, member, key)
                    checked += 1
    assert checked > 50, checked


def _object(rng):
    """Draw an object over the keys the drawn schemas name, and one they do not."""
    return {key: _value(rng, 1) for key in rng.sample(["a", "b", "c", "d"], rng.randrange(1, 4))}


def _top_names(schema):
    """Return the keys a drawn schema names at its own level."""
    named = [*schema.get("properties", {}), *schema.get("required", [])]
    return {name for name in named if isinstance(name, str)}


#: What a dynamic anchor's schema says, at the root and inside `holder`.
_ANCHORED = [{"type": "string"}, {"type": "object"}, {"type": "integer"}, {"enum": [1, "a"]}]
#: Where a `$dynamicRef` sits below `holder`'s `sub`: alone, under each applicator that
#: reads a branch apart, behind a `$ref` to a definition that is one, and in `propertyNames`.
_DYNAMIC_SUBS = [
    {"$dynamicRef": "#node"},
    {"not": {"$dynamicRef": "#node"}},
    {"oneOf": [{"$dynamicRef": "#node"}, {"type": "object"}]},
    {"anyOf": [{"$dynamicRef": "#node"}, {"type": "integer"}]},
    {"$ref": "#/$defs/hop"},
    {"type": "object", "propertyNames": {"$dynamicRef": "#node"}},
    {"type": "array", "items": {"not": {"$dynamicRef": "#node"}}},
]


def _dynamic(outer, inner, sub):
    """Return a root and an embedded `holder` that both set the dynamic anchor `node`.

    A `$dynamicRef` under `holder` reads the root's binding where evaluation enters through
    the root, the outermost resource setting it (draft 2020-12, section 8.2.3.2), and the
    holder's own where the holder is read alone.
    """
    holder = {
        "$id": "https://example.com/holder",
        "type": "object",
        "properties": {"sub": sub},
        "$defs": {"inner": {"$dynamicAnchor": "node", **inner}, "hop": {"$dynamicRef": "#node"}},
    }
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "$id": "https://example.com/root",
        "type": "object",
        "properties": {"t": {"$ref": "holder"}},
        "$defs": {"outer": {"$dynamicAnchor": "node", **outer}, "holder": holder},
    }


@pytest.mark.parametrize("sub", _DYNAMIC_SUBS, ids=json.dumps)
def test_below_reads_a_dynamic_reference_under_the_scope_its_path_entered(sub):
    # python-jsonschema is the oracle: every value a member it holds has at a path lies in
    # what `below` reads there, the anchor bound by the scope the path entered.
    rng, checked = random.Random(f"dynamic:{json.dumps(sub)}"), 0
    drawn = [{"a": 1}, {"a": "b"}, {}, [], [1], ["a"], *(_value(rng) for _ in range(40))]
    for outer, inner in itertools.permutations(_ANCHORED, 2):
        schema = _dynamic(outer, inner, sub)
        oracle, read = jsonschema.Draft202012Validator(schema), {}
        for member in ({"t": {"sub": value}} for value in [*SCALARS, *drawn]):
            if not oracle.is_valid(member):
                continue
            for path, held in _held(member, depth=4):
                # A compiler of its own for each path, whose first walk keeps no scope: the
                # suite's cases below read many paths through one.
                if path not in read:
                    read[path] = Compiler(schema).below(path)
                assert read[path].is_valid(held), (schema, member, path)
                checked += 1
    assert checked > 100


@pytest.mark.parametrize("sub", _DYNAMIC_SUBS, ids=json.dumps)
def test_a_compile_reads_a_dynamic_reference_under_the_scope_its_path_entered(sub):
    # python-jsonschema is the oracle. A `not` and a branch of a `oneOf` compile apart from the
    # object around them: a scope kept from there on would hold no resource entered before, and
    # bind the holder's own anchor.
    rng, refused = random.Random(f"compiled:{json.dumps(sub)}"), 0
    values = [*SCALARS, {"a": 1}, [1], ["a"], *(_value(rng) for _ in range(10))]
    for outer, inner in itertools.permutations(_ANCHORED, 2):
        schema = _dynamic(outer, inner, sub)
        oracle, compiled = jsonschema.Draft202012Validator(schema), Compiler(schema).compile(schema)
        for value in values:
            held = oracle.is_valid({"t": {"sub": value}})
            assert compiled.is_valid({"t": {"sub": value}}) is held, (schema, value)
            refused += not held
    assert 0 < refused < 12 * len(values), refused


def test_below_holds_what_a_valid_instance_of_the_dynamic_reference_cases_holds():
    # The suite's `dynamicRef.json`, Appendix C's tree and strict tree among its cases.
    documents, checked, refused = remotes(REMOTES), 0, []
    for group in json.loads((SUITE / "dynamicRef.json").read_text(encoding="utf-8")):
        compiler = Compiler(group["schema"], documents=documents)
        for case in (case for case in group["tests"] if case["valid"]):
            for path, held in _held(case["data"], depth=4):
                try:
                    reading = compiler.below(path)
                except Unsupported:
                    refused.append(group["description"])
                    continue
                assert reading.is_valid(held), (group["description"], case["description"], path)
                checked += 1
    assert checked > 40, checked
    assert not refused, sorted(set(refused))


@pytest.mark.parametrize("seed", range(10))
def test_a_closed_schema_is_below_its_schema_and_held_as_jsonschema_holds_it(seed):
    """`closed(s)` is below `s`, and its members are those `jsonschema` reads it to hold."""
    rng = random.Random(f"closed:{seed}")
    for _ in range(30):
        schema = _schema(rng)
        try:
            reading = compile_schema(closed(schema))
        except Unsupported:
            continue
        written = compile_schema(schema)
        assert reading.relation_to(written) == "subset", schema
        reference = jsonschema.Draft202012Validator(closed(schema))
        for _ in range(25):
            value = _value(rng)
            assert reading.is_valid(value) == reference.is_valid(value), (schema, value)
            assert not reading.is_valid(value) or written.is_valid(value), (schema, value)


#: The keywords a failure below is reported under by its subschema's own.


def _recursive(rng, depth=3):
    """Draw an object schema whose fields, and what an operator tells of them, may be the root."""

    def field(depth):
        kind = rng.randrange(8 if depth else 2)
        if kind == 0:
            return {"$ref": "#"}
        if kind == 1:
            return rng.choice([{"type": "integer"}, {}, {"required": ["a"]}])
        inner = field(depth - 1)
        return rng.choice(
            [
                lambda: {"not": inner},
                lambda: {"oneOf": [inner, field(depth - 1)]},
                lambda: {"anyOf": [inner, {"type": "string"}]},
                lambda: {"if": inner, "then": field(depth - 1), "else": {"type": "integer"}},
                lambda: {"properties": {rng.choice("abc"): inner}},
            ]
        )()

    names = rng.sample(["a", "b", "c"], 2)
    schema = {"properties": {name: field(depth) for name in names}}
    if rng.randrange(3) == 0:
        schema["unevaluatedProperties"] = field(1)
    return schema


@pytest.mark.parametrize("seed", range(10))
def test_a_closing_lets_out_the_keys_the_root_leaves_unevaluated_and_no_other_value(seed):
    """An object closed is the object as published but for a key at its own top."""
    rng = random.Random(seed)
    let_out = 0
    for _ in range(60):
        schema = _recursive(rng)
        published, reading = compile_schema(schema), compile_schema(closed(schema))
        assert reading.relation_to(published) != "not_subset", schema
        # What the root evaluates: each key where it holds the keyword, else the ones it names.
        evaluated = "abcd" if "unevaluatedProperties" in schema else schema["properties"]
        for _ in range(12):
            value = _value(rng, 3)
            expected = published.is_valid(value) and (
                not isinstance(value, dict) or set(value) <= set(evaluated)
            )
            assert reading.is_valid(value) == expected, (schema, value)
            let_out += published.is_valid(value) != expected
    assert let_out


READING_DOWN = {
    *("properties", "patternProperties", "additionalProperties", "unevaluatedProperties"),
    *("prefixItems", "items", "unevaluatedItems", "contains", "propertyNames"),
}


def _many_keywords(rng):
    """Draw a schema object of several keywords, the applicators `_schema` leaves out among them."""

    def sub():
        return _schema(rng, 1)

    more = [
        lambda: {"patternProperties": {"^[ab]$": sub()}},
        lambda: {"dependentSchemas": {"a": sub()}},
        lambda: {"$ref": "#/$defs/A"},
        lambda: {"unevaluatedProperties": rng.choice([False, sub()])},
        lambda: {"properties": {"a": False}},
        lambda: {"items": False},
        lambda: {"if": sub(), "then": sub(), "else": sub()},
        lambda: {"contains": sub(), "minContains": 2},
        lambda: {"minimum": rng.randrange(-3, 4), "maximum": rng.randrange(-3, 4)},
    ]
    schema = {}
    for _ in range(rng.randrange(1, 4)):
        schema |= _schema(rng) if rng.random() < 0.5 else rng.choice(more)()
    return schema | {"$defs": {"A": sub()}}


def _reported(schema, value):
    """Return the location of every error `jsonschema` reports, the ones inside a union too."""
    where = set()
    errors = list(jsonschema.Draft202012Validator(schema).iter_errors(value))
    while errors:
        error = errors.pop()
        *around, last = error.absolute_schema_path
        # A count is told at the `contains` beside it, and the error names the keyword.
        last = error.validator if last == "contains" else last
        where.add("".join(f"/{step}" for step in [*around, last]))
        errors += error.context
    return where


_NAMES = ("#", "#/$defs/a", "#/$defs/b", "https://example.com/b")


def _referring(rng, depth=2):
    """Draw a schema over references, the keywords applied in place and two that step inside."""
    kind = rng.randrange(8 if depth else 4)
    if kind == 0:
        return {"type": rng.choice(["object", "array", "integer"])}
    if kind in (1, 2):
        return {"$ref": rng.choice(_NAMES)}
    if kind == 3:
        return {"$dynamicRef": "#n"}
    inner = [_referring(rng, depth - 1) for _ in range(2)]
    return [
        {rng.choice(["allOf", "anyOf", "oneOf"]): inner},
        {"not": inner[0]},
        {"if": inner[0], "then": inner[1]},
        {"properties": {"a": inner[0]}, "items": inner[1]},
    ][kind - 4]


def _applies_itself(document):
    """Return whether a schema of ``document`` applies itself to one instance.

    The schemas a reference may name are the vertices, and one leads to each a reference under
    it names with no keyword between that steps inside the instance; a ``$dynamicRef`` names
    every schema setting its anchor (Attouche et al. 2024, Def. 2).
    """
    a, b = document["$defs"]["a"], document["$defs"]["b"]
    named = {"#": [document], "#/$defs/a": [a], "#/$defs/b": [b], "https://example.com/b": [b]}
    anchored = [one for one in (document, a, b) if "$dynamicAnchor" in one]

    def leads(schema, root):
        for keyword, held in schema.items():
            if keyword == "$ref":
                yield from [root] if held == "#" else named[held]
            elif keyword == "$dynamicRef":
                yield from anchored
            elif keyword in {"allOf", "anyOf", "oneOf"}:
                yield from itertools.chain.from_iterable(leads(one, root) for one in held)
            elif keyword in {"not", "if", "then"}:
                yield from leads(held, root)

    def ends(schema, around):
        if any(schema is one for one in around):
            return False
        # A resource is the root of the references inside it.
        led = leads(schema, b if schema is b else document)
        return all(ends(one, [*around, schema]) for one in led)

    return not all(ends(one, []) for one in (document, a, b))


@pytest.mark.parametrize("seed", range(10))
def test_a_schema_that_applies_itself_alone_is_refused_and_every_check_ends(seed):
    rng = random.Random(f"loops:{seed}")
    found = set()
    for _ in range(150):
        b = {"$id": "https://example.com/b", **_referring(rng)}
        a: dict[str, Any] = _referring(rng)
        drawn = {"$defs": {"a": a, "b": b}, **_referring(rng)}
        schema = {"$id": "https://example.com/r", **drawn}
        # Each resource sets the anchor once at most, and one does.
        anchored = rng.choice([[schema], [b], [schema, b], [a, b]])
        for one in anchored:
            one["$dynamicAnchor"] = "n"
        answers = []
        for by_predicate in (False, True):
            compiler = Compiler(schema, by_predicate=by_predicate)
            try:
                values = compiler.compile(schema)
            except Unsupported as refused:
                answers.append("itself" if "reaches itself at one" in str(refused) else "refused")
                continue
            answers.append([values.is_valid(v) for v in (1, "a", [], [[1]], {}, {"a": {"a": 1}})])
        # A set that is one whatever the reference holds, `S | ~S | X`, may be read before the
        # reference is met, and a loop the root never applies is met by no check.
        looping = "itself" in answers
        assert looping or answers[0] == answers[1]
        assert not looping or _applies_itself(schema)
        found.add(looping)
    assert found == {False, True}


@pytest.mark.parametrize("seed", range(10))
def test_every_keyword_named_is_one_the_jsonschema_package_reports(seed):
    rng = random.Random(f"located:{seed}")
    failures = unnamed = 0
    for _ in range(60):
        schema = _many_keywords(rng)
        compiler = Compiler(schema)
        compiled = compiler.compile(schema)
        for _ in range(12):
            value = _value(rng)
            try:
                compiled.validate(value)
            except ValidationError as refused:
                where = _reported(schema, value)
                for failure in refused.errors:
                    path = failure["path"]
                    assert isinstance(path, tuple)
                    named = compiler.keywords_failed(value, path)
                    failures += 1
                    # valgebra reports the nearest branch of a union, so a failure may be of the
                    # `else` its `if` does not pick, which no keyword made; and a key left
                    # unevaluated beside a sibling that fails is not told from one left by it.
                    unnamed += not named and not schema.keys() & {"else", "unevaluatedProperties"}
                    for keyword, location in named:
                        # `jsonschema` leaves a reference, and the name of a field whose schema
                        # is `false`, out of a location, where Core's section 12.3.1 writes both.
                        at = location.removeprefix("#").replace("/$ref", "")
                        below = any(other.startswith(f"{at}/") for other in where)
                        assert (
                            at in where
                            or (keyword in READING_DOWN and below)
                            or (
                                keyword == "properties"
                                and "/properties" in at
                                and at.rpartition("/")[0] in where
                            )
                        ), (schema, value, path, location, where)
    assert failures > 200
    assert unnamed == 0


def _failed(schema, value):
    """Return what valgebra reports of ``value``, by path, code and message, and the error."""
    try:
        compile_schema(schema).validate(value)
    except ValidationError as refused:
        return sorted((f["path"], f["code"], f["message"]) for f in refused.errors), refused
    return [], None


def _record(rng, tag):
    """Draw an object schema of a few fields, one a ``tag`` where it is given."""
    fields = {key: _schema(rng, 0) for key in rng.sample("abcd", rng.randrange(1, 4))}
    fields |= {} if tag is None else {"t": rng.choice([{"const": tag}, {"enum": [tag, tag * 2]}])}
    required = [key for key in fields if key == "t" or rng.random() < 0.5]
    closed = {"additionalProperties": False} if rng.random() < 0.2 else {}
    return {"type": "object", "properties": fields, "required": required, **closed}


def _object(rng):
    return {key: rng.choice(SCALARS) for key in rng.sample("abcd", rng.randrange(1, 5))}


@pytest.mark.parametrize("seed", range(6))
def test_a_refusal_of_a_union_is_told_by_the_branch_it_is_of(seed):
    # A branch checked alone makes the failures the union reports by it, so where one branch alone
    # makes just those, each is located in it.
    rng = random.Random(f"told:{seed}")
    tagged = untagged = 0
    for _ in range(150):
        tags = "xyz" if rng.random() < 0.5 else [None] * 3
        branches = [_record(rng, tag) for tag in tags[: rng.randrange(2, 4)]]
        keyword = rng.choice(["anyOf", "oneOf"])
        schema = {keyword: branches}
        compiler = Compiler(schema)
        for _ in range(6):
            value = {**_object(rng), **({"t": rng.choice("xyzw")} if tags[0] else {})}
            reported, refused = _failed(schema, value)
            alone = [_failed(branch, value)[0] for branch in branches]
            own = [at for at, failed in enumerate(alone) if failed == reported]
            if refused is None or len(own) != 1 or [] in alone:
                continue
            tagged, untagged = tagged + bool(tags[0]), untagged + (not tags[0])
            for failure in compiler.failures(refused, value):
                location = str(failure.get("keywordLocation"))
                assert location.startswith(f"/{keyword}/{own[0]}/"), (schema, value, failure)
    assert min(tagged, untagged) > 50


@pytest.mark.parametrize("seed", range(6))
def test_a_refusal_of_a_conditional_is_told_by_the_side_it_picks(seed):
    # The failures are the ones of the side picked, checked in the conditional's place: no other
    # is told, and each reads as if the schema held that side alone.
    rng = random.Random(f"picked:{seed}")
    sides = {"then": 0, "else": 0}
    for _ in range(150):
        either = {part: _record(rng, None) for part in ("if", *sides)}
        schema = {"properties": {"x y": {"items": either}}}
        compiler = Compiler(schema)
        for _ in range(4):
            item = _object(rng)
            value = {"x y": [item]}
            _, refused = _failed(schema, value)
            if refused is None:
                continue
            side = "then" if compile_schema(either["if"]).is_valid(item) else "else"
            alone, _ = _failed({"properties": {"x y": {"items": either[side]}}}, value)
            told = compiler.failures(refused, value)
            assert sorted((f["path"], f["code"], f["message"]) for f in told) == alone
            under = f"/properties/x y/items/{side}/"
            assert all(str(f.get("keywordLocation")).startswith(under) for f in told)
            sides[side] += 1
    assert min(sides.values()) > 50


#: What a property may hold, how many properties an object may have, and what both schemas of a
#: pair declare beside the two.
_HELD = [None, {"type": "integer"}, {"type": ["string", "integer"]}, {"type": "string"}, False]
_COUNTS = [
    {},
    {"minProperties": 1},
    {"minProperties": 2},
    {"maxProperties": 3},
    {"minProperties": 1, "maxProperties": 3},
]
_TEXT, _WHOLE = {"type": "string"}, {"type": "integer"}
_DECLARED = {
    "nothing": {},
    "optional": {"properties": {"a": _TEXT}},
    "required": {"properties": {"a": _TEXT}, "required": ["a"]},
    "both": {"properties": {"a": _TEXT, "b": _WHOLE}, "required": ["b"]},
    "pattern": {"patternProperties": {"^x": _WHOLE}},
}


def _counted(declared):
    """Return each count beside each schema of a property, in one object and in an `allOf`."""
    schemas = []
    for held, count in itertools.product(_HELD, _COUNTS):
        rest = {} if held is None else {"additionalProperties": held}
        schemas.append({"type": "object", **declared, **count, **rest})
        if rest and count:
            parts = [{**declared, **count}, {**declared, **rest}]
            schemas.append({"allOf": [{"type": "object", **part} for part in parts]})
    return schemas


@pytest.mark.parametrize(
    ("declared", "undecided"),
    [("nothing", 0), ("optional", 0), ("required", 0), ("both", 0), ("pattern", 9)],
)
def test_schemas_counting_properties_relate_as_the_objects_they_hold(declared, undecided):
    # python-jsonschema is the oracle: an object of the pool in the one and outside the other
    # shows each `not_subset`, and none stands against a `subset`. A count can leave out the
    # object that refutes the same schemas without it, so each refutation needs one of its own.
    # The pool holds four keys `^x` matches and two it does not, one key past the greatest
    # count, so a closed object runs past it too. No inclusion is left undecided.
    schemas = _counted(_DECLARED[declared])
    pool = [
        dict(zip(keys, values, strict=True))
        for size in range(5)
        for keys in itertools.combinations(("a", "b", "x1", "x2", "x3", "x4"), size)
        for values in itertools.product((1, "s", None), repeat=size)
    ]
    held = []
    for schema in schemas:
        oracle = jsonschema.Draft202012Validator(schema)
        held.append({at for at, value in enumerate(pool) if oracle.is_valid(value)})
    read = [compile_schema(schema) for schema in schemas]
    left = 0
    for one, other in itertools.permutations(range(len(schemas)), 2):
        relation = read[one].relation_to(read[other])
        shown = "subset" if held[one] <= held[other] else "not_subset"
        left += relation == "undecided"
        admitted = {shown, "undecided"} if shown == "not_subset" else {shown}
        assert relation in admitted, (schemas[one], schemas[other])
    assert left <= undecided


@pytest.mark.parametrize(
    ("items", "repeated"),
    [
        (None, [None, None]),
        (True, [0, 0]),
        ({"type": "boolean"}, [True, True]),
        ({"type": "integer"}, [7, 7.0]),
        ({"type": ["null", "string"]}, ["a", "a"]),
        ({"type": "array"}, [[1], [1]]),
        ({"type": "object"}, [{"a": 1}, {"a": 1}]),
        ({"enum": ["a", 3]}, [3, 3]),
        ({"$ref": "#/$defs/word"}, ["a", "a"]),
    ],
    ids=["none", "any", "boolean", "integer", "two kinds", "array", "object", "enum", "reference"],
)
def test_a_list_of_any_items_may_repeat_one(items, repeated):
    """A list schema is refuted to lie inside itself with ``uniqueItems``, and holds it."""
    listed = {"type": "array", "$defs": {"word": {"type": "string"}}}
    if items is not None:
        listed["items"] = items
    unique = {**listed, "uniqueItems": True}
    lists, distinct = compile_schema(listed), compile_schema(unique)
    assert lists.relation_to(distinct) == "not_subset"
    assert distinct.relation_to(lists) == "subset"
    assert lists.is_valid(repeated)
    assert not distinct.is_valid(repeated)


@pytest.mark.parametrize("items", [{"enum": {"a": 1}}, {"type": 5}, {"type": [{}]}, 7])
def test_items_no_schema_may_hold_are_refused_beside_unique_items(items):
    with pytest.raises(Unsupported, match="as no schema may"):
        compile_schema({"uniqueItems": True, "items": items})


#: Values of each kind, in pairs JSON Schema takes for one value and Python for two, or the
#: other way round.
_VALUES: list[Any] = [
    *(None, False, True, 0, 0.0, -0.0, 1, 1.0, 2**53, 2.0**53, 2**53 + 1, "", "a", "1"),
    *([], [1], [True], [1.0], [None], [[1]], [1, 2], [2, 1], ["a", "b"]),
    *({}, {"a": 1}, {"a": 1.0}, {"a": True}, {"a": None}, {"b": 1}, {"a": [1]}, {"a": [True]}),
    *({"a": 1, "b": 2}, {"b": 2, "a": 1}, {"a": {"b": 1}}, {"a": {"b": True}}, {"a": 1, "b": [2]}),
]


@pytest.mark.parametrize("value", _VALUES, ids=repr)
def test_a_value_s_key_is_equal_to_its_equals_alone(value):
    """`json_key` and ``uniqueItems`` agree with the ``jsonschema`` package's equality."""
    equals = jsonschema.Draft202012Validator({"const": value})
    unique = compile_schema({"uniqueItems": True})
    for other in _VALUES:
        same = equals.is_valid(other)
        assert (json_key(value) == json_key(other)) == same, other
        assert unique.is_valid([value, other]) != same, other
        assert unique.is_valid(["z", value, 9, other]) != same, other


class _Word(str):
    """A text whose own methods lie of it: equal to every other, before it, and of no character."""

    __slots__ = ()
    __hash__ = str.__hash__

    def __eq__(self, _other: object) -> bool:
        return True

    def __lt__(self, _other: object) -> bool:
        return True

    def __iter__(self):
        return iter("")

    def __str__(self) -> str:
        return "?"


#: What a dialect may read as more than itself, and characters that do not print or take two
#: units in UTF-16.
_CHARACTERS = [
    *"ab-\\.+*?()|[]{}^$/#&~ '\"",
    "\n",
    "\x00",
    "\x7f",
    "\xa0",
    "\u2028",
    "é",
    "e\u0301",
    "😀",
]


@pytest.mark.parametrize("seed", range(4))
def test_a_list_of_strings_holds_each_text_it_lists_and_no_other(seed):
    rng = random.Random(seed)
    for _ in range(60):
        drawn = ["".join(rng.choices(_CHARACTERS, k=rng.randrange(4))) for _ in range(12)]
        listed = drawn[: rng.randrange(1, 7)]
        asked = [*drawn, *(a + b for a, b in itertools.pairwise(drawn))]
        for schema in ({"enum": listed}, {"enum": [None, *listed, 1]}, {"const": listed[0]}):
            s = compile_schema(schema)
            texts = schema.get("enum", listed[:1])
            for text in asked:
                held = text in texts
                assert s.is_valid(text) is held, (schema, text)
                assert s.is_valid(_Word(text)) is held, (schema, text)
                assert s.is_valid_json(json.dumps(text)) is held, (schema, text)
        # What a caller lists as an instance of a subclass is the text it holds.
        assert compile_schema({"enum": [*map(_Word, listed)]}) == compile_schema({"enum": listed})


@pytest.mark.parametrize(
    ("pattern", "listed", "relation", "converse"),
    [
        ({"pattern": "^kitchen", "maxLength": 7}, ["kitchen", "hall"], "subset", "not_subset"),
        ({"pattern": "^a$"}, ["a"], "subset", "subset"),
        ({"pattern": "^[sml]$"}, ["l", "m", "s"], "subset", "subset"),
        ({"pattern": "^room[0-3]$"}, [f"room{n}" for n in range(8)], "subset", "not_subset"),
        ({"pattern": "^[a-z]$"}, ["a", "b"], "not_subset", "subset"),
    ],
)
def test_a_pattern_few_strings_match_lies_inside_the_enum_of_them(
    pattern, listed, relation, converse
):
    matched, constants = {"type": "string", **pattern}, {"enum": listed}
    # The two are read alike inside a value: a field, an item and a constant holding it.
    for hold in (
        lambda s: s,
        lambda s: {"type": "object", "properties": {"k": s}, "required": ["k"]},
        lambda s: {"type": "array", "items": s},
    ):
        one, other = compile_schema(hold(matched)), compile_schema(hold(constants))
        assert one.relation_to(other) == relation
        assert other.relation_to(one) == converse
    inside = compile_schema({"const": {"k": [listed[0]]}})
    record = {"type": "object", "properties": {"k": {"type": "array", "items": matched}}}
    assert inside.relation_to(compile_schema(record)) == "subset"


@pytest.mark.parametrize("keyword", ["anyOf", "oneOf"])
def test_a_record_told_by_a_constant_is_told_by_the_text_of_an_instance(keyword):
    def told(tag: str) -> dict[str, Any]:
        fields = {"kind": {"const": tag}, "n": {"type": "integer"}}
        return {"type": "object", "properties": fields, "required": ["kind", "n"]}

    s = compile_schema({keyword: [told(tag) for tag in ("circle", "square", "line")]})
    for kind, held in (("square", True), ("oval", False)):
        assert s.is_valid({"kind": kind, "n": 1}) is held
        assert s.is_valid({"kind": _Word(kind), "n": 1}) is held


@pytest.mark.parametrize("seed", range(4))
def test_the_keywords_of_a_string_are_met_whatever_is_beside_them(seed):
    rng = random.Random(seed)
    choices: dict[str, list[Any]] = {
        "type": ["string", ["string"], ["string", "null"], "integer"],
        "minLength": [0, 1, 2],
        "maxLength": [1, 2, 5],
        "pattern": ["^a", "b$", "^[ab]*$", "^(?!a)", "^(a|bb)$"],
        "enum": [["a", "bb"], ["a", 1, None], [1, 1.5]],
        "anyOf": [[{"const": "a"}, {"const": "bb"}], [{"const": 1}, {"minLength": 2}]],
    }
    values = ["", "a", "b", "bb", "ab", "abb", "ba\n", None, 1, 1.0, 1.5, True, [], ["a"]]
    for _ in range(60):
        named = rng.sample(sorted(choices), rng.randrange(2, 5))
        schema = {keyword: rng.choice(choices[keyword]) for keyword in named}
        whole = compile_schema(schema)
        each = [compile_schema({keyword: held}) for keyword, held in schema.items()]
        for value in values:
            assert whole.is_valid(value) is all(s.is_valid(value) for s in each), (schema, value)
        assert whole.relation_to(intersection(*each)) == "subset", schema
        assert intersection(*each).relation_to(whole) == "subset", schema


@pytest.mark.parametrize(
    ("base", "value", "ranged"),
    [
        (int, 1, {"type": "integer", "minimum": 1, "maximum": 2}),
        (float, 1.5, {"type": "number", "minimum": 1.5, "maximum": 1.5}),
    ],
)
def test_a_number_constant_admits_no_instance_of_a_subclass(base, value, ranged):
    """The keyword a subclass's instance passes is `not_subset` of an ``enum`` of its values."""
    of_a_subclass = type("Sub", (base,), {})(value)
    keyword = compile_schema(ranged)
    assert keyword.is_valid(value)
    assert keyword.is_valid(of_a_subclass)
    for listing in ({"const": value}, {"enum": ["a", "b", 1, 2, 1.5]}):
        listed = compile_schema(listing)
        assert listed.is_valid(value)
        assert not listed.is_valid(of_a_subclass)
        assert keyword.relation_to(listed) == "not_subset"


@pytest.mark.parametrize("version", [3, 3.0])
def test_a_number_tells_the_branch_a_value_is_of(version):
    """A union of objects is reported by the branch whose ``version`` the value has."""

    def of(n):
        keys = {"version": {"const": n}, f"f{n}": {"type": "string"}}
        return {"type": "object", "properties": keys, "required": [*keys]}

    compiler = Compiler({"anyOf": [of(n) for n in range(4)]})
    with pytest.raises(ValidationError) as refused:
        compiler.compile(compiler.root).validate(value := {"version": version, "f3": 4})
    told = compiler.failures(refused.value, value)
    assert [f.get("keywordLocation") for f in told] == ["/anyOf/3/properties/f3/type"]


def test_a_string_that_is_no_unicode_text_is_the_constant_of_it():
    # `json.loads` reads a lone surrogate, which no pattern of valgebra's matches.
    lone = json.loads('"\\ud800"')
    for schema in ({"const": lone}, {"enum": [lone, "a"]}, {"enum": [lone, "é", None]}):
        s = compile_schema(schema)
        listed = schema.get("enum", [lone])
        assert all(s.is_valid(value) for value in listed)
        assert not any(s.is_valid(value) for value in (lone * 2, "\udc00", _Word(lone), "?"))
    compiler = Compiler({"const": lone})
    compiler.compile(compiler.root)
    assert compiler.patterns == {}


def test_a_text_of_a_subclass_is_the_text_it_holds():
    """A value outside the exact types is compared as the JSON value it stands for."""

    class Word(str):
        __slots__ = ()

    assert json_key(Word("a")) == json_key("a")
    assert json_key({"k": Word("a")}) == json_key({"k": "a"})
    assert not compile_schema({"uniqueItems": True}).is_valid([Word("a"), "a"])


def _evaluated_leaf(rng):
    return rng.choice([True, {"type": "integer"}, {"const": 1}, {"type": "string"}])


#: The keywords that evaluate beside each `unevaluated*`: how often one is drawn, and as what.
_EVALUATE: dict[str, list[tuple[float, str, Any]]] = {
    "unevaluatedProperties": [
        (
            0.6,
            "properties",
            lambda rng: {k: _evaluated_leaf(rng) for k in rng.sample("abc", rng.randint(1, 2))},
        ),
        (0.4, "required", lambda rng: rng.sample("abc", 1)),
        (0.1, "patternProperties", lambda rng: {rng.choice(["^a", "[bc]"]): _evaluated_leaf(rng)}),
        (0.05, "additionalProperties", _evaluated_leaf),
    ],
    "unevaluatedItems": [
        (0.5, "prefixItems", lambda rng: [_evaluated_leaf(rng) for _ in range(rng.randint(1, 2))]),
        (0.4, "contains", _evaluated_leaf),
        (0.1, "items", _evaluated_leaf),
    ],
}


def _evaluating(rng, keyword, depth):
    """Draw a schema over what `keyword` reads: the keywords that evaluate, and those in place."""
    schema: dict[str, Any] = {
        name: draw(rng) for often, name, draw in _EVALUATE[keyword] if rng.random() < often
    }
    if depth and rng.random() < 0.75:
        inner = [_evaluating(rng, keyword, depth - 1) for _ in range(rng.randint(1, 4))]
        kind = rng.choice(["allOf", "anyOf", "oneOf", "if", "not", "$ref", "dependentSchemas"])
        if kind == "if":
            schema |= dict(zip(("if", "then", "else"), inner, strict=False))
        elif kind == "$ref":
            schema[kind] = f"#/$defs/d{rng.randrange(depth)}"
        elif kind == "dependentSchemas":
            schema[kind] = {rng.choice("abc"): inner[0]}
        else:
            schema[kind] = inner[0] if kind == "not" else inner
    if rng.random() < 0.08:
        schema[keyword] = rng.choice([False, _evaluated_leaf(rng)])
    return schema


@pytest.mark.parametrize("keyword", ["unevaluatedProperties", "unevaluatedItems"])
@pytest.mark.parametrize("seed", range(6))
def test_unevaluated_keywords_agree_with_the_jsonschema_package_on_random_schemas(keyword, seed):
    """What the cases evaluate is what the subschemas that hold do, whichever those are."""
    rng = random.Random(seed)
    values: list[Any] = [3]
    for size in range(4):
        if keyword == "unevaluatedItems":
            values += map(list, itertools.product([1, "s"], repeat=size))
            continue
        for keys in itertools.combinations("abcd", size):
            values += (
                dict(zip(keys, held, strict=True))
                for held in itertools.product([1, "s"], repeat=size)
            )
    read = 0
    for _ in range(60):
        schema = _evaluating(rng, keyword, 3)
        # A definition refers to earlier ones alone, so none reaches itself.
        defs = {f"d{i}": _evaluating(rng, keyword, i) for i in range(3)}
        schema |= {keyword: rng.choice([False, False, {"type": "integer"}]), "$defs": defs}
        try:
            s = compile_schema(schema)
        except Unsupported:
            continue
        read += 1
        package = jsonschema.Draft202012Validator(schema)
        for value in values:
            assert s.is_valid(value) == package.is_valid(value), (schema, value)
    assert read > 50
