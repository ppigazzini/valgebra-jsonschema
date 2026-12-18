r"""Compile JSON Schema (draft 2020-12) into valgebra sets over the JSON value universe.

valgebra ships no JSON Schema import, because its universe is every Python value and JSON
has no bytes, tuples or classes. Here the universe is fixed to what ``json.loads`` returns
-- ``None``, ``bool``, ``int``, ``float``, ``str``, ``list`` and ``dict`` with ``str`` keys,
nested -- and on that universe the translation is exact for the keywords it accepts.

Each assertion keyword constrains one kind of instance and passes every other kind, so
``{"minimum": 3}`` admits ``"a"``. A keyword therefore compiles to a *guarded* set,
``complement(kind) | refined``, and a schema object to the meet of its keywords and the
universe. That is the keyword-wise semantics of modern JSON Schema read as set algebra, a
typed assertion trivially satisfied by an instance not of its type and a schema object its
keywords applied in turn (Attouche et al. 2024, §4.2, §4.5), and it is what lets valgebra
decide inclusion, equivalence and emptiness between two compiled schemas.

Two places where JSON Schema's model is not Python's are handled rather than inherited:

- **Numbers compare by value.** ``1`` and ``1.0`` are one number in JSON Schema and
  ``True`` is not a number, so ``integer`` is an ``int`` that is not a ``bool`` or a
  ``float`` that is a multiple of 1, and ``enum``/``const`` admit both spellings of an
  integral constant.
- **``pattern`` searches, in ECMA-262's dialect.** ECMA-262 ``test`` is unanchored and
  valgebra's ``Regex`` matches the whole string, so ``p`` compiles to
  ``(?s:.*)(?:p)(?s:.*)``, after `ecma` reads ``p`` by ECMA-262's grammar under the
  ``u`` flag and writes it back with nothing valgebra's engine reads otherwise.

Some keywords have no counterpart in valgebra's set language: ``uniqueItems`` compares the
items, a ``minContains`` past one or a ``maxContains`` past zero counts them, a ``multipleOf``
whose step is a fraction not in halves needs decimal arithmetic, a ``propertyNames`` that is
neither words nor a list of names gives its keys by no pattern, and a ``patternProperties`` in
a schema past valgebra's limit is more clauses than it holds. They compile to *opaque*
predicates: membership stays exact, while a relation that has to look inside one answers
"undecided", never a wrong proof. What a set still says of such a keyword is written beside its
predicate, so a relation it settles is decided. `Compiler.opaque` lists the ones a schema used.

A keyword outside the supported set raises `Unsupported` naming it. A compiler that
skipped an assertion it did not understand would admit values the schema refuses, and
every inclusion decided from it would be wrong.
"""

from __future__ import annotations

import contextlib
import functools
import itertools
import json
import math
import re
from collections import Counter
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping, Sequence
from collections.abc import Set as AbstractSet
from dataclasses import dataclass
from decimal import Decimal
from fractions import Fraction
from typing import Annotated, Any, Literal, NamedTuple, TypeAlias
from urllib.parse import quote, unquote, urljoin
from weakref import WeakValueDictionary

from annotated_types import Ge, Gt, Le, Lt, MaxLen, MinLen, MultipleOf

from valgebra_jsonschema._valgebra import (
    MAX_SCHEMA_DEPTH,
    MAX_SCHEMA_NODES,
    NOT_BOOL,
    Asked,
    Regex,
    Validator,
    complement,
    each,
    exactly_one,
    fixed,
    guard,
    has,
    implies,
    intersection,
    nothing,
    opaque,
    recursive,
    union,
)
from valgebra_jsonschema.formats import INTEGER_FORMATS, LANGUAGES, PREDICATES, READ

#: The floats ``json.loads`` returns for a JSON number: every float but NaN. RFC 8259 §6 has
#: no NaN, which ``json.loads`` builds from the token ``NaN`` alone, and so a NaN is a value
#: of no schema. An infinity is ``json.loads``'s reading of a number past the float range,
#: ``1e400`` or a 400-digit decimal with a fraction, and stands for those.
JSON_FLOAT = Annotated[float, Ge(-math.inf)]

#: Every value ``json.loads`` returns for a JSON text.
JSON = recursive(lambda j: union(None, bool, int, JSON_FLOAT, str, [j], {str: j}))

NULL = Validator(None)
BOOLEAN = Validator(bool)
#: JSON Schema's integer: a number with no fractional part, however it is written. A
#: multiple of 1 holds no NaN and no infinity.
INTEGER = intersection(union(int, Annotated[float, MultipleOf(1)]), NOT_BOOL)
NUMBER = intersection(union(int, JSON_FLOAT), NOT_BOOL)
STRING = Validator(str)
ARRAY = Validator([JSON])
OBJECT = Validator({str: JSON})

KINDS: Mapping[str, Validator[Any]] = {
    "null": NULL,
    "boolean": BOOLEAN,
    "integer": INTEGER,
    "number": NUMBER,
    "string": STRING,
    "array": ARRAY,
    "object": OBJECT,
}

#: Keywords that carry no assertion in draft 2020-12. ``format`` is among them: the
#: format-annotation vocabulary is the default, and an annotation admits every value.
ANNOTATIONS = frozenset(
    {
        "$schema",
        "$vocabulary",
        "$comment",
        "title",
        "description",
        "default",
        "examples",
        "deprecated",
        "readOnly",
        "writeOnly",
        "format",
        "contentEncoding",
        "contentMediaType",
        "contentSchema",
        "$defs",
        "definitions",
    }
)

DRAFT = "https://json-schema.org/draft/2020-12/schema"
DRAFT7 = frozenset(
    {
        "http://json-schema.org/draft-07/schema#",
        "http://json-schema.org/draft-07/schema",
        "https://json-schema.org/draft-07/schema#",
        "https://json-schema.org/draft-07/schema",
    }
)
#: Draft 2019-09, which `OLDER` names by the year its URIs carry.
DRAFT2019 = 2019
#: Draft 4, whose bounds `exclusiveMinimum` and `exclusiveMaximum` are flags.
DRAFT4 = 4
#: The older drafts `upgrade` rewrites, by the ``$schema`` URIs that name them.
OLDER = {
    **{uri.replace("07", draft): int(draft) for draft in ("07", "06", "04") for uri in DRAFT7},
    **{
        f"{scheme}://json-schema.org/draft/2019-09/schema{end}": DRAFT2019
        for scheme in ("http", "https")
        for end in ("", "#")
    },
}


def older(schema: object) -> int | None:
    """Return the older draft -- 2019, 7, 6 or 4 -- a document's ``$schema`` names, or None."""
    uri = schema.get("$schema") if isinstance(schema, dict) else None
    return OLDER.get(uri) if isinstance(uri, str) else None


#: Draft 2020-12 keywords translated to sets: exactly, or as an opaque predicate
#: (`Compiler.opaque` records which), or read as part of a sibling's group; and
#: ``dependencies``, which its meta-schema still defines.
SUPPORTED = frozenset(
    {
        "$id",
        "$anchor",
        "$dynamicAnchor",
        "$ref",
        "$dynamicRef",
        "prefixItems",
        "items",
        "contains",
        "additionalProperties",
        "properties",
        "patternProperties",
        "dependentSchemas",
        "propertyNames",
        "if",
        "then",
        "else",
        "allOf",
        "anyOf",
        "oneOf",
        "not",
        "type",
        "const",
        "enum",
        "multipleOf",
        "maximum",
        "exclusiveMaximum",
        "minimum",
        "exclusiveMinimum",
        "maxLength",
        "minLength",
        "pattern",
        "maxItems",
        "minItems",
        "uniqueItems",
        "maxContains",
        "minContains",
        "maxProperties",
        "minProperties",
        "required",
        "dependentRequired",
        "dependencies",
        "unevaluatedProperties",
        "unevaluatedItems",
    }
)

#: Draft 2019-09 keywords that assert something where `upgrade` does not read them. Every
#: other keyword with no handler is outside the vocabularies, so an annotation.
REFUSED = frozenset({"$recursiveRef", "$recursiveAnchor"})


class Unsupported(ValueError):  # noqa: N818 - the name is the sentence a caller reads
    """A schema uses a keyword or form this compiler does not translate."""


#: How a refusal of valgebra's own starts, which `compile_schema` reads.
_PAST_VALGEBRAS_LIMIT = "valgebra refuses the schema"


class _DynamicScope(Exception):  # noqa: N818 - a signal inside the compiler, never raised past it
    """A ``$dynamicRef`` reads the dynamic scope: the compilation starts again keeping one."""


class UnsupportedDialect(Unsupported):
    """A document's ``$schema`` names a dialect this compiler does not read.

    The Model Context Protocol has an implementation fail on such a schema with an error
    saying the dialect is not supported, so a server can tell it from a refused keyword.
    """


#: The kind each family of assertion keywords constrains, the kind its guard complements,
#: and the ``type`` names in it. An array's and an object's guard complements the bare
#: ``list`` and ``dict``: every compiled set is met with the JSON values, inside which
#: ``~list`` and ``~[JSON]`` agree, and valgebra's set reading decides the complement of the
#: bare kind where it declines that of the recursive one.
FAMILIES: Mapping[str, tuple[Validator[Any], Validator[Any], frozenset[str]]] = {
    "number": (NUMBER, NUMBER, frozenset({"integer", "number"})),
    "string": (STRING, STRING, frozenset({"string"})),
    "array": (ARRAY, Validator(list), frozenset({"array"})),
    "object": (OBJECT, Validator(dict), frozenset({"object"})),
}


def _number(*bounds: object) -> Validator[Any]:
    """Return the integers and the floats under every one of ``bounds``, ``bool`` left out."""
    return intersection(union(Annotated[int, *bounds], Annotated[float, *bounds]), NOT_BOOL)


def _constant(value: object) -> Validator[Any]:
    """Return the JSON values equal to ``value`` under JSON Schema's equality.

    Numbers compare by value and never equal a boolean; arrays and objects compare
    element-wise and key-wise, so a constant compiles structurally rather than as one
    `Literal`, which would compare with Python's ``==`` and admit ``True`` for ``1``. An
    infinity is `json.loads`'s reading of a number past the float range, such as ``1e400``,
    and equals the instance read from the same text, as ``type`` and ``maximum`` read it;
    ``nan`` is no JSON value, so a constant of it holds none.
    """
    if value is None or isinstance(value, (bool, str)):
        return _literal_set(value)
    if isinstance(value, (int, float)):
        if isinstance(value, float) and math.isnan(value):
            return nothing
        return _number_set(value)
    if isinstance(value, list):
        return fixed([_constant(v) for v in value])
    if isinstance(value, dict):
        record = Validator({_record_key(k, required=True): _constant(v) for k, v in value.items()})
        return intersection(record, *_carried(value))
    msg = f"constant {value!r} is not a JSON value"
    raise Unsupported(msg)


@functools.lru_cache(maxsize=4096, typed=True)
def _literal_set(value: object) -> Validator[Any]:
    """Return the set of ``value`` alone, kept while it is among the last 4096 asked.

    A set is a value, and building one through `typing.Literal` costs more than reading it
    back: typing keeps the last 128 literals it built, and a document lists more. Compiling
    each schema of the corpus study once, in one process, builds 191,511 literals, 38,065
    of them distinct.
    """
    return Validator(_literal(value))


@functools.lru_cache(maxsize=4096, typed=True)
def _number_set(value: float) -> Validator[Any]:
    """Return the set of the number ``value`` in each of its spellings, kept as `_literal_set`."""
    return union(*(_literal(v) for v in spellings(value)))


def spellings(value: float) -> list[float]:
    """Return the Python values that spell one JSON number: ``1`` and ``1.0``.

    An integer has a float spelling only when the float is the same number. Above 2**53 a
    float rounds, so ``9007199254740993`` and ``9007199254740992.0`` are two numbers, and
    past the float range there is no float spelling at all.
    """
    if isinstance(value, float):
        return [value, int(value)] if value.is_integer() else [value]
    try:
        twin = float(value)
    except OverflowError:
        return [value]
    return [value, twin] if twin == value else [value]


def _literal(value: object) -> object:
    return Literal[value]  # ty: ignore[invalid-type-form]


#: The code points UTF-16 pairs; a string holding one alone is no Unicode text.
_SURROGATES = range(0xD800, 0xE000)


def _record_key(key: str, *, required: bool) -> str:
    """Return ``key`` as valgebra's record literal spells it.

    The literal reads a trailing ``?`` as "optional" and strips one, so an optional key is
    written with one more, and a required key that ends in ``?`` is written as an optional
    one and met with `has`, which names it whole (`_carried`).
    """
    name = key if type(key) is str and key.isascii() else _field(key)
    return name if required and not name.endswith("?") else f"{name}?"


def _of_record(record: dict[object, object], required: Collection[str]) -> Validator[Any]:
    """Return the set of ``record``, met with what `_carried` returns where it returns any."""
    carried = _carried(required)
    return intersection(record, *carried) if carried else Validator(record)


def _carried(required: Collection[str]) -> list[Validator[Any]]:
    """Return the presence of each required key the record literal writes as optional."""
    return [has(key) for key in required if key.endswith("?")]


def _field(key: object) -> str:
    if not isinstance(key, str):
        msg = f"property name {key!r} is no string, as a JSON object's every key is"
        raise Unsupported(msg)
    # Scan only a key holding a code point past ASCII, as no surrogate is one: `isascii`
    # reads a flag the string carries, and the scan reads each character in Python.
    if not key.isascii() and any(ord(ch) in _SURROGATES for ch in key):
        msg = f"property name {key!r} holds a lone surrogate, which is no Unicode text"
        raise Unsupported(msg)
    return key


def _whole(parts: list[object], *, met: bool) -> Validator[Any]:
    """Return the meet of a schema's keyword sets, with the universe where ``met``."""
    if met:
        return intersection(*parts, JSON)
    return _body(parts) if parts else JSON


#: The keywords whose set lies inside `ARRAY`, or `OBJECT`, where ``type`` names that kind alone.
_INSIDE_ARRAY = frozenset({"items", "prefixItems"})
_INSIDE_OBJECT = frozenset({"properties", "required", "additionalProperties", "patternProperties"})


def _implied(
    c: Compiler, parts: list[object], schema: dict[str, Any], typed: frozenset[str]
) -> list[object]:
    """Return ``parts`` without the universe's kind ``type`` adds where another part implies it.

    Where ``type`` names arrays alone, ``items`` and ``prefixItems`` compile to lists whose
    every item is a compiled subschema, and where it names objects alone, the object group
    compiles to a record whose every value is one: each compiled subschema lies inside the
    universe, so that set lies inside `ARRAY` or `OBJECT`, and the meet with the kind is the
    same set, with a walk reading every value it holds a second time. ``patternProperties``
    read by a predicate is one over every ``dict``, which implies no kind.
    """
    if typed == {"array"} and not _INSIDE_ARRAY.isdisjoint(schema):
        return [part for part in parts if part is not ARRAY]
    if (
        typed == {"object"}
        and not _INSIDE_OBJECT.isdisjoint(schema)
        and ("patternProperties" not in schema or c.by_clauses)
    ):
        return [part for part in parts if part is not OBJECT]
    return parts


def _body(parts: list[object]) -> Validator[Any]:
    """Return the meet of a schema's keyword sets alone: everything, for none.

    The meet of one validator is that validator: `intersection` would copy it into a new
    one, schema, constants and definitions alike, and most schema objects hold one keyword
    set, a ``$ref`` among them. Handing the set itself on also lets a ``oneOf`` that names
    one target twice ask its question of one object (`exactly_one`).
    """
    if len(parts) == 1 and isinstance(only := parts[0], Validator):
        return only
    # valgebra's meet of none is `anything`.
    return intersection(*parts)


def _past_valgebras_limit(exc: ValueError) -> Unsupported:
    """Return valgebra's refusal of a set as a refusal of the schema.

    Its nesting limit, its node bound and a key that is no Unicode text refuse the schema,
    and a caller handles them as `Unsupported`.
    """
    return Unsupported(f"{_PAST_VALGEBRAS_LIMIT}: {exc}")


@dataclass(frozen=True, slots=True)
class Keyword:
    """A keyword a caller registers: the kind of instance it reads, and whether one holds it.

    ``holds`` takes an instance of ``kind`` and the keyword's value in the schema, and answers
    whether the instance meets it. Registering one is the explicit agreement draft 2020-12
    asks before an implementation supports a keyword it does not define (draft 2020-12, section
    6.5): it asserts there, where an unregistered one is an annotation.
    """

    kind: Literal["number", "string", "array", "object"]
    holds: Callable[[Any, Any], bool]


#: The Python type each kind a registered keyword reads is checked as, a bool being no number.
_KINDS: Mapping[str, object] = {
    "number": int | float,
    "string": str,
    "array": list[Any],
    "object": dict[str, Any],
}


class _Site(NamedTuple):
    """A subschema met on the way to a value, and what `Compiler.keywords_failed` names it by."""

    node: object
    #: The base URI around it.
    base: str
    #: Its location along the evaluation path, and the applicator that led to it.
    where: str
    by: str
    #: The part of the instance it applies to.
    value: object


#: No value: what a step that leads nowhere in an instance answers.
_ABSENT = object()


def _at(value: object, step: object) -> object:
    """Return the field or item one ``step`` inside ``value``, or `_ABSENT`."""
    if isinstance(value, Mapping):
        return value.get(step, _ABSENT)
    if isinstance(value, list) and isinstance(step, int) and 0 <= step < len(value):
        return value[step]
    return _ABSENT


#: What a predicate's test reads when a value is checked: the sets its subschemas compile to.
_Sets: TypeAlias = Callable[[], Sequence[Validator[Any]]]
#: What makes a predicate's test of the sets it reads, and of what it holds beside them.
_Test: TypeAlias = Callable[..., Callable[[Any], bool]]


#: The test of each group of sets a living schema holds, by what it was made from: a schema
#: compiled while another holds one is given the same, whatever was compiled between them.
_SHARED: WeakValueDictionary[tuple[object, ...], Callable[[Any], bool]] = WeakValueDictionary()


def _shared(
    test: _Test, sets: tuple[Validator[Any], ...], beside: tuple[object, ...]
) -> Callable[[Any], bool]:
    """Return ``test`` of ``sets``, the one a schema holds where one does.

    Two validators are equal where their normal forms are, and equal ones denote one set.
    """
    made = sets[0].is_valid if test is _in_it else test(lambda: sets, *beside)
    return _SHARED.setdefault((test, sets, beside), made)


def _built_once(read: Sequence[tuple[Validator[Any], Callable[[], Validator[Any]]]]) -> _Sets:
    """Return the sets of ``read``, got at the first call and kept for every call after.

    A set holding the placeholder of a fixpoint is compiled at the first check that asks for
    it (`Compiler.compile_closed`), and every check asks for each, so the getters are read
    once, not at each value. Two threads that find none kept both read them, and a getter
    hands each the set it compiled first.
    """
    built: tuple[Validator[Any], ...] | None = None

    def parts() -> Sequence[Validator[Any]]:
        nonlocal built
        if built is None:
            built = tuple(get() for _, get in read)
        return built

    return parts


def _in_it(parts: _Sets) -> Callable[[Any], bool]:
    """Return the test of a value in the one set given."""

    def held(value: object) -> bool:
        return parts()[0].is_valid(value)

    return held


class _Opened:
    """What a compiler keeps for the sets a fixpoint being built leaves open."""

    __slots__ = ("copies", "edges", "reached", "texts")

    def __init__(self) -> None:
        #: Each array and object of the documents beside its copy (`Compiler.compile_closed`).
        self.copies: dict[int, tuple[object, Any]] = {}
        #: Each schema a reference names beside its text, by its identity, and what references
        #: reach, by the ones it begins at (`Compiler._source`).
        self.texts: dict[int, tuple[object, str | None]] = {}
        self.reached: dict[frozenset[tuple[str, str]], frozenset[object] | None] = {}
        #: The references in a node's subtree that name a schema, each with the base it
        #: resolves against, by the node and the base URI around it (`Compiler._edges_under`).
        self.edges: dict[_Target, tuple[object, tuple[tuple[str, str], ...]]] = {}


def _text(document: object) -> str | None:
    """Return ``document`` written as JSON, one text for one JSON value, None for no JSON value.

    An annotation may hold any object. JSON writes a tuple as an array and a key that is no
    string as one, so what reads back as another value has no text.
    """
    try:
        text = json.dumps(document, sort_keys=True)
    except (TypeError, ValueError):
        return None
    return text if json.loads(text) == document else None


#: The kinds of JSON values, an integer being a number.
_EVERY_KIND = frozenset({"null", "boolean", "number", "string", "array", "object"})
_OBJECT_ALONE = frozenset({"object"})
#: The set of the one name a single ``type`` holds, by the name.
_NAMED_ALONE = {name: frozenset({name}) for name in KINDS}
#: The kind a single ``type`` names.
_KIND_NAMED = {name: frozenset({name}) for name in _EVERY_KIND} | {"integer": frozenset({"number"})}
#: The types of a value that holds no other. A walk asks whether a value's exact type is one of
#: them first, which costs a third of `isinstance`, and most values of a document are.
_LEAVES = frozenset({type(None), bool, int, float, str})
#: The kind of each type a JSON document decodes to.
_KIND_OF: Mapping[type, str] = {
    type(None): "null",
    bool: "boolean",
    int: "number",
    float: "number",
    str: "string",
    list: "array",
    dict: "object",
}
#: The samples an outline tells of, as bits: `{}`, `[{}]`, `[]`, ``""``, ``0``, ``null`` and
#: ``true``.
_NO_KEY, _ONE_ITEM, _NO_ITEM, _NO_TEXT, _ZERO, _NULL, _TRUE = (1 << at for at in range(7))
#: The samples of each kind.
_OF_A_KIND_HELD = {
    "object": _NO_KEY,
    "array": _ONE_ITEM | _NO_ITEM,
    "string": _NO_TEXT,
    "number": _ZERO,
    "null": _NULL,
    "boolean": _TRUE,
}
#: How many references one outline follows (`Compiler.outline`).
_HOPS = 4
#: The keywords that may refuse a sample of any kind and that an outline does not read: it
#: reads `required`, the least and greatest counts of an object and a list, `$ref`, `allOf`,
#: `anyOf` and `oneOf`, and a keyword of none of these sets refuses no sample.
_DECIDING = frozenset({"$dynamicRef", "if", "not", "const", "enum"})
#: The keywords that may refuse an object for its keys and that `Compiler.hold` does not read.
_OF_KEYS = _DECIDING - {"not"} | {
    "propertyNames",
    "dependentRequired",
    "dependentSchemas",
    "unevaluatedProperties",
}
#: The keywords that may refuse the empty string.
_OF_TEXT = frozenset({"pattern", "minLength", "format"})
#: The keywords that may refuse zero, a multiple of every number.
_OF_SIZE = frozenset({"minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum", "format"})
#: The keywords reading a list's first item by its place, or counting it.
_PLACED = frozenset({"prefixItems", "contains", "unevaluatedItems"})


#: ``type`` with the annotations that carry nothing a compile reads, and with ``format`` where
#: it annotates.
_KIND_ALONE = frozenset(
    {"type", "title", "description", "default", "examples", "$comment", "deprecated"}
    | {"readOnly", "writeOnly"}
)
_KIND_AND_FORMAT = _KIND_ALONE | {"format"}
#: ``$ref`` with the same annotations.
_REFERENCE_ALONE = _KIND_ALONE - {"type"} | {"$ref"}


#: A pattern matching one word and no more, or one of several: no character of it but the
#: anchors, the group and the bars means anything but itself.
_WORDS = re.compile(r"\^(?:([\w @:/-]+)|\((?:\?:)?([\w @:/|-]+)\))\$")


def _spelled_out(schema: Mapping[str, Any]) -> list[Any] | None:
    """Return the values the text of ``schema`` lists, every value it holds among them, or None.

    A ``const`` and an ``enum`` list them, and so does the ``pattern`` of a string that is one
    word, or one of several, between its anchors: `^(left|right)$` is two values.
    """
    if "const" in schema:
        return [schema["const"]]
    if "enum" in schema:
        return schema["enum"]
    if "pattern" in schema and schema.get("type") == "string":
        words = _WORDS.fullmatch(schema["pattern"])
        return (words[1] or words[2]).split("|") if words else None
    return None


def _kinds_named(schema: Mapping[str, Any]) -> frozenset[str]:
    """Return the kinds the ``type`` of ``schema`` names, and every one without it."""
    if "type" not in schema:
        return _EVERY_KIND
    named = schema["type"]
    if isinstance(named, str):
        return _KIND_NAMED[named]
    return frozenset().union(*(_KIND_NAMED[name] for name in named))


def _kinds_of(values: list[Any]) -> frozenset[str]:
    """Return the kinds ``values`` are of: every one where a value is of no type of a document."""
    types = set(map(type, values))
    return frozenset(map(_KIND_OF.__getitem__, types)) if types <= _KIND_OF.keys() else _EVERY_KIND


class _Outline:
    """What a schema's text says of the values it holds, read with no set built.

    ``kinds`` are the kinds they are of, and ``samples`` which small values are surely among them,
    as bits (`_NO_KEY`). ``listed`` holds the keys (`json_key`) of the values a ``const`` or an
    ``enum`` confines them to, or None. ``met`` holds the schema objects each value satisfies
    whole, with the base URI inside each, ``either`` the outlines of the branches of each `anyOf`
    and `oneOf` among them, and ``tags`` what `Compiler.tag` read of a key.
    """

    __slots__ = ("either", "kinds", "listed", "met", "samples", "tags")

    def __init__(
        self,
        kinds: frozenset[str],
        samples: int = 0,
        listed: frozenset[object] | None = None,
        met: Sequence[tuple[dict[str, Any], str]] = (),
        either: Sequence[Sequence[_Outline]] = (),
    ) -> None:
        self.kinds, self.samples, self.listed, self.met = kinds, samples, listed, met
        self.either = either
        self.tags: dict[str, tuple[frozenset[str], frozenset[object] | None]] = {}

    def beside(self, other: _Outline) -> _Outline:
        """Return the outline of the values both hold."""
        if self.listed is None or other.listed is None:
            listed = other.listed if self.listed is None else self.listed
        else:
            listed = self.listed & other.listed
        return _Outline(
            self.kinds & other.kinds,
            self.samples & other.samples,
            listed,
            [*self.met, *other.met],
            [*self.either, *other.either],
        )


def _disjoint(sets: Sequence[AbstractSet[object]]) -> bool:
    """Return whether no two of ``sets`` share a member."""
    return sum(map(len, sets)) == len(set().union(*sets))


def _held(branches: Sequence[_Outline], *, once: bool) -> int:
    """Return the samples surely in one of ``branches``, or, ``once``, in exactly one.

    A sample is surely outside a branch holding no value of its kind.
    """
    held = 0
    for branch in branches:
        held |= branch.samples
    if once:
        for kind, samples in _OF_A_KIND_HELD.items():
            if held & samples and sum(kind in branch.kinds for branch in branches) > 1:
                held &= ~samples
    return held


#: The outlines of ``true``, of ``false``, and of a schema past the references followed.
_HOLDS_ALL = _Outline(_EVERY_KIND, sum(_OF_A_KIND_HELD.values()))
_HOLDS_NONE = _Outline(frozenset())
_UNREAD = _Outline(_EVERY_KIND)
#: The outline of a schema object that is one ``type`` and no more, by the type.
_OF_KIND = {
    name: _Outline(kinds, sum(_OF_A_KIND_HELD[kind] for kind in kinds))
    for name, kinds in _KIND_NAMED.items()
}


class Compiler:
    """Compile one root document, resolving ``$ref`` against it.

    A reference is compiled as a `valgebra.recursive` fixpoint over its target, so a
    schema that names itself (a tree, a linked list) compiles to the recursive set it
    denotes rather than looping. A target is compiled once and reused.

    A compiler answers one thread at a time: a question compiles on stacks the compiler
    holds, the base URI around the schema read among them, so two threads asking at once
    may each read the other's.
    """

    # More attributes than CPython keeps in an object itself: a slot is read at its place, where
    # each would be looked up in a dict.
    __slots__ = (
        "_alike",
        "_anchors",
        "_around",
        "_bases",
        "_beside_a_kind",
        "_bound",
        "_by_clauses",
        "_by_predicate",
        "_claimed_twice",
        "_done",
        "_dynamic",
        "_dynamic_in",
        "_dynamic_scope",
        "_escaped",
        "_exact",
        "_indexed",
        "_located",
        "_open",
        "_opened",
        "_outlines",
        "_placed",
        "_recursive",
        "_refused",
        "_resources",
        "_root_base",
        "_root_read",
        "_scope",
        "_scoped",
        "_shaped",
        "_sizes",
        "_subtree_references",
        "_typed",
        "_used",
        "_walking",
        "_walks",
        "asked",
        "assert_format",
        "by_clauses_read",
        "by_predicate_read",
        "compiled",
        "documents",
        "ignored",
        "keywords",
        "nesting_read",
        "opaque",
        "patterns",
        "root",
    )

    def __init__(
        self,
        root: object,
        *,
        assert_format: bool | Collection[str] = False,
        by_clauses: bool = True,
        by_predicate: bool = False,
        documents: Mapping[str, object] | None = None,
        keywords: Mapping[str, Keyword] | None = None,
    ) -> None:
        self.root = root
        #: The keywords the caller registers, each asserting on its kind as a predicate.
        self.keywords: Mapping[str, Keyword] = keywords or {}
        if self.keywords and (
            defined := sorted(
                name
                for name in self.keywords
                if name in _HANDLERS or name in ANNOTATIONS or name in REFUSED or name in _GROUPS
            )
        ):
            named = ", ".join(map(repr, defined))
            msg = f"{named}: a keyword draft 2020-12 defines is not registered"
            raise ValueError(msg)
        #: The documents a reference may name beside this one, by the URI each is retrieved
        #: by; a reference to any other is refused, and none is fetched.
        self.documents: Mapping[str, object] = documents or {}
        self._by_clauses = by_clauses
        #: How many times a compile has read `by_clauses`: where none has, the other setting
        #: compiles each schema this compiler compiled as it did. Naming a set whose compile
        #: read it counts as a read.
        self.by_clauses_read = 0
        self._by_predicate = by_predicate
        #: How many times a compile has read `by_predicate`, as a ``oneOf`` and a reference do.
        self.by_predicate_read = 0
        #: Which ``format`` values assert, which draft 2020-12 leaves to the caller's request:
        #: every one, none, or the ones named, any other an annotation beside them.
        self.assert_format: bool | frozenset[str] = _asserting(assert_format)
        #: The keywords a schema object may hold and be one kind whole (`_at_once`).
        self._beside_a_kind = _KIND_AND_FORMAT if self.assert_format is False else _KIND_ALONE
        self.opaque: set[str] = set()
        #: Keywords outside draft 2020-12's vocabularies, which it says to treat as
        #: annotations, and those an older draft ignores that `upgrade` dropped (`_Dropped`):
        #: they assert nothing, and each one met is recorded here.
        self.ignored: set[str] = set()
        #: The schema's texts of each pattern compiled whole, by the text valgebra was given
        #: for it, which a failure names; `reworded` names the failure by the schema's text.
        self.patterns: dict[str, set[str]] = {}
        #: Each target by its node and the base URI around it, which every reference
        #: inside it resolves against.
        self._done: dict[_Key, Validator[Any]] = {}
        self._open: dict[_Key, Validator[Any]] = {}
        #: The open fixpoints whose placeholder each reference returned, in order.
        self._used: list[_Key] = []
        #: Sets built around open placeholders, with the fixpoints they need open: each is
        #: reused while those are, and dropped when one closes.
        self._scoped: dict[_Key, tuple[Validator[Any], frozenset[_Key]]] = {}
        #: Whether the dynamic scope is kept: set where a ``$dynamicRef`` reads it, and then
        #: each schema object compiles under the binding of each dynamic anchor the
        #: outermost resource entered sets (draft 2020-12, sections 7.1 and 8.2.3.2).
        self._dynamic_scope = False
        self._scope: list[_Scope] = [()]
        #: Whether `below` walks keeping no scope, which a ``$dynamicRef`` ends.
        self._walking = False
        #: Each schema object a dynamic scope binds a name to, by its target.
        self._bound: dict[_Target, tuple[object, str]] = {}
        #: Each resource's dynamic anchors by name, by the resource's URI: `_index` fills it.
        self._dynamic_in: dict[str, dict[str, tuple[object, str]]] = {}
        #: Whether each target reaches itself through references.
        self._recursive: dict[_Target, bool] = {}
        #: What the references in a node's subtree name (`_named_under`), by the node and the
        #: base URI around it, with the node held.
        self._subtree_references: dict[_Target, tuple[object, _Named]] = {}
        #: What each reference names from a base URI, and the base around it (`_locate`): one
        #: schema for the whole compile, as the document compiled names its own URI before
        #: `_index` runs and after.
        self._located: dict[tuple[str, str], tuple[object, str]] = {}
        #: The base URI and the pointer from its resource's root of each schema object of the
        #: document, by identity, read at the first `at` crossing a reference (`_places`).
        self._placed: dict[int, tuple[str, str]] | None = None
        #: The base URI around each schema object of the document, None for one placed under
        #: two (`_arounds`), read at the first subschema compiled or reference resolved within.
        self._around: dict[int, str | None] | None = None
        #: What each location kept names, and its absolute location (`_walked`): those that
        #: enter no reference's target twice, as many as the document's paths.
        self._walks: dict[str, tuple[object, str | None]] = {}
        #: Each pair of ``oneOf`` branches asked whether it meets (`exactly_one`).
        self.asked: Asked = {}
        #: What each schema's text says of its values, by the schema and the base around it.
        self._outlines: dict[_Target, _Outline] = {}
        #: Each schema object whose shapes were checked, held by its identity.
        self._shaped: dict[int, dict[str, Any]] = {}
        #: Each resource by its URI and each anchor by its resource's URI and its name, with
        #: the base URI around the schema object it names: `_index` fills both at the first
        #: reference past the root's own resource, which most documents never make.
        self._root_base = _within("", root)
        self._resources: dict[str, tuple[object, str]] = {}
        self._anchors: dict[tuple[str, str], tuple[object, str]] = {}
        #: Each URI two schema objects of one document claim, and each anchor, by its
        #: resource's URI and its name, two of one resource set: `_index` fills it, and a
        #: reference naming one is refused.
        self._claimed_twice: set[str | tuple[str, str]] = set()
        #: Why each supplied document a reference may not read is refused, by its URI.
        self._refused: dict[str, str] = {}
        #: How many schema objects set each ``$dynamicAnchor`` name, over every document.
        self._dynamic: dict[str, int] = {}
        #: Whether the documents are indexed, and whether the root has passed `_read_root`.
        self._indexed, self._root_read = False, False
        #: Whether `upgrade` read the root's nesting, for `_read_root` to leave.
        self.nesting_read = False
        #: The base URI inside each schema object being compiled.
        self._bases: list[str] = [""]
        self._typed: list[frozenset[str] | None] = []
        #: Whether a keyword of each schema being compiled has guarded itself past the
        #: universe (`guard`): only then does the schema need its meet with ``JSON``.
        self._escaped: list[bool] = []
        #: How many schema objects were compiled, a set a reference names again counting as
        #: many as it took (`_sizes`): the difference over one part is the part's size.
        self.compiled = 0
        self._sizes: dict[_Key, int] = {}
        #: The set of each target whose compile read `by_clauses` nowhere, which is the same set
        #: under either setting of it, and of each that read `by_predicate` nowhere either:
        #: `replace` hands them on. Each stands beside its schema, so no other object takes the
        #: identity a target is found by, and its size (`_sizes`).
        self._alike: dict[_Key, _Built] = {}
        self._exact: dict[_Key, _Built] = {}
        #: What the sets a fixpoint being built leaves open read (`_held_open`): most compiles
        #: build none of them, and make none of it.
        self._opened: _Opened | None = None

    @property
    def _held_open(self) -> _Opened:
        """Return what the sets a fixpoint being built leaves open read, made at the first."""
        if self._opened is None:
            self._opened = _Opened()
        return self._opened

    @property
    def base(self) -> str:
        """The base URI inside the schema object being compiled."""
        return self._bases[-1]

    @property
    def by_clauses(self) -> bool:
        """Read a key narrowed by a pattern as a clause, which a relation can read.

        Off, it is read as a predicate: `compile_schema` turns it off for a schema past
        valgebra's limit. Each read counts in `by_clauses_read`.
        """
        self.by_clauses_read += 1
        return self._by_clauses

    @property
    def by_predicate(self) -> bool:
        """Read a ``oneOf`` and a reference as predicates over the sets they name.

        A ``oneOf`` is its union met with a predicate counting the branches that hold, and a
        reference to a definition that does not reach itself a predicate over the definition's own
        set: each is one node where its exact spelling writes a branch once per branch and a
        definition once per use. `compile_schema` turns it on for a schema past valgebra's limit
        with keys read by predicate too. Each read counts in `by_predicate_read`.
        """
        self.by_predicate_read += 1
        return self._by_predicate

    def outline(self, schema: object, base: str, hops: int = _HOPS) -> _Outline:
        """Return what the text of ``schema``, with ``base`` around it, says of its values.

        Each keyword narrows a schema object, so what one says holds whatever the others say,
        and what a ``$ref`` or an ``allOf`` beside them names says holds too. ``hops`` bounds the
        references followed, as one may name itself, and an outline is kept once read.
        """
        if not isinstance(schema, dict):
            return _HOLDS_ALL if schema is True else _HOLDS_NONE
        if (kept := self._outlines.get((id(schema), base))) is not None:
            return kept
        if schema.keys() <= self._beside_a_kind and isinstance(named := schema.get("type"), str):
            return _OF_KIND.get(named, _UNREAD)
        if len(schema) == 1 and hops and isinstance(named := schema.get("$ref"), str):
            return self.outline(*self._locate(named, base), hops - 1)
        if id(schema) not in self._shaped:
            # A reference still being compiled names keywords `compile` has yet to reach.
            _checked(schema)
        inside = _within(base, schema) if "$id" in schema else base
        if (listed := _spelled_out(schema)) is not None:
            # The values are few, and what stands beside them only leaves some out.
            return _Outline(_kinds_of(listed), 0, frozenset(map(json_key, listed)))
        kinds = _kinds_named(schema)
        told = _Outline(kinds, self._samples(schema, kinds, inside, hops), None, [(schema, inside)])
        for sub in schema.get("allOf", ()):
            told = told.beside(self.outline(sub, inside, hops - 1) if hops else _UNREAD)
        if "$ref" in schema:
            target, around = self._locate(schema["$ref"], inside)
            told = told.beside(self.outline(target, around, hops - 1) if hops else _UNREAD)
        for keyword in ("anyOf", "oneOf"):
            if keyword in schema:
                branches = [
                    self.outline(sub, inside, hops - 1) if hops else _UNREAD
                    for sub in schema[keyword]
                ]
                told.kinds &= frozenset().union(*(branch.kinds for branch in branches))
                told.samples &= _held(branches, once=keyword == "oneOf")
                told.either = [*told.either, branches]
                if all(branch.listed is not None for branch in branches):
                    listed = frozenset().union(*(branch.listed or () for branch in branches))
                    told.listed = listed if told.listed is None else told.listed & listed
        self._outlines[id(schema), base] = told
        return told

    def _samples(
        self, schema: dict[str, Any], kinds: AbstractSet[str], inside: str, hops: int
    ) -> int:
        """Return which samples of ``kinds`` the keywords of ``schema`` but a reference admit.

        They are the bits `_NO_KEY` and the ones after it. A registered keyword's test is the
        caller's, and may refuse any.
        """
        keys = schema.keys()
        if not (keys.isdisjoint(_DECIDING) and keys.isdisjoint(self.keywords)):
            return 0
        held = (_NULL if "null" in kinds else 0) | (_TRUE if "boolean" in kinds else 0)
        if "string" in kinds and keys.isdisjoint(_OF_TEXT):
            held |= _NO_TEXT
        if "number" in kinds and keys.isdisjoint(_OF_SIZE):
            held |= _ZERO
        if "object" in kinds and not (schema.get("required") or schema.get("minProperties")):
            held |= _NO_KEY
        if "array" not in kinds:
            return held
        fewest = schema.get("minItems", 0)
        if not fewest and "contains" not in keys:
            held |= _NO_ITEM
        if fewest > 1 or schema.get("maxItems", 1) < 1 or not keys.isdisjoint(_PLACED):
            return held
        told = self.outline(schema.get("items", True), inside, hops - 1) if hops else _UNREAD
        return held | _ONE_ITEM if told.samples & _NO_KEY else held

    def holds_none(self, schemas: Sequence[object]) -> bool:
        """Return whether the text of ``schemas`` proves that no value satisfies all of them.

        A clause of a record whose values are none of these is left out, and a key it governs is
        then reported as one the record does not expect. valgebra is not asked where the text
        proves nothing: the question reads the whole set, and the record is the same set with
        the clause or without it.
        """
        return self.hold([self.outline(schema, self.base) for schema in schemas]) is False

    def apart(self, told: Sequence[_Outline]) -> bool:
        """Return whether no two schemas share a value, as one count over their texts tells.

        Sets no two of which meet hold as many members together as their union does: the kinds
        of the schemas, the values each lists, or the ones each lists for a key all require.
        `meeting` asks it of a pair, and ``n`` schemas are ``n * (n - 1) / 2`` pairs.
        """
        if _disjoint([one.kinds for one in told]):
            return True
        listed = [one.listed for one in told if one.listed is not None]
        if len(listed) == len(told):
            return _disjoint(listed)
        if any(one.kinds != _OBJECT_ALONE for one in told):
            return False
        keys = [
            {key for schema, _ in one.met for key in schema.get("required", ())} for one in told
        ]
        for key in keys[0].intersection(*keys[1:]):
            tags = [tag for one in told if (tag := self.tag(one, key)[1]) is not None]
            if len(tags) == len(told) and _disjoint(tags):
                return True
        return False

    def share_no_key(self, told: Sequence[_Outline]) -> bool:
        """Return whether two schemas or more hold ``{}`` and no two share any other value.

        Closed objects, each of keys of its own, share the object of no key alone, whatever their
        values are. The openings of a schema's keys (`_opening`) are read off the first of its
        objects that is closed, since a value satisfies each, and no schema of another kind may
        share its kind.
        """
        objects, openings = 0, []
        for one in told:
            if "object" in one.kinds:
                if not one.samples & _NO_KEY:
                    return False
                keys = next(filter(None, map(_closed_keys, one.met)), None)
                if keys is None:
                    return False
                objects += 1
                openings += keys
        others = [one.kinds - _OBJECT_ALONE for one in told]
        return objects > 1 and _none_opens_another(openings) and _disjoint(others)

    def meeting(self, a: _Outline, b: _Outline) -> bool | None:
        """Return whether two schemas share a value, as their text tells, or None where it does not.

        ``False`` is proved, and ``True`` may be a guess (`hold`). The keys `apart` read for
        every schema tell two of them apart before any other is read.
        """
        for key, (kinds, listed) in a.tags.items():
            if key in b.tags:
                others, also = b.tags[key]
                if kinds.isdisjoint(others):
                    return False
                if listed is not None and also is not None and listed.isdisjoint(also):
                    return False
        return self.hold((a, b))

    def hold(self, told: Sequence[_Outline], hops: int = _HOPS) -> bool | None:
        """Return whether one value satisfies every schema of ``told``, or None where unread.

        They hold one where each holds one sample, and none where no kind is in all, or where the
        values two of them list have none in common. Past that the smallest object they may hold
        is read: the one of the keys they require and no more (`_required_hold`).

        ``False`` is proved by the text. ``True`` may be a guess, as a key one schema alone
        constrains is taken to have a value: a caller keeps what is guessed to hold a value as
        it would keep what valgebra does not prove empty, and the set it builds is the same.
        """
        samples, kinds = told[0].samples, told[0].kinds
        for one in told[1:]:
            samples &= one.samples
            kinds &= one.kinds
        if samples:
            return True
        if not kinds:
            return False
        listed = [one.listed for one in told if one.listed is not None]
        if listed:
            return None if frozenset.intersection(*listed) else False
        if "object" not in kinds:
            return None
        met = [part for one in told for part in one.met]
        either = [branches for one in told for branches in one.either]
        held = self._required_hold(met, either, hops)
        # No object at all leaves the other kinds, and the text has no sample of them.
        return None if held is False and kinds != _OBJECT_ALONE else held

    def _required_hold(
        self,
        met: Sequence[tuple[dict[str, Any], str]],
        either: Sequence[Sequence[_Outline]],
        hops: int,
    ) -> bool | None:
        """Return whether an object of the keys ``met`` requires satisfies each of its schemas.

        An object of a schema with branches satisfies one of them too (``either``), so each is
        read beside the rest: one that holds an object is enough, and none is left where no
        branch holds one.
        """
        held = self._keys_hold(met, hops)
        if held is False or not either:
            return held
        branches, *others = either
        if not hops:
            return None
        held = False
        for branch in branches:
            if "object" not in branch.kinds:
                continue
            if branch.listed is None:
                one = self._required_hold([*met, *branch.met], [*others, *branch.either], hops - 1)
                if one:
                    return True
                if one is False:
                    continue
            held = None
        return held

    def _keys_hold(self, met: Sequence[tuple[dict[str, Any], str]], hops: int) -> bool | None:
        """Return whether an object of the keys ``met`` requires satisfies each but its branches."""
        keys = {key for schema, _ in met if "required" in schema for key in schema["required"]}
        held: bool | None = True
        for key in keys:
            values: list[tuple[object, str]] = []
            for schema, inside in met:
                if "patternProperties" in schema:
                    given = self._matched_at(schema, key)
                    if any(value is False for value in given):
                        return False
                    values += [(value, inside) for value in given if value is not True]
                    continue
                if "properties" in schema and key in (props := schema["properties"]):
                    value = props[key]
                elif (value := schema.get("additionalProperties", True)) is True:
                    continue
                if value is False:
                    return False
                if value is not True and not (values and (value, inside) in values):
                    values.append((value, inside))
            if len(values) > 1:
                # A comprehension: `itertools.starmap` costs more on the few pairs a key holds.
                read = [self.outline(value, inside) for value, inside in values]
                one = self.hold(read, hops - 1) if hops else None
                if one is False:
                    return False
                held = held and one
        return held if all(self._admits_keys(schema, keys) for schema, _ in met) else None

    @staticmethod
    def _matched_at(schema: dict[str, Any], key: str) -> Sequence[object]:
        """Return the schemas an object schema with ``patternProperties`` gives the value at a key.

        They are the one ``properties`` names and the one of each pattern the key matches, and
        ``additionalProperties`` where there is neither.
        """
        given = [value for name, value in schema.get("properties", {}).items() if name == key]
        for pattern, value in schema["patternProperties"].items():
            if _search(pattern).is_valid(key):
                given.append(value)
        return given or [schema.get("additionalProperties", True)]

    def _admits_keys(self, schema: dict[str, Any], keys: AbstractSet[str]) -> bool:
        """Return whether the keywords that read no one key's value admit an object of ``keys``."""
        if not (schema.keys().isdisjoint(_OF_KEYS) and schema.keys().isdisjoint(self.keywords)):
            return False
        if (
            not schema.get("minProperties", 0)
            <= len(keys)
            <= schema.get("maxProperties", len(keys))
        ):
            return False
        if "not" not in schema:
            return True
        refused = schema["not"]
        # An object without a key `refused` requires is no value of it.
        return isinstance(refused, dict) and not keys >= set(refused.get("required", ()))

    def tag(self, told: _Outline, key: str) -> tuple[frozenset[str], frozenset[object] | None]:
        """Return the kinds of the value an outline's schemas give a key, and the values they list.

        They are None where no schema lists any. A schema of several shapes tells one from another
        by such a key.
        """
        if key not in told.tags:
            kinds, listed = _EVERY_KIND, None
            for schema, inside in told.met:
                if key in (props := schema.get("properties", {})):
                    read = self.outline(props[key], inside)
                    kinds &= read.kinds
                    if read.listed is not None:
                        listed = read.listed if listed is None else listed & read.listed
            told.tags[key] = kinds, listed
        return told.tags[key]

    def guard(
        self, family: str, refined: object, guarded: Validator[Any] | None = None
    ) -> Validator[Any]:
        """Return the values outside the family's kind, or ``refined`` ones.

        ``guarded`` is that set where it was built before.

        Where the schema's own ``type`` already confines the instance to the family, the
        guard's other half is empty after the meet with ``type``, so it is left out: the
        set is the same and every decision over it is cheaper.
        """
        kind, complemented, names = FAMILIES[family]
        typed = self._typed[-1] if self._typed else None
        if typed is not None and typed <= names:
            return refined if isinstance(refined, Validator) else Validator(refined)
        if self._escaped:
            self._escaped[-1] = True
        if guarded is not None:
            return guarded
        # A refinement that is the whole kind leaves every value, which the union with the
        # kind's complement folds to and the one with the bare kind's does not.
        return guard(kind if refined == kind else complemented, refined)

    def reworded(self, failure: Mapping[str, object]) -> dict[str, object]:
        r"""Return a failure valgebra reports, each pattern it names in the schema's text.

        valgebra matches a ``pattern`` in its own dialect, unanchored and its classes written
        out, and names the text it was given: ``a string matching
        '(?s:.*)(?:^[\x{61}-\x{66}]{2}$)(?s:.*)'``. Where this compiler wrote that text for
        one schema text alone (`patterns`), the failure's ``expected`` names the schema's,
        ``a string matching '^[a-f]{2}$'``, and so does its ``message``, where the expected
        set's span occurs once. A text two patterns translate to, as ``\d`` and ``[0-9]``
        do, and a part a lookaround is read as are named as valgebra gave them, and so is
        every other key. A literal of the schema spelling such a label is renamed with it.
        """
        out = dict(failure)
        expected = out.get("expected")
        if not isinstance(expected, str):
            return out
        named = expected
        for body, texts in self.patterns.items():
            if len(texts) == 1:
                (text,) = texts
                named = named.replace(f"a string matching {body!r}", f"a string matching {text!r}")
        out["expected"] = named
        message = out.get("message")
        span = f"expected {expected}, got "
        if isinstance(message, str) and message.count(span) == 1:
            out["message"] = message.replace(span, f"expected {named}, got ")
        return out

    def compile(self, schema: object) -> Validator[Any]:
        """Return the set of JSON values ``schema`` admits.

        A schema object of the document reads its references against the base URI it sits
        under, the nearest ``$id`` around it resolved as `resolve` resolves one (draft 2020-12,
        sections 8.2.1 and 9.1.1), wherever it is asked: `compile` of a property inside an
        embedded resource reads that resource's ``$defs``, not the root's. Any other object
        reads from the root's base.
        """
        # Most schemas are plain objects, and the one test of their type passes them.
        if type(schema) is dict:
            if (built := self._at_once(schema)) is not None:
                return built
        elif schema is True:
            return JSON
        elif isinstance(schema, dict):
            # `upgrade` writes a subclass that names the keywords its draft ignores, and a
            # caller may pass a subclass of its own.
            if type(schema) is _Dropped:
                self.ignored |= schema.dropped
            if (built := self._at_once(schema)) is not None:
                return built
        # A compile under way reads its subschemas under its own bases, and this frame is one
        # of each level a deep schema nests: only a call starting one asks where it sits, and a
        # schema object inside one asks nothing `_parts` answers.
        if len(self._bases) == 1:
            parts, met = self._placed_parts(schema)
        elif isinstance(schema, dict) and schema is not self.root:
            parts, met = self._compile_object(schema)
        else:
            parts, met = self._parts(schema)
        try:
            return _whole(parts, met=met)
        except ValueError as exc:
            raise _past_valgebras_limit(exc) from exc

    def compile_body(self, schema: object) -> Validator[Any]:
        """Return a set that agrees with ``schema``'s on every JSON value, to complement.

        It is the meet of the schema's keywords without the universe `compile` meets it with.
        Every complement the compiler writes is met with a set inside the universe, where
        ``~(P & JSON)`` and ``~P`` agree, and valgebra's set reading declines the complement
        of a meet holding the recursive universe where it decides the bare one. A schema
        object of the document is read under its base URI, as `compile` reads one.
        """
        parts, _ = self._parts(schema) if len(self._bases) > 1 else self._placed_parts(schema)
        try:
            return _body(parts)
        except ValueError as exc:
            raise _past_valgebras_limit(exc) from exc

    def compile_with_body(self, schema: object) -> tuple[Validator[Any], Validator[Any]]:
        """Return ``schema``'s set and its body (`compile_body`), read in one pass.

        A branch of a ``oneOf`` and the condition of an ``if`` are used whole and
        complemented both; a pass for each would compile a ``oneOf`` nested ``d`` levels
        down ``2**d`` times. A schema object of the document is read under its base URI, as
        `compile` reads one.
        """
        if isinstance(schema, dict) and (built := self._at_once(schema)) is not None:
            return built, built
        parts, met = self._parts(schema) if len(self._bases) > 1 else self._placed_parts(schema)
        try:
            whole = _whole(parts, met=met)
            # With no universe to meet, the two are one meet, built once.
            return whole, _body(parts) if met or not parts else whole
        except ValueError as exc:
            raise _past_valgebras_limit(exc) from exc

    def _at_once(self, schema: dict[Any, Any]) -> Validator[Any] | None:
        """Return the set of a schema object of one ``type`` or one ``$ref``, or None for another.

        Most schema objects of a document are one of the two beside annotations. The set of a
        ``type`` is one `KINDS` holds or a union kept of them, and the set of a ``$ref`` the one
        it names: nothing else in the object is read, so the checks, the base and the readings
        `_compile_object` keeps for a keyword's handler are left out. None is returned too for
        what `_compile_object` alone reads: the root, whose nesting is checked with it, a value no
        schema may hold, which is refused there, the level past valgebra's depth, and a ``$ref``
        that starts a compile or stands in a dynamic scope.
        """
        if schema is self.root or len(self._typed) >= MAX_SCHEMA_DEPTH:
            return None
        if schema.keys() <= self._beside_a_kind:
            if "type" not in schema:
                built = JSON
            elif type(named := schema["type"]) is str:
                built = KINDS.get(named)
            else:
                built = _any_of_kinds(tuple(named)) if _is_type(named) else None
            self.compiled += built is not None
            return built
        if (
            "$ref" not in schema
            or not schema.keys() <= _REFERENCE_ALONE
            or len(self._bases) == 1
            or self._dynamic_scope
            or not isinstance(schema["$ref"], str)
        ):
            return None
        self.compiled += 1
        # A level of its own: a chain of references nests as deep as any other keyword.
        self._typed.append(None)
        try:
            return self.ref(schema["$ref"])
        finally:
            self._typed.pop()

    def _parts(self, schema: object) -> tuple[list[object], bool]:
        """Return the sets of ``schema``'s keywords, and whether a guard reaches past JSON."""
        if schema is True:
            return [], False
        if schema is False:
            return [nothing], False
        if not isinstance(schema, dict):
            msg = f"a schema is an object or a boolean, got {type(schema).__name__}"
            raise Unsupported(msg)
        if schema is self.root and not self._root_read:
            self._read_root(schema)
        try:
            return self._compile_object(schema)
        except _DynamicScope:
            # `below` walks again itself, its readings carrying the scope each path entered.
            if self._typed or self._walking:
                raise
            self._keep_the_dynamic_scope()
            return self._parts(schema)
        except Unsupported:
            raise
        except ValueError as exc:
            # An `$id` that is no URI, read before any keyword is.
            raise _past_valgebras_limit(exc) from exc

    def _read_root(self, root: dict[str, Any]) -> None:
        """Refuse a root this compiler does not read, and record one it does.

        A root a reference names, as ``{"$ref": "#"}`` does, compiles again as a target, and
        the document is fixed for the compiler's life: what passed once passes again.
        """
        if (draft := older(root)) is not None:
            # Read as 2020-12, an older document asserts what its draft ignores: the
            # siblings of a `$ref`, the keywords later drafts added.
            name = "2019-09" if draft == DRAFT2019 else f"0{draft}"
            msg = f"a draft-{name} document compiles through `upgrade` (`compile_schema` does it)"
            raise Unsupported(msg)
        if not self.nesting_read:
            _check_nesting(root)
        if root.get("$schema", DRAFT) != DRAFT:
            msg = (
                f"$schema {root['$schema']!r}: this dialect is not supported; "
                "drafts 2020-12, 2019-09, 07, 06 and 04 are"
            )
            raise UnsupportedDialect(msg)
        self._root_read = True

    def _placed_parts(self, schema: object) -> tuple[list[object], bool]:
        """Return `_parts` of ``schema``, read under the base URI around it in the document.

        Asked where no compile is under way, whose own bases already hold the walk's. The root
        reads as its own ``$id`` places it; an object the document does not hold, or holds under
        two bases, reads under the root's base.
        """
        if not isinstance(schema, dict) or schema is self.root:
            return self._parts(schema)
        around = self._arounds().get(id(schema))
        self._bases.append(self._root_base if around is None else around)
        try:
            return self._parts(schema)
        finally:
            self._bases.pop()

    def _keep_the_dynamic_scope(self) -> None:
        """Forget every set compiled, for each to be compiled again under the dynamic scope."""
        self._dynamic_scope = True
        self._done, self._open, self._used, self._scoped = {}, {}, [], {}
        self._alike, self._exact = {}, {}
        if not self._indexed:
            self._index(self.root)

    def _compile_object(self, schema: dict[Any, Any]) -> tuple[list[object], bool]:
        self.compiled += 1
        read = _checked(schema)
        self._shaped[id(schema)] = schema
        if len(self._typed) >= MAX_SCHEMA_DEPTH:
            # Python's recursion stops a few hundred levels down with no keyword to name.
            # valgebra's own limit bounds the sets it builds; the same bound on the
            # schema's nesting keeps this walk inside Python's.
            msg = f"the schema nests past {MAX_SCHEMA_DEPTH} levels, valgebra's depth limit"
            raise Unsupported(msg)
        named = schema.get("type")
        typed = _NAMED_ALONE[named] if isinstance(named, str) else frozenset(named or ()) or None
        parts: list[object] = []
        self._typed.append(typed)
        self._escaped.append(False)
        base = _within(self._bases[-1], schema) if "$id" in schema else self._bases[-1]
        self._bases.append(base)
        # A resource setting a dynamic anchor enters the dynamic scope, where one is kept.
        entered = self._dynamic_scope and base in self._dynamic_in
        if entered:
            self._scope.append(self._entering(base))
        try:
            self._keywords(schema, read, parts)
        except Unsupported:
            raise
        except ValueError as exc:
            raise _past_valgebras_limit(exc) from exc
        finally:
            self._typed.pop()
            self._bases.pop()
            if entered:
                self._scope.pop()
            escaped = self._escaped.pop()
        # Every compiled subschema lies inside the universe, and so do the meets, unions and
        # differences of them that `allOf`, `anyOf`, `oneOf`, `not`, `if` and `$ref` build;
        # only a keyword's guard, `~kind | refined`, reaches past it. The universe is met
        # there alone, and only where no `type`, `enum` or `const` pins the kind: anywhere
        # else the meet is the same set, with a recursive term every question about it
        # would carry.
        if typed is not None:
            return _implied(self, parts, schema, typed), False
        return parts, escaped and "enum" not in schema and "const" not in schema

    def _keywords(self, schema: dict[str, Any], read: Iterable[str], parts: list[object]) -> None:
        """Append the set of each keyword group of ``schema`` in ``read``, the largest first.

        valgebra numbers the constants and the definitions of a set's parts in one table, and
        writes again every node of a part that is not the first: a large set after a small one
        costs eight times what it costs before it, and the set is the same either way.
        """
        largest = 0
        if "format" in schema and self.asserts(schema["format"]):
            parts.append(self._format(schema["format"]))
        for keyword in read:
            if (handler := _HANDLERS.get(keyword)) is None:
                # Outside the keywords read here, which a registered one never names.
                if keyword in self.keywords:
                    parts.append(self._registered(keyword, schema.get(keyword)))
                    continue
                if keyword in REFUSED:
                    msg = f"keyword {keyword!r} is not supported"
                    raise Unsupported(msg)
                if keyword == "additionalItems" and "prefixItems" in schema:
                    # Beside an `items` that is one schema, or none, every draft ignores it. The
                    # author of one beside `prefixItems` meant the items past the prefix.
                    msg = (
                        "keyword 'additionalItems' beside 'prefixItems': draft 2020-12 has 'items'"
                    )
                    raise Unsupported(msg)
                self.ignored.add(keyword)
                continue
            if keyword == "$id" and self._inert(schema):
                continue
            before = self.compiled
            part = handler(self, schema)
            if (size := self.compiled - before) > largest:
                largest = size
                parts.insert(0, part)
            else:
                parts.append(part)

    def all_of(self, schemas: Iterable[object]) -> list[Validator[Any]]:
        """Return the set each of ``schemas`` compiles to, the largest first (`_keywords`)."""
        built: list[Validator[Any]] = []
        largest = 0
        for schema in schemas:
            before = self.compiled
            built.append(self.compile(schema))
            if (size := self.compiled - before) > largest:
                largest = size
                built.insert(0, built.pop())
        return built

    def named(
        self, props: Mapping[str, object], required: Collection[str]
    ) -> tuple[dict[object, object], int]:
        """Return the fields of ``properties``, the largest first (`_keywords`), and its size."""
        record: dict[object, object] = {}
        largest, first = 0, ""
        for key, schema in props.items():
            before = self.compiled
            field = _record_key(key, required=key in required)
            record[field] = self.compile(schema)
            if (size := self.compiled - before) > largest:
                largest, first = size, field
        if largest and first != next(iter(record)):
            # A field written again keeps its first place.
            record = {first: record[first], **record}
        return record, largest

    def _registered(self, name: str, value: object) -> Validator[Any]:
        """Return the values a registered keyword admits: every other kind, and those it holds.

        It is a predicate, recorded in `opaque`: membership stays exact, and a relation that
        reads inside it is `undecided`.
        """
        keyword = self.keywords[name]
        self.opaque.add(name)
        # The caller may edit the document once it is compiled.
        held = _copied(value, {})
        holding = opaque(_KINDS[keyword.kind], lambda instance: keyword.holds(instance, held))
        if keyword.kind == "number":
            holding = intersection(holding, NOT_BOOL)
        return self.guard(keyword.kind, holding)

    def asserts(self, name: object) -> bool:
        """Return whether a ``format`` holding ``name`` asserts here, and annotates no more."""
        if isinstance(self.assert_format, bool):
            return self.assert_format
        return isinstance(name, str) and name in self.assert_format

    def _format(self, name: object) -> Validator[Any]:
        """Return the values a ``format`` admits: every other kind, and its own kind's of its form.

        An integer format holds the integers in its range and no other number: a format is of a
        type, which ``number`` is and ``integer`` is not (draft 2020-12, validation, section
        7.1), so a fraction is one of its instances and refused. One of 64 bits may write its
        integer in a string too, and a string is admitted as written.

        A format this does not read is refused, since an assertion left out would admit what
        the schema refuses, and the format-assertion vocabulary has it fail too. Guarded as
        every keyword is (`guard`), so a schema holding it is met with the JSON values: the
        complement of the strings holds `nan`, a tuple, bytes and a set, which no JSON
        instance is.
        """
        if isinstance(name, str) and name in INTEGER_FORMATS:
            return self.guard("number", _integers(name))
        if isinstance(name, str) and name in LANGUAGES:
            return self.guard("string", _language(name))
        if isinstance(name, str) and name in PREDICATES:
            self.opaque.add(f"format {name}")
            return self.guard("string", opaque(str, PREDICATES[name]))
        msg = f"keyword 'format' holds {name!r:.60}, which is not asserted here"
        raise Unsupported(msg)

    def ref(self, reference: str, *, dynamic: bool = False) -> Validator[Any]:
        """Return the set a reference names, resolved against the base URI it sits under.

        A target that reaches itself through references is a `valgebra.recursive` fixpoint;
        any other is compiled in place. Each fixpoint is a definition, and valgebra admits
        128 in one set, so the 200 `$defs` a generated schema may carry are compiled
        inline, not as 200 definitions. A ``dynamic`` reference names what `dynamic_target`
        returns, and a target the dynamic scope chose is a fixpoint whether or not its
        references reach it statically: a ``$dynamicRef`` the scope redirects may reach it
        again.

        A set is kept for reuse only when it holds no placeholder of a fixpoint still being
        built: the placeholder stands for its fixpoint inside that fixpoint's builder alone,
        and a set built around one means something else, or nothing, anywhere else. Under the
        dynamic scope it is kept for the scope it is compiled in, the one entering the
        target's own resource, as `_compile_object` enters it.
        """
        if dynamic:
            (node, around), fixpoint = self.dynamic_target(reference)
        else:
            (node, around), fixpoint = self._locate(reference, self._bases[-1]), False
        scope = self._entering(_within(around, node)) if self._dynamic_scope else ()
        target: _Key = ((id(node), around), scope)
        by_predicate = self.by_predicate
        # A set named again was compiled under what its own compile read.
        if target in self._done:
            self.compiled += self._sizes[target]
            self.by_clauses_read += target not in self._alike
            return self._done[target]
        if target in self._open:
            self._used.append(target)
            return self._open[target]
        if target in self._scoped:
            built, needs = self._scoped[target]
            self.by_clauses_read += 1
            self._used.extend(needs)
            self.compiled += self._sizes[target]
            return built
        mark, before = len(self._used), self.compiled
        reads = self.by_clauses_read, self.by_predicate_read
        if fixpoint or self._reaches_itself(node, around):
            built = self._fixpoint(target, node, around, reference)
            # The fixpoint closes over its own placeholder; what it leaves open is the rest.
            self._used[mark:] = [t for t in self._used[mark:] if t != target]
        elif by_predicate:
            built = self._checked_at(node, around, self._exact.get(target))
        else:
            built = self._compile_at(node, around)
        self._sizes[target] = self.compiled - before
        if needs := frozenset(self._used[mark:]):
            self._scoped[target] = (built, needs)
            return built
        self._done[target] = built
        if self.by_clauses_read == reads[0]:
            self._alike[target] = kept = (node, built, self._sizes[target])
            if self.by_predicate_read == reads[1] and not by_predicate:
                self._exact[target] = kept
        return built

    def _fixpoint(self, target: _Key, node: object, around: str, reference: str) -> Validator[Any]:
        """Return the `valgebra.recursive` fixpoint a target that reaches itself denotes."""

        def body(this: Validator[Any]) -> Validator[Any]:
            self._open[target] = this
            try:
                return self._compile_at(node, around)
            finally:
                del self._open[target]

        try:
            return recursive(body)
        except Unsupported:
            raise
        except ValueError as exc:
            msg = f"{_PAST_VALGEBRAS_LIMIT}: $ref {reference!r}: {exc}"
            raise Unsupported(msg) from exc
        finally:
            # Sets built around this fixpoint's placeholder mean nothing once it closes.
            self._scoped = {
                t: (v, needs) for t, (v, needs) in self._scoped.items() if target not in needs
            }

    def _checked_at(self, schema: object, base: str, kept: _Built | None) -> Validator[Any]:
        """Return the values of ``schema``, under ``base``, as a predicate over its own set.

        ``kept`` is that set where a compile before this one built it (`replace`).
        """
        self.opaque.add("$ref")
        if kept is not None:
            self.compiled += kept[2]
            return intersection(JSON, opaque(object, _shared(_in_it, (kept[1],), ())))
        self._bases.append(base)
        try:
            return intersection(JSON, opaque(object, self.shared(_in_it, [schema])))
        finally:
            self._bases.pop()

    def _entering(self, uri: str) -> _Scope:
        """Return the dynamic scope with the resource at ``uri`` entered.

        A name the scope binds stays bound: the outermost resource that sets a dynamic
        anchor is the one a ``$dynamicRef`` reaches. Each schema object a name is bound to is
        recorded by its target, for `dynamic_target` to return.
        """
        scope = self._scope[-1]
        anchors = self._dynamic_in.get(uri)
        if not anchors:
            return scope
        bound = {name for name, _ in scope}
        added = []
        for name, (node, around) in anchors.items():
            if name not in bound:
                self._bound[id(node), around] = (node, around)
                added.append((name, (id(node), around)))
        return tuple(sorted((*scope, *added)))

    def dynamic_target(
        self, reference: str, base: str | None = None
    ) -> tuple[tuple[object, str], bool]:
        """Return the schema a ``$dynamicRef`` names, and whether the dynamic scope chose it.

        It resolves as ``$ref`` does, and where that target sets a ``$dynamicAnchor`` of the
        fragment's name, the scope's binding of the name replaces it (draft 2020-12, section
        8.2.3.2). A name at most one schema object of every document sets needs no scope.

        The empty name is the one `upgrade` writes for draft 2019-09's ``$recursiveAnchor``,
        and its ``$recursiveRef``, ``"#"``, the one reference that reads it.
        """
        node, around = self._locate(reference, self._bases[-1] if base is None else base)
        name = unquote(reference.partition("#")[2])
        if not (isinstance(node, dict) and node.get("$dynamicAnchor") == name):
            return (node, around), False
        if self.dynamic_anchors(name) <= 1 or not (name or reference == "#"):
            return (node, around), False
        if not self._dynamic_scope:
            raise _DynamicScope
        binding = dict(self._scope[-1]).get(name)
        if binding is None:
            return (node, around), False
        bound, outside = self._bound[binding]
        if (_within(outside, bound), name) in self._claimed_twice:
            msg = (
                f"$dynamicRef {reference!r} reaches an anchor two schema objects of one "
                "resource set"
            )
            raise Unsupported(msg)
        return (bound, outside), True

    def _compile_at(self, schema: object, base: str) -> Validator[Any]:
        """Return the set ``schema`` compiles to where ``base`` is the base URI around it."""
        self._bases.append(base)
        try:
            return self.compile(schema)
        finally:
            self._bases.pop()

    def compile_closed(self, schema: object) -> tuple[Validator[Any], Callable[[], Validator[Any]]]:
        """Return the set ``schema`` compiles to, and a getter of it for a callback.

        An opaque predicate's callback runs at membership time, outside every fixpoint's
        builder, where a set holding the placeholder of a fixpoint then being built means
        nothing. Such a set is compiled again, by a fresh compiler, the first time the
        callback asks for it; any other is the set compiled now. The caller may have edited the
        document by then, so it is compiled from a copy made now.
        """
        mark = len(self._used)
        built = self.compile(schema)
        if len(self._used) == mark:
            return built, lambda: built
        copies, base = self._held_open.copies, self._bases[-1]
        root, part = _copied(self.root, copies), _copied(schema, copies)
        documents = {uri: _copied(read, copies) for uri, read in self.documents.items()}
        keywords, dynamic = dict(self.keywords), self._dynamic_scope
        # A target is found by its node's identity, and its copy has another.
        moved = {
            target: (_copied(node, copies), around)
            for target, (node, around) in self._bound.items()
        }
        bound = {(id(node), around): (node, around) for node, around in moved.values()}
        scope = tuple((name, (id(moved[t][0]), t[1])) for name, t in self._scope[-1])
        cache: list[Validator[Any]] = []

        def get() -> Validator[Any]:
            if not cache:
                again = Compiler(
                    root,
                    assert_format=self.assert_format,
                    by_clauses=self._by_clauses,
                    by_predicate=self._by_predicate,
                    documents=documents,
                    keywords=keywords,
                )
                if dynamic:
                    again._keep_the_dynamic_scope()
                    again._scope, again._bound = [scope], dict(bound)
                cache.append(again._compile_at(part, base))
            return cache[0]

        return built, get

    def shared(
        self, test: _Test, schemas: Sequence[object], *beside: object
    ) -> Callable[[Any], bool]:
        """Return ``test`` of the sets ``schemas`` compile to, one callable for one set of them.

        valgebra relates a predicate to itself and to no other, and tells two apart by the
        object they are. Two schemas asking one test of equal sets hold one callable, so they
        are the one set they denote, where each would be a predicate of its own.
        """
        return self.shared_beside(test, schemas, *beside)[0]

    def shared_beside(
        self, test: _Test, schemas: Sequence[object], *beside: object
    ) -> tuple[Callable[[Any], bool], list[Validator[Any]]]:
        """Return `shared` of ``schemas`` and the sets they compile to.

        A set holding the placeholder of a fixpoint being built is another at each compile
        (`compile_closed`), and the test of one is found by what the set is read from, where
        that is told (`_source`).
        """
        mark = len(self._used)
        read = [self.compile_closed(schema) for schema in schemas]
        sets = [built for built, _ in read]
        if len(self._used) == mark:
            return _shared(test, tuple(sets), beside), sets
        made = test(_built_once(read), *beside)
        if (source := self._source(schemas)) is not None:
            made = _SHARED.setdefault((test, source, beside), made)
        return made, sets

    def _source(self, schemas: Sequence[object]) -> tuple[object, ...] | None:
        """Return all that the sets of ``schemas`` are read from here, or None where it is not told.

        A schema's set is read from its text, the base URI around it, the formats that assert,
        and the schema each reference in it names, read the same way. So two of one source are one
        set, whatever else their documents hold. Each reference stands beside what it names: two
        documents may hold the same schemas and name them the other way round. A ``$dynamicRef``
        under the dynamic scope reads every resource entered, and a registered keyword asks
        the caller's code, so a set read with either has no source told here.
        """
        if self._dynamic_scope or self.keywords:
            return None
        base = self._bases[-1]
        begun = frozenset(edge for schema in schemas for edge in self._edges_under(schema, base))
        reached = self._held_open.reached
        if begun not in reached:
            reached[begun] = self._reached(begun)
        read = (*map(_text, schemas), reached[begun])
        return None if None in read else (self.assert_format, base, *read)

    def _reached(self, begun: Iterable[tuple[str, str]]) -> frozenset[object] | None:
        """Return each reference reached from ``begun``, beside its target's text and base."""
        found: dict[tuple[str, str], object] = {}
        stack, texts = [*begun], self._held_open.texts
        while stack:
            edge = stack.pop()
            if edge not in found:
                node, around = self._locate(*edge)
                if id(node) not in texts:
                    texts[id(node)] = node, _text(node)
                if (text := texts[id(node)][1]) is None:
                    return None
                found[edge] = text, around
                stack += self._edges_under(node, around)
        return frozenset(found.items())

    def _edges_under(self, node: object, base: str) -> tuple[tuple[str, str], ...]:
        """Return each reference in ``node``'s subtree that names a schema, with its base URI.

        A set's source reads them (`_source`), and they are found once a compile, as
        `_named_under` finds what they name.
        """
        key, every = (id(node), base), self._held_open.edges
        if (kept := every.get(key)) is None:
            edges = []
            for reference, around in _references(node, base):
                with contextlib.suppress(Unsupported):
                    self._locate(reference, around)
                    edges.append((reference, around))
            kept = every[key] = (node, tuple(edges))
        return kept[1]

    def past_references(self, schema: object) -> object:
        """Return the schema a chain of ``$ref`` with nothing but annotations beside them names.

        A definition that reaches itself is left as the reference, for `compile` to read.
        """
        base = self._bases[-1]
        while isinstance(schema, dict) and "$ref" in schema and set(schema) <= _REFERENCE:
            node, around = self._locate(schema["$ref"], base)
            if self._reaches_itself(node, around):
                return schema
            schema, base = node, around
        return schema

    def _inert(self, resource: dict[str, Any]) -> bool:
        """Return whether a schema's ``$id`` starts a resource in the document's dialect.

        A root's ``$id`` names the document. An embedded one starts a resource whose base
        URI the references and anchors inside it resolve against (`_within`), and which may
        declare a dialect of its own (draft 2020-12, section 8.1.1); with no other
        ``$schema`` on a schema object inside, the resource means what its keywords mean. Only
        the keywords that hold subschemas are descended into, so a property named
        ``$schema``, as a meta-schema declares one, is a name.
        """
        if resource is self.root:
            return True
        dialect = self.root.get("$schema", DRAFT) if isinstance(self.root, dict) else DRAFT
        stack: list[object] = [resource]
        while stack:
            here = stack.pop()
            if isinstance(here, dict):
                if here.get("$schema", dialect) != dialect:
                    return False
                stack.extend(_subschemas(here))
        return True

    def _index(self, root: object) -> None:
        """Record every resource and anchor of the document by the URI a reference names it.

        A schema object's ``$id`` resolves against the base URI around it and starts a
        resource with the result as its base, and an ``$anchor`` names a schema object
        inside its resource (draft 2020-12, section 8.2). Only the keywords that hold
        subschemas are descended into, so an ``$id`` inside an ``enum`` names nothing. A URI
        two schema objects of one document claim, and an anchor two of one resource set,
        name neither, and a reference to one is refused: section 9.1.2 asks for an error
        where two schemas claim one URI, section 8.2.2 leaves two anchors of one name
        undefined, and the semantics of modern JSON Schema moves every resource into one
        ``$defs`` entry named by its URI, so a URI names one schema (Attouche et al. 2024,
        §3.1). Of two documents claiming one URI, the first read names it.

        A supplied document is a resource at the URI it is supplied by, read in its own
        dialect through `upgrade`; one this compiler does not read is refused only where a
        reference names it. The document compiled names its own URI, as it does before the
        index is built, and a supplied document at that URI is not read: section 9.1.1 makes
        the root's ``$id`` its canonical URI, and `jsonschema` resolves the same way.
        ``docs/conformance.md`` records why no error is raised for a URI two documents
        claim.
        """
        # `_resource` names the root at its own base before reading what is recorded here.
        # The schema object that claimed each URI and anchor first, and its document.
        first: dict[str | tuple[str, str], tuple[object, object]] = {}
        stack: list[tuple[object, str, object]] = [(root, "", root)]
        for uri, document in self.documents.items():
            key = uri.partition("#")[0]
            if key == self._root_base:
                continue
            try:
                read = _in_this_dialect(document)
            except Unsupported as exc:
                self._refused.setdefault(key, str(exc))
                continue
            self._claim(key, read, read, first)
            self._resources.setdefault(key, (read, key))
            stack.append((read, key, read))
        self._indexed = True
        while stack:
            node, around, document = stack.pop()
            if not isinstance(node, dict):
                continue
            base = _within(around, node)
            if node is root or isinstance(node.get("$id"), str):
                self._claim(base, node, document, first)
                self._resources.setdefault(base, (node, around))
            if isinstance(dynamic := node.get("$dynamicAnchor"), str):
                # A dynamic anchor names its schema object as a plain one does too.
                self._dynamic[dynamic] = self._dynamic.get(dynamic, 0) + 1
                self._claim((base, dynamic), node, document, first)
                self._anchors.setdefault((base, dynamic), (node, around))
                self._dynamic_in.setdefault(base, {}).setdefault(dynamic, (node, around))
            if isinstance(anchor := node.get("$anchor"), str):
                self._claim((base, anchor), node, document, first)
                self._anchors.setdefault((base, anchor), (node, around))
            stack.extend((sub, base, document) for sub in _subschemas(node))

    def _claim(
        self,
        key: str | tuple[str, str],
        node: object,
        document: object,
        first: dict[str | tuple[str, str], tuple[object, object]],
    ) -> None:
        """Record that ``node``, of ``document``, claims a URI or an anchor."""
        if key == self._root_base:
            return
        claimant, claimed_in = first.setdefault(key, (node, document))
        if claimed_in is document and claimant is not node:
            self._claimed_twice.add(key)

    def dynamic_anchors(self, name: str) -> int:
        """Return how many schema objects of every document set ``$dynamicAnchor`` ``name``."""
        if not self._indexed:
            self._index(self.root)
        return self._dynamic.get(name, 0)

    def evaluations(self, schema: dict[str, Any]) -> list[Case]:
        """Return the cases a schema object being compiled evaluates on.

        What ``unevaluated*`` reads is what the keywords beside it and the in-place
        subschemas that succeed evaluate at the instance (draft 2020-12, section 11), and
        which of those succeed depends on the instance. Each case is the sets an instance of
        it is in, and what is evaluated there. ``allOf`` multiplies its subschemas' cases,
        ``anyOf`` takes every nonempty set of branches, each holding, ``oneOf`` each branch
        holding, ``if`` holding with ``then`` or failing with ``else``, a
        ``dependentSchemas`` entry its key present, a ``$ref`` its target's cases; ``not``
        evaluates nothing. An instance may be in several cases, but each holds of branches
        that hold on it, so the case of every branch that holds covers any two it is in: it
        holds there and evaluates what either does (Attouche et al. 2026, Def. 10). Through
        cases so covered, each evaluating what it states, ``unevaluated*`` is pushed exactly
        (Attouche et al. 2026, Def. 11, §6.6): one holding on any case holds on the covering
        one, so the union is exact. ``if`` is the exception, its two outcomes evaluating
        apart, so each states its own. A ``$ref`` that reaches itself at one instance, an
        ``anyOf`` of more than `_BRANCHES` branches and more than `_EVALUATION_CASES` cases
        are refused, since eliminating ``unevaluated*`` can need an exponentially larger
        schema (Attouche et al. 2026, Thm. 1).
        """
        return self._evaluations(schema, self._bases[-1], frozenset(), own=False)

    def _evaluations(
        self, schema: object, here: str, seen: frozenset[_Target], *, own: bool = True
    ) -> list[Case]:
        if not isinstance(schema, dict):
            return [_NOTHING]
        # A resource entered on the way to a `$dynamicRef` is in its scope here too.
        entered = self._dynamic_scope and here in self._dynamic_in
        if entered:
            self._scope.append(self._entering(here))
        try:
            return self._cases(schema, here, seen, own=own)
        finally:
            if entered:
                self._scope.pop()

    def _cases(
        self, schema: dict[str, Any], here: str, seen: frozenset[_Target], *, own: bool
    ) -> list[Case]:
        cases: list[Case] = [([], self._evaluated_beside(schema, here, own=own))]
        for node in schema.get("allOf", []):
            cases = _product(cases, self._inside(node, here, seen))
        for options in (
            self._any_of_cases(schema.get("anyOf"), here, seen),
            self._one_of_cases(schema.get("oneOf"), here, seen),
            self._if_cases(schema, here, seen),
            self._dependent_cases(schema, here, seen),
            self._ref_cases(schema.get("$ref"), here, seen),
            self._ref_cases(schema.get("$dynamicRef"), here, seen, dynamic=True),
        ):
            cases = _product(cases, options)
        if len(cases) > _EVALUATION_CASES:
            msg = f"unevaluated* reads {len(cases)} cases, past {_EVALUATION_CASES}"
            raise Unsupported(msg)
        return cases

    def _inside(self, node: object, here: str, seen: frozenset[_Target]) -> list[Case]:
        return self._evaluations(node, _within(here, node), seen)

    def _holding(self, node: object, here: str, seen: frozenset[_Target]) -> list[Case]:
        held = self._compile_at(node, here)
        return [([held, *conds], done) for conds, done in self._inside(node, here, seen)]

    def _failing(self, node: object, here: str) -> list[Case]:
        return [([complement(self._compile_at(node, here))], Evaluated())]

    def _any_of_cases(self, branches: object, here: str, seen: frozenset[_Target]) -> list[Case]:
        if not isinstance(branches, list):
            return [_NOTHING]
        if len(branches) > _BRANCHES:
            msg = f"keyword 'anyOf' holds {len(branches)} branches beside unevaluated*"
            raise Unsupported(msg)
        options: list[Case] = []
        for chosen in itertools.product((True, False), repeat=len(branches)):
            if any(chosen):
                combo = [_NOTHING]
                for node in itertools.compress(branches, chosen):
                    combo = _product(combo, self._holding(node, here, seen))
                options += combo
        return options

    def _one_of_cases(self, branches: object, here: str, seen: frozenset[_Target]) -> list[Case]:
        if not isinstance(branches, list):
            return [_NOTHING]
        return [case for node in branches for case in self._holding(node, here, seen)]

    def _if_cases(self, schema: dict[str, Any], here: str, seen: frozenset[_Target]) -> list[Case]:
        if "if" not in schema:
            return [_NOTHING]
        # An absent branch evaluates nothing, as every schema that is no object does.
        then = self._inside(schema.get("then"), here, seen)
        otherwise = self._inside(schema.get("else"), here, seen)
        return [
            *_product(self._holding(schema["if"], here, seen), then),
            *_product(self._failing(schema["if"], here), otherwise),
        ]

    def _dependent_cases(
        self, schema: dict[str, Any], here: str, seen: frozenset[_Target]
    ) -> list[Case]:
        cases = [_NOTHING]
        for _, key, node in _dependent_schemas_of(schema):
            held = has(_field(key))
            present = [([held, *conds], done) for conds, done in self._inside(node, here, seen)]
            cases = _product(cases, [*present, _NOTHING])
        return cases

    def _ref_cases(
        self, reference: object, here: str, seen: frozenset[_Target], *, dynamic: bool = False
    ) -> list[Case]:
        if not isinstance(reference, str):
            return [_NOTHING]
        if dynamic:
            (node, around), _ = self.dynamic_target(reference, here)
        else:
            node, around = self._locate(reference, here)
        target = (id(node), around)
        if target in seen:
            msg = f"$ref {reference!r} reaches itself at one instance beside unevaluated*"
            raise Unsupported(msg)
        return self._evaluations(node, _within(around, node), seen | {target})

    def _evaluated_beside(self, schema: dict[str, Any], here: str, *, own: bool) -> Evaluated:
        """Return what a schema object's own keywords evaluate, beside its subschemas.

        An ``unevaluated*`` evaluates what it reads only for a schema around this one, and
        ``own`` says whether it counts: not for the schema being compiled.
        """
        contains = schema.get("contains")
        return Evaluated(
            names=frozenset(schema.get("properties", {})),
            patterns=frozenset(schema.get("patternProperties", {})),
            every_key="additionalProperties" in schema
            or (own and "unevaluatedProperties" in schema),
            prefix=len(schema.get("prefixItems", [])),
            every_item="items" in schema or (own and "unevaluatedItems" in schema),
            contained=() if contains is None else (self._compile_at(contains, here),),
        )

    def _reaches_itself(self, node: object, around: str) -> bool:
        """Return whether a reference inside ``node`` leads back to it, through any others.

        Every ``$ref`` string in a subtree counts, at any depth, so a target inside a
        subtree a reference names is reached too. A string that only looks like a
        reference, inside an `enum`, makes a target recursive that is not: the fixpoint
        it then gets denotes the same set.
        """
        key = (id(node), around)
        if key not in self._recursive:
            self._recursive[key] = self._walks_back(node, around)
        return self._recursive[key]

    def _walks_back(self, target: object, around: str) -> bool:
        seen: set[int] = set()
        stack = [*self._named_under(target, around)]
        while stack:
            node, base = stack.pop()
            if node is target:
                return True
            if id(node) not in seen:
                seen.add(id(node))
                stack += self._named_under(node, base)
        return False

    def replace(self, *, by_clauses: bool, by_predicate: bool) -> Compiler:
        """Return a compiler of this root, reading keys and definitions as the two flags say.

        It reads the documents, the registered keywords and ``format`` as this one does, and
        keeps what this one read of the document: whether the root's draft and nesting passed,
        whether each target reaches itself, and the references under each node. Each is read
        from the root and the documents alone, and ``by_clauses`` and ``by_predicate`` change
        how keys and definitions compile, none of them. A node is held beside its references,
        so no other object takes the identity a kept answer is found by.

        A reading with no more sets than this one's takes over each set the two build alike, and
        what compiling it recorded: every one whose compile read neither flag that changes.
        `compile_with_fallbacks` reads a schema past valgebra's limit through it.
        """
        again = Compiler(
            self.root,
            assert_format=self.assert_format,
            by_clauses=by_clauses,
            by_predicate=by_predicate,
            documents=self.documents,
            keywords=self.keywords,
        )
        # What `_read_root`, `_reaches_itself` and `_named_under` read.
        again._recursive, again._subtree_references = self._recursive, self._subtree_references
        again._root_read, again._opened = self._root_read, self._held_open
        # What valgebra answered of two sets is true of them whoever compiled them.
        again.asked = self.asked
        # Compiled in a dynamic scope, a set is one the compile that starts without it, and
        # meets the reference that needs it, has not reached.
        if (
            self._dynamic_scope
            or by_clauses > self._by_clauses
            or by_predicate < self._by_predicate
        ):
            return again
        if by_predicate == self._by_predicate:
            again._alike = self._alike
            for target, (_, built, size) in self._alike.items():
                again._done[target], again._sizes[target] = built, size
        again._exact = self._exact
        again.opaque, again.ignored = set(self.opaque), set(self.ignored)
        again.patterns = {text: set(named) for text, named in self.patterns.items()}
        return again

    def _named_under(self, node: object, base: str) -> _Named:
        """Return each schema a reference in ``node``'s subtree names, with the base around it.

        Each is listed once and found once a compile: every target's walk reads the subtrees the
        others read. A reference that names nothing is left to be refused where it is compiled.
        """
        key = (id(node), base)
        if (kept := self._subtree_references.get(key)) is None:
            named: _Named = []
            for reference, around in _references(node, base):
                with contextlib.suppress(Unsupported):
                    named.append(self._locate(reference, around))
            kept = self._subtree_references[key] = (node, named)
        return kept[1]

    def resolve(self, reference: str, *, within: object = None) -> object:
        """Return the schema a reference names, or raise `Unsupported`.

        The reference resolves against the base URI of ``within``, the schema object of the
        document holding it, as a ``$ref`` resolves against its own schema object's (draft
        2020-12, section 8.2.3.1): under an embedded resource, ``#/$defs/x`` names that
        resource's. With no ``within``, or one the document does not hold or holds under two
        bases, it resolves against the root's, as a pointer from the root, an anchor and an
        absolute URI read.
        """
        if within is None or within is self.root or not isinstance(within, dict):
            return self._locate(reference, self._root_base)[0]
        # An object held under two bases has no one base of its own, and reads the root's.
        around = self._arounds().get(id(within))
        return self._locate(
            reference, self._root_base if around is None else _within(around, within)
        )[0]

    def below(self, path: Sequence[str | _Item]) -> Validator[Any]:
        """Return the values a member of the root holds at ``path``, wherever it holds one.

        Each step is a key of an object, or `ITEM`, any element of an array. A schema object
        holds where each of its keywords does (Attouche et al. 2024, §4.5), so the values at a
        step are the meet of what each keyword says of them: an object's field matched by
        ``properties`` or a pattern satisfies that subschema (Attouche et al. 2024, §4.4), and
        one neither matches satisfies ``additionalProperties``; an array's element satisfies
        ``items`` or the ``prefixItems`` entry at its place. ``allOf`` meets its members'
        readings and ``anyOf`` and ``oneOf`` unite their branches' (Attouche et al. 2024,
        §4.3); a ``$ref`` reads its target, resolved against the base URI it sits under
        (Attouche et al. 2024, §4.6). ``if`` with ``else`` unites the two branches; a ``type``
        naming no object, or array, and a ``propertyNames`` refusing the key, leave no value;
        ``enum`` and ``const`` read their listed values' own.

        The set is an upper bound: a keyword it does not read at a step, as ``not``, a lone
        ``if``, ``$dynamicRef`` or ``unevaluatedProperties``, narrows nothing there, and the set
        holds every value a member holds at ``path``. A schema the walk ends on, and a
        ``propertyNames`` it reads on the way, compiles under the dynamic scope its own reading
        entered, each resource the reading passed through entered in order (draft 2020-12,
        sections 7.1 and 8.2.3.2): the ordered resources of that branch of the evaluation
        (Attouche et al. 2024, §4.6), under which a schema holding a ``$dynamicRef`` directly or
        through a ``$ref`` reads as its context-injected version (Attouche et al. 2024, §8).
        Each reading has its scope, and the set is the union and the meet of theirs. Raises
        `Unsupported` where a subschema it reads is refused, as `compile` does.
        """
        self._root_checked()
        if not self._dynamic_scope:
            self._walking = True
            try:
                return self._below(path)
            except _DynamicScope:
                # A `$dynamicRef` on the way reads the dynamic scope, which the walk carried
                # none of: it walks again keeping one, each reading carrying its path's.
                self._keep_the_dynamic_scope()
            finally:
                self._walking = False
        return self._below(path)

    def _below(self, path: Sequence[str | _Item]) -> Validator[Any]:
        """Return `below` of ``path``, walked from the root under the scope it enters.

        Each step reads a reference's target once under one scope, however many branches
        reach it, and the next step and the compile read that reading once. A schema of a
        JSON document has one parent, so branches meet at a reference's target alone, and a
        chain of definitions each applying the next twice is read once a definition and step.
        """
        reading: _Reading = ("node", self.root, "", ())
        for step in path:
            reading = self._step(reading, step, frozenset(), {})
        return self._read(reading)

    def properties(self) -> dict[str, Validator[Any]]:
        """Return each key a branch of the root names, with the values a member holds at it.

        A key is named by ``properties``, ``required`` or ``dependentRequired`` in a schema
        object that applies to the root in place: the root, and what ``allOf``, ``anyOf``,
        ``oneOf``, ``if``, ``then``, ``else`` and ``dependentSchemas`` apply there (Attouche et
        al. 2024, §4.3), and a ``$ref``'s target, which applies beside the keywords around it
        (draft 2020-12, section 8.2.3.1), a ``$dynamicRef`` read at the target it first
        resolves to. A schema object holds where each of its keywords does (Attouche et al.
        2024, §4.5), so each key's set is `below` of it, the meet of what every keyword of every
        branch says there, ``patternProperties`` and ``additionalProperties`` included, and an
        upper bound as `below` is. A root valgebra proves to admit no object lists no key, as a
        root of no record names none a member holds. Raises `Unsupported` where `compile` does,
        a document of an older draft included, which reads through `upgrade` first.
        """
        self._root_checked()
        if intersection(self.compile(self.root), OBJECT).is_empty():
            return {}
        names: set[str] = set()
        stack: list[tuple[object, str]] = [(self.root, "")]
        seen: set[_Target] = set()
        while stack:
            node, around = stack.pop()
            if not isinstance(node, dict) or (id(node), around) in seen:
                continue
            seen.add((id(node), around))
            base = _within(around, node)
            names.update(_names(node))
            stack.extend((sub, base) for sub in _in_place(node))
            stack.extend(
                self._locate(node[keyword], base)
                for keyword in ("$ref", "$dynamicRef")
                if isinstance(node.get(keyword), str)
            )
        return {name: self.below((name,)) for name in sorted(names)}

    def keywords_failed(self, instance: object, path: Sequence[object]) -> list[tuple[str, str]]:
        """Return each keyword that refuses the value at ``path`` in ``instance``, and where it is.

        JSON Schema's output names, for each failure, the keyword that made it and the
        keyword's location along the evaluation path, through each ``$ref`` (draft 2020-12,
        sections 12.3.1 and 12.3.3). valgebra reports the instance's path alone, so the
        keywords are read again on the value: a schema object's result is the conjunction of
        its keywords', a dependent one read after those it depends on, so the keywords an
        instance fails made its failure (Attouche et al. 2024, §4.5). A keyword is compiled
        beside the ones it depends on, at the object's base URI, and named where that set
        refuses the value and they alone do not: the ones that pin a kind, ``type``,
        ``const`` and ``enum``, before the rest of their object, so a value of the wrong
        kind is named by its kind, and the ones that read the value's items or fields after
        it.

        The schema objects that apply at ``path`` are reached from the root: through
        ``properties``, a matching ``patternProperties`` or ``additionalProperties``, the
        ``prefixItems`` entry or ``items`` at an element's place, and in place through ``allOf``
        and ``$ref``, the ``then`` or ``else`` its ``if`` picks, the ``dependentSchemas`` of a
        key the object holds, and the branches of an ``anyOf`` or a ``oneOf`` none of which
        holds, since an applicator combines its branches' results and one that holds leaves the
        others' out (Attouche et al. 2024, §4.3). A key the object lacks is named by the
        ``required`` or ``dependentRequired`` asking for it, one refused as it stands by
        ``propertyNames`` or ``unevaluatedProperties``, and a value no schema admits by the
        applicator of its ``false``. A failure no keyword made, as one valgebra reports of a
        branch that does not apply, is named by none, and the list is empty.
        """
        root, steps = _Site(self.root, "", "", "", instance), list(path)
        failed: list[tuple[str, str]] = []
        for site in self._applying(root, steps):
            if isinstance(site.node, dict):
                failed += [
                    (keyword, f"{site.where}/{_escaped(keyword)}")
                    for keyword in sorted(site.node, key=lambda name: _RANK.get(name, _ASSERTED))
                    if self._refuses(site, keyword)
                ]
            elif site.node is False and site.by:
                failed.append((site.by, site.where))
        for site in self._applying(root, steps[:-1]) if steps else ():
            failed += self._step_failed(site, steps[-1])
        return failed

    def located(self, failure: Mapping[str, object], instance: object) -> dict[str, object]:
        """Return a failure valgebra reports, with the keyword that made it and its location.

        The failure gains ``keyword`` and ``keywordLocation``, the first of `keywords_failed`
        at its ``path``, as JSON Schema's output names an error (draft 2020-12, section 12.3),
        the location a JSON Pointer from the root, the empty pointer the root itself; a
        failure no keyword is found for gains neither. A failure whose code no schema makes
        gains neither without a search: a value nested past the walk's bound, one holding
        itself, one changed while the walk read it, and a document the parser refused before
        any schema saw it, each valgebra's walk or parser reports, and a keyword read on the
        value again would name one that did not make it. Every other key is valgebra's.
        """
        out = dict(failure)
        if failure.get("code") in _NO_KEYWORD:
            return out
        path = failure.get("path")
        found = self.keywords_failed(instance, path if isinstance(path, tuple) else ())
        if found:
            out["keyword"], out["keywordLocation"] = found[0]
            walked = self._walked(found[0][1])
            if walked[1] is not None:
                out["absoluteKeywordLocation"] = walked[1]
        return out

    def at(self, location: str) -> object:
        """Return the schema object holding the keyword a location along the evaluation path names.

        Such a location passes through ``$ref`` as through a keyword, so a JSON Pointer walk of
        the document may not resolve it (draft 2020-12, section 12.3.1); each ``$ref`` on the way
        is resolved here against the base URI around it, as evaluation resolved it. A location
        ending on a keyword returns the schema object the keyword sits in, a keyword holding a
        subschema as ``additionalProperties`` does among them, since the location names the
        validating keyword (draft 2020-12, section 12.3.1), as python-jsonschema's
        ``ValidationError.schema`` gives the schema its failing keyword sits in. One ending on a
        member of a map or a list of subschemas, as a ``false`` under ``properties``, returns
        that subschema, one ending on ``$ref`` the schema it names, and the empty pointer the
        root. Raises `Unsupported` for a location naming nothing in the document.
        """
        return self._walked(location)[0]

    def _walked(self, location: str) -> tuple[object, str | None]:
        """Return what `_walk` of ``location`` finds, walked once a compiler where it is kept.

        What a walk reads is fixed for the compiler's life: the document, each reference's
        target (`_locate`) and each object's place (`_places`). A location entering no
        reference's target twice is kept, and those are as many as the document's paths. One
        entering a target again runs through a recursion as deep as a value goes, so such
        locations are as many as the values asked: each is walked again, and the compiler
        keeps no more than its document bounds. A location refused is walked again, and
        refused again.
        """
        if (walked := self._walks.get(location)) is None:
            found, absolute, again = self._walk(location)
            walked = (found, absolute)
            if not again:
                self._walks[location] = walked
        return walked

    def _walk(self, location: str) -> tuple[object, str | None, bool]:
        """Return what `at` returns, the location as an absolute URI, and a target met twice.

        The third says whether the walk entered a reference's target twice. The second is
        the canonical URI of the schema resource the location ends in, with a JSON Pointer
        fragment from that resource's root, as ``absoluteKeywordLocation`` is written (draft
        2020-12, section 12.3.2), and None where that resource declares no absolute URI or
        sits in another document.
        """
        if location and not location.startswith("/"):
            msg = f"location {location!r} is no JSON Pointer"
            raise Unsupported(msg)
        node, base, pointer, kind = self.root, self._root_base, "", "schema"
        holder: object
        # Whether the last step names a keyword, rather than a member of a map or a list of
        # subschemas or a `$ref`'s target.
        keyword = False
        # Each reference's target the walk entered, by identity, and whether it entered one
        # twice.
        entered: set[int] = set()
        again = False
        for raw in location.split("/")[1:]:
            step = raw.replace("~1", "/").replace("~0", "~")
            if kind == "schema" and isinstance(node, dict) and step == "$ref" and step in node:
                # The target's place is its resource's, its own `$id` already read there.
                node, base = self._locate(node["$ref"], base)
                base, pointer = self._places().get(id(node), (base, None))
                keyword, again = False, again or id(node) in entered
                entered.add(id(node))
                continue
            if kind == "schema" and isinstance(node, dict) and step in node:
                holder, node = node, node[step]
                kind, keyword = _HOLDS.get(step), True
            elif kind == "map" and isinstance(node, dict) and step in node:
                node, kind, keyword = node[step], "schema", False
            elif kind == "list" and isinstance(node, list) and _INDEX.fullmatch(step):
                if int(step) >= len(node):
                    msg = f"location {location!r} names nothing in the document"
                    raise Unsupported(msg)
                node, kind, keyword = node[int(step)], "schema", False
            else:
                msg = f"location {location!r} names nothing in the document"
                raise Unsupported(msg)
            if pointer is not None:
                pointer = f"{pointer}/{raw}"
            if kind == "schema" and isinstance(node, dict) and "$id" in node:
                base, pointer = _within(base, node), ""
        # A location ending on a keyword names it, one holding schemas as `oneOf` does or one
        # subschema as `not` does among them: the object holding it is the one returned.
        found = holder if keyword else node
        if pointer is None or ":" not in base:
            return found, None, again
        return found, f"{base}#{quote(pointer, safe=_FRAGMENT)}", again

    def _arounds(self) -> dict[int, str | None]:
        """Return the base URI around each schema object of the document, by its identity.

        Read once, over the subschemas `_places` walks, and no pointer written, since `compile`
        and `resolve` read the base alone: an object held under two bases is None, with no one
        base around it.
        """
        if self._around is None:
            around: dict[int, str | None] = {}
            pending: list[tuple[object, str]] = [(self.root, self._root_base)]
            while pending:
                node, base = pending.pop()
                if not isinstance(node, dict):
                    continue
                if around.setdefault(id(node), base) != base:
                    around[id(node)] = None
                if "$id" in node and node is not self.root:
                    base = _within(base, node)
                for key, value in node.items():
                    if key in _ONE or key in _ONE_BESIDE:
                        pending.append((value, base))
                    elif key in _MAP and isinstance(value, dict):
                        pending += [(v, base) for v in value.values()]
                    elif (key in _MANY or key == "prefixItems") and isinstance(value, list):
                        pending += [(v, base) for v in value]
            self._around = around
        return self._around

    def _places(self) -> dict[int, tuple[str, str]]:
        """Return the base URI and the pointer from its resource's root of each object.

        Read once, over the document the compiler holds: an object a reference names is placed
        by its identity, wherever the reference named it from. A reference may name an object
        inside a value no keyword reads as a schema, as `default`'s, and its location is
        written as any other's (draft 2020-12, section 12.3.2): it is placed in the resource
        around the value, since an `$id` inside the value is a value, not a keyword. The map
        is kept once it is whole, as `_arounds` keeps its own, so a read stopped halfway keeps
        none of it.
        """
        if self._placed is None:
            placed: dict[int, tuple[str, str]] = {}
            # Each node, its base and pointer, and whether a keyword reads it as a schema.
            pending: list[tuple[object, str, str, bool]] = [(self.root, self._root_base, "", True)]
            while pending:
                node, base, pointer, schema = pending.pop()
                if isinstance(node, list):
                    pending += [(v, base, f"{pointer}/{i}", False) for i, v in enumerate(node)]
                    continue
                if not isinstance(node, dict):
                    continue
                if schema and "$id" in node and node is not self.root:
                    base, pointer = _within(base, node), ""
                placed[id(node)] = (base, pointer)
                for key, value in node.items():
                    at = f"{pointer}/{_escaped(key)}"
                    if schema and (key in _ONE or key in _ONE_BESIDE):
                        pending.append((value, base, at, True))
                    elif schema and key in _MAP and isinstance(value, dict):
                        pending += [
                            (v, base, f"{at}/{_escaped(k)}", True) for k, v in value.items()
                        ]
                    elif schema and key in _LISTS and isinstance(value, list):
                        pending += [(v, base, f"{at}/{i}", True) for i, v in enumerate(value)]
                    else:
                        pending.append((value, base, at, False))
            self._placed = placed
        return self._placed

    def _applying(
        self, site: _Site, path: list[object], seen: frozenset[int] = frozenset()
    ) -> Iterator[_Site]:
        """Yield the schema objects whose failures, on the value at ``path``, are the site's own."""
        node = site.node
        if not isinstance(node, dict):
            if not path:
                yield site
            return
        if id(node) in seen:
            return
        seen |= {id(node)}
        site = site._replace(base=_within(site.base, node))
        if not path:
            yield site
        for child in self._in_place(site):
            yield from self._applying(child, path, seen)
        below = _at(site.value, path[0]) if path else _ABSENT
        if below is _ABSENT:
            return
        for child, at in self._children_at(node, path[0]):
            by = at.partition("/")[0]
            inner = _Site(child, site.base, f"{site.where}/{at}", by, below)
            yield from self._applying(inner, path[1:])

    def _in_place(self, site: _Site) -> Iterator[_Site]:
        """Yield the subschemas a schema object applies to its own value and fails by."""
        node, base, where, _, value = site
        if not isinstance(node, dict):
            return
        for at, member in enumerate(node.get("allOf", ())):
            yield _Site(member, base, f"{where}/allOf/{at}", "allOf", value)
        if isinstance(reference := node.get("$ref"), str):
            target, target_base = self._locate(reference, base)
            yield _Site(target, target_base, f"{where}/$ref", "$ref", value)
        for keyword in ("anyOf", "oneOf"):
            # A branch that holds leaves the others' failures out: an `anyOf` holds, and a
            # `oneOf` fails, if it does, by holding twice, which no branch's keyword made.
            if keyword in node and self._holds({"anyOf": node[keyword]}, base, value) is False:
                for at, member in enumerate(node[keyword]):
                    yield _Site(member, base, f"{where}/{keyword}/{at}", keyword, value)
        if "if" in node and (picked := self._holds(node["if"], base, value)) is not None:
            branch = "then" if picked else "else"
            if branch in node:
                yield _Site(node[branch], base, f"{where}/{branch}", branch, value)
        for keyword, name, member in _dependent_schemas_of(node):
            if isinstance(value, Mapping) and name in value:
                at = f"{keyword}/{_escaped(name)}"
                yield _Site(member, base, f"{where}/{at}", keyword, value)

    def _holds(self, schema: object, base: str, value: object) -> bool | None:
        """Return whether ``schema`` at ``base`` admits ``value``: None where it is refused."""
        try:
            return self._compile_at(schema, base).is_valid(value)
        except _DynamicScope:
            # Start again here: under a base, `compile` reads a schema object past `_parts`.
            self._keep_the_dynamic_scope()
            return self._holds(schema, base, value)
        except Unsupported:
            return None

    def _refuses(self, site: _Site, keyword: str) -> bool:
        """Return whether ``keyword`` refuses the site's value, its siblings' failures left out."""
        node, base, _, _, value = site
        if not isinstance(node, dict) or keyword in _ENTERED:
            return False
        # `format` is read as the compiler reads it (draft 2020-12, section 7.2.2): one that
        # asserts refuses as its own keyword, and one that annotates refuses no value.
        if keyword in ANNOTATIONS and keyword != "format":
            return False
        beside = {name: node[name] for name in _BESIDE.get(keyword, ()) if name in node}
        held = node[keyword]
        if keyword == "dependencies":
            # Its arrays of names refuse as this keyword; its subschemas are walked into.
            held = {key: names for by, key, names in _dependent_names_of(node) if by == keyword}
        if self._holds({**beside, keyword: held}, base, value) is not False:
            return False
        return not beside or self._holds(beside, base, value) is True

    def _step_failed(self, site: _Site, step: object) -> list[tuple[str, str]]:
        """Return each keyword of a schema object that refuses its value for ``step`` itself."""
        node, base, where, _, value = site
        if not isinstance(node, dict):
            return []
        found: list[str] = []
        if _at(value, step) is not _ABSENT:
            if (
                isinstance(step, str)
                and "propertyNames" in node
                and self._holds(node["propertyNames"], base, step) is False
            ):
                found.append("propertyNames")
            left = "unevaluatedProperties" if isinstance(step, str) else "unevaluatedItems"
            if left in node and self._refuses(site, left):
                found.append(left)
        elif isinstance(value, Mapping):
            if step in node.get("required", ()):
                found.append("required")
            for keyword, name, names in _dependent_names_of(node):
                if name in value and step in names and keyword not in found:
                    found.append(keyword)
        return [(keyword, f"{where}/{keyword}") for keyword in found]

    def _children_at(self, node: dict[str, Any], step: object) -> list[tuple[object, str]]:
        """Return the subschemas a step's own applicators give it, and the path to each."""
        if isinstance(step, int):
            prefix = node.get("prefixItems")
            if isinstance(prefix, list) and step < len(prefix):
                return [(prefix[step], f"prefixItems/{step}")]
            return [(node["items"], "items")] if "items" in node else []
        if not isinstance(step, str):
            return []
        named = node.get("properties")
        children: list[tuple[object, str]] = []
        if isinstance(named, dict) and step in named:
            children.append((named[step], f"properties/{_escaped(step)}"))
        patterns = node.get("patternProperties")
        matched = [
            (sub, f"patternProperties/{_escaped(pattern)}")
            for pattern, sub in (patterns.items() if isinstance(patterns, dict) else [])
            if _search(pattern).is_valid(step)
        ]
        children.extend(matched)
        if "additionalProperties" in node and not matched and not children:
            children.append((node["additionalProperties"], "additionalProperties"))
        return children

    def _root_checked(self) -> None:
        """Refuse a root `compile` refuses before reading any keyword of it."""
        if (draft := older(self.root)) is not None:
            name = "2019-09" if draft == DRAFT2019 else f"0{draft}"
            msg = f"a draft-{name} document is read through `upgrade` first"
            raise Unsupported(msg)
        if isinstance(self.root, dict) and self.root.get("$schema", DRAFT) != DRAFT:
            msg = f"$schema {self.root['$schema']!r}: this dialect is not supported"
            raise UnsupportedDialect(msg)

    def _step(
        self,
        reading: _Reading,
        step: str | _Item,
        seen: frozenset[_Target],
        stepped: dict[_Key, _Reading],
    ) -> _Reading:
        """Return the reading of the values one ``step`` below the values ``reading`` reads.

        ``seen`` holds the schemas the path to this one passed through in place, where reading
        one again would not end, a loop whose behavior the draft leaves undefined (draft
        2020-12, section 9.4.1); ``stepped`` the reading of each reference's target this step
        made, in `_referenced`.
        """
        kind = reading[0]
        if kind in ("all", "any"):
            return (kind, tuple(self._step(r, step, seen, stepped) for r in reading[1]))
        if kind != "node":
            return self._step_held(reading, step, seen, stepped)
        _, node, around, scope = reading
        if not isinstance(node, dict):
            return _ANY if node is not False else _NONE
        target = (id(node), around)
        if target in seen:
            return _ANY
        seen |= {target}
        base = _within(around, node)
        # A resource setting a dynamic anchor enters the scope, as `_compile_object` enters it.
        if self._dynamic_scope and base in self._dynamic_in:
            scope = self._entered(scope, base)
        parts: list[_Reading] = [
            *self._kind_readings(node, step),
            *self._applied(node, base, scope, step),
        ]
        # Most nodes hold no applicator: three key tests spare them three lookups each.
        if "allOf" in node or "anyOf" in node or "oneOf" in node:
            for keyword in ("allOf", "anyOf", "oneOf"):
                if isinstance(node.get(keyword), list):
                    read = tuple(
                        self._step(("node", m, base, scope), step, seen, stepped)
                        for m in node[keyword]
                    )
                    parts.append(("all" if keyword == "allOf" else "any", read))
        if "if" in node and "else" in node:
            then = (
                self._step(("node", node["then"], base, scope), step, seen, stepped)
                if "then" in node
                else _ANY
            )
            taken = (
                "all",
                (self._step(("node", node["if"], base, scope), step, seen, stepped), then),
            )
            otherwise = self._step(("node", node["else"], base, scope), step, seen, stepped)
            parts.append(("any", (taken, otherwise)))
        if isinstance(node.get("$ref"), str):
            located = self._locate(node["$ref"], base)
            parts.append(self._referenced(located, scope, step, seen, stepped))
        dependent = node.get("dependentSchemas")
        if isinstance(step, str) and isinstance(dependent, dict) and step in dependent:
            parts.append(self._step(("node", dependent[step], base, scope), step, seen, stepped))
        return ("all", tuple(parts))

    def _referenced(
        self,
        located: tuple[object, str],
        scope: _Scope,
        step: str | _Item,
        seen: frozenset[_Target],
        stepped: dict[_Key, _Reading],
    ) -> _Reading:
        """Return `_step` of the schema a reference locates, read once a step under ``scope``.

        Every branch reaching the schema holds the one reading, `shared` where it is a meet of
        readings. A reading kept is read again where another path would cut a loop through it
        at another schema: each unrolls the loop to a cut and reads every value there, so each
        holds what a member holds, and the set stays an upper bound.
        """
        key = ((id(located[0]), located[1]), scope)
        if (done := stepped.get(key)) is None:
            read = self._step(("node", *located, scope), step, seen, stepped)
            # A meet of no readings is every value, which a meet reading it leaves out.
            shared = read[0] == "all" and read[1]
            done = stepped[key] = ("shared", read[1], [None, None]) if shared else read
        return done

    def _step_held(
        self,
        reading: _Reading,
        step: str | _Item,
        seen: frozenset[_Target],
        stepped: dict[_Key, _Reading],
    ) -> _Reading:
        """Return `_step` of values, of a `shared` reading, once into its cell, or of none."""
        kind = reading[0]
        if kind == "values":
            return ("values", tuple(_children(reading[1], step)))
        if kind == "shared":
            cell = reading[2]
            if (done := cell[0]) is None:
                parts = tuple(self._step(r, step, seen, stepped) for r in reading[1])
                done = cell[0] = ("shared", parts, [None, None])
            return done
        return reading

    def _entered(self, scope: _Scope, uri: str) -> _Scope:
        """Return ``scope`` with the resource at ``uri`` entered, as `_entering` enters it."""
        self._scope.append(scope)
        try:
            return self._entering(uri)
        finally:
            self._scope.pop()

    def _compiled_under(self, schema: object, base: str, scope: _Scope) -> Validator[Any]:
        """Return `_compile_at` of ``schema`` under the dynamic scope a reading entered."""
        self._scope.append(scope)
        try:
            return self._compile_at(schema, base)
        finally:
            self._scope.pop()

    def _kind_readings(self, node: dict[str, Any], step: str | _Item) -> list[_Reading]:
        """Return the readings a step's kind, and a listed value, give: none, or no value."""
        named = node.get("type")
        kinds = set(named) if isinstance(named, list) else {named} if named else None
        wanted = "array" if step is ITEM else "object"
        parts: list[_Reading] = []
        if kinds is not None and wanted not in kinds:
            parts.append(_NONE)
        if "const" in node:
            parts.append(("values", tuple(_children([node["const"]], step))))
        if isinstance(node.get("enum"), list):
            parts.append(("values", tuple(_children(node["enum"], step))))
        return parts

    def _applied(
        self, node: dict[str, Any], base: str, scope: _Scope, step: str | _Item
    ) -> list[_Reading]:
        """Return the readings of the subschemas a step's own applicators give it."""
        if step is ITEM:
            # An element past a prefix with no `items` after it may be any value.
            if "items" not in node:
                return []
            prefix = node.get("prefixItems")
            places = [*prefix] if isinstance(prefix, list) else []
            return [("any", tuple(("node", sub, base, scope) for sub in [*places, node["items"]]))]
        if not isinstance(step, str):
            return []
        named = node.get("properties")
        parts: list[_Reading] = []
        if isinstance(named, dict) and step in named:
            parts.append(("node", named[step], base, scope))
        patterns = node.get("patternProperties")
        matched = [
            sub
            for pattern, sub in (patterns.items() if isinstance(patterns, dict) else [])
            if _search(pattern).is_valid(step)
        ]
        parts.extend(("node", sub, base, scope) for sub in matched)
        if (
            "additionalProperties" in node
            and not matched
            and not (isinstance(named, dict) and step in named)
        ):
            parts.append(("node", node["additionalProperties"], base, scope))
        names = node.get("propertyNames")
        if "propertyNames" in node and not self._compiled_under(names, base, scope).is_valid(step):
            parts.append(_NONE)
        return parts

    def _read(self, reading: _Reading) -> Validator[Any]:
        """Return the set a reading names."""
        kind = reading[0]
        if kind == "node":
            return self._compiled_under(reading[1], reading[2], reading[3])
        if kind == "values":
            return union(*map(_constant, reading[1]))
        if kind == "none":
            return nothing
        if kind == "any":
            return union(*map(self._read, reading[1]))
        if kind == "shared":
            # A shared reading is a part of the meet its reference's node makes, which meets
            # `JSON`: the parts alone are the set there.
            cell = reading[2]
            if (found := cell[1]) is None:
                found = cell[1] = intersection(*(self._read(r) for r in reading[1] if r != _ANY))
            return found
        # A meet: valgebra's union of none is `nothing`, and its meet of `JSON` alone is `JSON`.
        return intersection(JSON, *(self._read(r) for r in reading[1] if r != _ANY))

    def _resource(self, uri: str, reference: str) -> tuple[object, str]:
        """Return the resource ``uri`` names, and the base URI around it."""
        # The index records the root at its own base first: it is named alike before and after.
        if uri == self._root_base:
            return self.root, ""
        if uri in self._claimed_twice:
            msg = (
                f"$ref {reference!r} names {uri!r}, which two schema objects of one document claim"
            )
            raise Unsupported(msg)
        if uri in self._resources:
            return self._resources[uri]
        if uri in self._refused:
            msg = f"$ref {reference!r} names a document refused: {self._refused[uri]}"
            raise Unsupported(msg)
        msg = f"$ref {reference!r} names a document this one does not hold"
        raise Unsupported(msg)

    def _locate(self, reference: object, base: str) -> tuple[object, str]:
        """Return the schema a reference names from ``base``, and the base URI around it.

        The reference resolves against ``base`` to a resource's URI and a fragment: none
        names the resource, a JSON pointer a schema inside it, and any other an anchor.
        """
        if not isinstance(reference, str):
            msg = f"keyword '$ref' holds {reference!r:.60}, as no schema may"
            raise Unsupported(msg)
        if (found := self._located.get((reference, base))) is None:
            found = self._located[reference, base] = self._find(reference, base)
        return found

    def _find(self, reference: str, base: str) -> tuple[object, str]:
        uri, _, fragment = _join(base, reference).partition("#")
        fragment = unquote(fragment) if "%" in fragment else fragment
        anchor = fragment and not fragment.startswith("/")
        if not self._indexed and (anchor or uri != self._root_base):
            self._index(self.root)
        node, around = self._resource(uri, reference)
        if anchor:
            if (uri, fragment) in self._claimed_twice:
                msg = f"$ref {reference!r} names an anchor two schema objects of its resource set"
                raise Unsupported(msg)
            if (uri, fragment) not in self._anchors:
                msg = f"$ref {reference!r} names no anchor of its resource"
                raise Unsupported(msg)
            return self._anchors[uri, fragment]
        for raw in fragment.split("/")[1:]:
            part = raw.replace("~1", "/").replace("~0", "~") if "~" in raw else raw
            inside = _within(around, node)
            if isinstance(node, dict) and part in node:
                node = node[part]
            elif isinstance(node, dict) and part == "items" and "prefixItems" in node:
                # An older draft's pointer into an `items` array that `upgrade` renamed.
                node = node["prefixItems"]
            elif isinstance(node, list) and _INDEX.fullmatch(part) and int(part) < len(node):
                node = node[int(part)]
            else:
                msg = f"$ref {reference!r} names nothing in the document"
                raise Unsupported(msg)
            around = inside
        return node, around


#: A schema to compile, by its node and the base URI around it.
_Target: TypeAlias = tuple[int, str]
#: The schema each reference names, beside the base around it.
_Named: TypeAlias = list[tuple[object, str]]


class _Item:
    """An element of an array, as a step of `Compiler.below`'s path."""

    def __repr__(self) -> str:
        return "ITEM"


#: Any element of an array, as a step of `Compiler.below`'s path.
ITEM = _Item()

#: What `Compiler.below` reads at a step, before it compiles: a schema under the base URI
#: around it and the dynamic scope its path entered, the meet or the union of readings, the
#: values listed values hold there, or every value or none. The meet a reference's target
#: reads is `("shared", parts, cell)`, held by every branch reaching it, and its cell keeps
#: what the next step and the compile make of it, so each makes it once.
_Reading: TypeAlias = tuple[Any, ...]
_ANY: _Reading = ("all", ())
_NONE: _Reading = ("none",)


def _names(node: dict[str, Any]) -> set[str]:
    """Return the keys one schema object names: its properties, and those it requires."""
    named = node.get("properties")
    listed = [*named] if isinstance(named, dict) else []
    required = node.get("required")
    if isinstance(required, list):
        listed.extend(required)
    # `compile`, which runs first, refuses a dependency whose value is no array of strings.
    for _, key, keys in _dependent_names_of(node):
        listed.extend([key, *keys])
    return {name for name in listed if isinstance(name, str)}


def _in_place(node: dict[str, Any]) -> Iterator[object]:
    """Yield each subschema a schema object applies to its own instance."""
    for keyword in ("allOf", "anyOf", "oneOf"):
        if isinstance(node.get(keyword), list):
            yield from node[keyword]
    for keyword in ("if", "then", "else"):
        if keyword in node:
            yield node[keyword]
    for _, _, member in _dependent_schemas_of(node):
        yield member


def _dependent_names_of(node: dict[str, Any]) -> Iterator[tuple[str, str, list[str]]]:
    """Yield each array of names a key asks for: the keyword it is under, the key, the names."""
    for keyword in ("dependentRequired", "dependencies"):
        held = node.get(keyword)
        for key, value in held.items() if isinstance(held, dict) else ():
            if isinstance(value, list):
                yield keyword, key, value


def _dependent_schemas_of(node: dict[str, Any]) -> Iterator[tuple[str, str, object]]:
    """Yield each subschema a key asks for: the keyword it is under, the key, the subschema."""
    for keyword in ("dependentSchemas", "dependencies"):
        held = node.get(keyword)
        for key, value in held.items() if isinstance(held, dict) else ():
            if not isinstance(value, list):
                yield keyword, key, value


def _children(values: Iterable[object], step: str | _Item) -> Iterator[object]:
    """Yield what listed values hold one step below: a key's value, or each element."""
    for value in values:
        if step is ITEM and isinstance(value, list):
            yield from value
        elif isinstance(step, str) and isinstance(value, dict) and step in value:
            yield value[step]


#: The dynamic anchors in scope, each name with the target of the schema object the
#: outermost resource entered binds it to, sorted by name (draft 2020-12, section 7.1).
_Scope: TypeAlias = tuple[tuple[str, _Target], ...]

#: A target, under the dynamic scope it is compiled in.
_Key: TypeAlias = tuple[_Target, _Scope]

#: A schema, the set it compiles to and the set's size (`Compiler.compiled`).
_Built: TypeAlias = tuple[object, Validator[Any], int]


@dataclass(frozen=True, slots=True)
class Evaluated:
    """What a schema evaluates at its instance.

    Keys by name, by pattern or every one, and items in a prefix, every one, or those in a
    ``contains`` set.
    """

    names: frozenset[str] = frozenset()
    patterns: frozenset[str] = frozenset()
    every_key: bool = False
    prefix: int = 0
    every_item: bool = False
    contained: tuple[Validator[Any], ...] = ()

    def __or__(self, other: Evaluated) -> Evaluated:
        return Evaluated(
            self.names | other.names,
            self.patterns | other.patterns,
            self.every_key or other.every_key,
            max(self.prefix, other.prefix),
            self.every_item or other.every_item,
            self.contained + other.contained,
        )


#: One case of what a schema evaluates: the sets an instance of it is in, and what it
#: evaluates there.
Case: TypeAlias = tuple[list[Validator[Any]], Evaluated]
#: The branches an ``anyOf`` beside ``unevaluated*`` may hold: every nonempty set of them
#: that holds is a case, fifteen for four.
_BRANCHES = 4
#: The cases one ``unevaluated*`` reads before it is refused: each is a set built.
_EVALUATION_CASES = 64


#: The case of no condition, on which nothing is evaluated: what `_product` multiplies by.
_NOTHING: Case = ([], Evaluated())


def _product(cases: list[Case], others: list[Case]) -> list[Case]:
    """Return every case of one list met with every case of the other.

    The case of no condition, `_NOTHING`, alone is the product's identity, and most of a
    schema's keywords give it: either list is returned as it stands, no case built anew.
    """
    if others == [_NOTHING]:
        return cases
    if cases == [_NOTHING]:
        return others
    return [(a + b, x | y) for a, x in cases for b, y in others]


def _join(base: str, reference: str) -> str:
    """Return ``reference`` resolved against ``base``, as RFC 3986 section 5 resolves it.

    `urljoin` returns a fragment alone where the base's scheme is not one it knows to be
    hierarchical, as ``urn:`` is not; a fragment changes no other part of the base. An empty
    base, a document with no ``$id``, leaves the reference as it is, as `urljoin` leaves it.
    """
    if reference.startswith("#"):
        return base + reference
    return _joined(base, reference) if base else reference


@functools.lru_cache(maxsize=4096)
def _joined(base: str, reference: str) -> str:
    """Return `urljoin` of the two, kept while the pair is among the last 4096 asked.

    `urljoin` takes about 2 us for two absolute URIs on CPython 3.13 to 3.15, and a compile
    resolves the same ``$id`` against the same base once for each schema object it reads
    there.
    """
    return urljoin(base, reference)


def _within(base: str, schema: object) -> str:
    """Return the base URI inside ``schema``: its ``$id`` resolved against ``base``.

    A fragment is no part of a base URI: draft 2020-12 has ``$anchor`` name one, and an
    older draft's ``$id`` fragment is one `upgrade` rewrites to it.
    """
    identifier = schema.get("$id") if isinstance(schema, dict) else None
    return _join(base, identifier).partition("#")[0] if isinstance(identifier, str) else base


def _subschemas(schema: dict[str, Any]) -> Iterator[object]:
    """Yield the subschemas a schema object's keywords hold."""
    for key, value in schema.items():
        if key in _ONE or key == "items":
            yield value
        elif (key in _MANY or key == "prefixItems") and isinstance(value, list):
            yield from value
        elif key in _MAP and isinstance(value, dict):
            yield from value.values()


def _copied(value: object, copies: dict[int, tuple[object, Any]]) -> Any:
    """Return a copy of a document's ``value``, sharing no array and no object with it.

    ``copies`` holds each one copied beside its copy: a part of a document copied before is that
    copy's part, and no other object takes the identity it is found by. The walk does not
    recurse, as a compile deep in a document has few of Python's frames left.
    """
    whole: list[Any] = [value]
    stack: list[Any] = [whole]
    while stack:
        held = stack.pop()
        for at, here in held.items() if isinstance(held, dict) else enumerate(held):
            if type(here) not in _LEAVES and isinstance(here, (dict, list)):
                if id(here) not in copies:
                    copies[id(here)] = here, here.copy()
                    stack.append(copies[id(here)][1])
                held[at] = copies[id(here)][1]
    return whole[0]


def _references(node: object, base: str) -> Iterable[tuple[str, str]]:
    """Return every reference in ``node``'s subtree once, with the base URI it resolves against.

    A ``$dynamicRef`` counts as the ``$ref`` it is read as (`_dynamic_ref`). The walk holds one
    base for a whole resource, and begins again at each schema object whose ``$id`` starts one.
    """
    found: dict[tuple[str, str], None] = {}
    resources = [(node, base)]
    for top, around in resources:
        inside = _within(around, top)
        stack = [top]
        while stack:
            here = stack.pop()
            if isinstance(here, dict):
                if "$id" in here and here is not top:
                    resources.append((here, inside))
                    continue
                for keyword in ("$ref", "$dynamicRef"):
                    if keyword in here and isinstance(here[keyword], str):
                        found[here[keyword], inside] = None
                stack += [v for v in here.values() if type(v) not in _LEAVES]
            elif isinstance(here, list):
                stack += [v for v in here if type(v) not in _LEAVES]
    return found


def _type(_c: Compiler, s: dict[str, Any]) -> Validator[Any]:
    named = s["type"]
    try:
        # Hand on a single kind's set itself, which `union` would copy (`_body`).
        return KINDS[named] if isinstance(named, str) else _any_of_kinds(tuple(named))
    except KeyError as exc:
        msg = f"unknown type {exc.args[0]!r}"
        raise Unsupported(msg) from exc


@functools.lru_cache(maxsize=4096)
def _any_of_kinds(names: tuple[str, ...]) -> Validator[Any]:
    """Return the set of the kinds ``names``, kept as `KINDS` keeps each.

    The names are seven, so a document's lists of them are few, and each is read at every use.
    """
    return KINDS[names[0]] if len(names) == 1 else union(*(KINDS[name] for name in names))


def _enum(_c: Compiler, s: dict[str, Any]) -> Validator[Any]:
    listed = s["enum"]
    _within_budget(listed, union=len(listed) > 1, what=f"its enum of {len(listed)} values")
    if listed and all(type(v) is str for v in listed):
        return _strings_set(tuple(listed))
    # valgebra's union of none is `nothing`.
    return union(*(_constant(v) for v in listed))


@functools.lru_cache(maxsize=4096)
def _strings_set(values: tuple[str, ...]) -> Validator[Any]:
    """Return the set of the strings ``values``, one `Literal` of them, kept as `_literal_set`.

    It is the union of each string's `_literal_set`, the same normal form, built as one
    `typing.Literal` where the union builds one a string: an enum of eight strings not yet
    asked takes 7.5 us where 34.
    """
    return Validator(_literal(values))


def _const(_c: Compiler, s: dict[str, Any]) -> Validator[Any]:
    _within_budget([s["const"]], union=False, what="its const")
    return _constant(s["const"])


def _within_budget(values: Sequence[object], *, union: bool, what: str) -> None:
    """Raise `Unsupported` for listed values valgebra would refuse to hold, before building them.

    valgebra builds no validator past `MAX_SCHEMA_NODES` nodes, and refuses one only once it is
    built: 50,000 listed integers take seconds to refuse. Each scalar spells as many nodes as
    it has spellings, an integer two (`spellings`), and a union of several values one more; a
    container's own nodes are not counted, so the count is at most valgebra's, and a value it
    passes is built and asked of valgebra as before.
    """
    if _bounded(values, union=union):
        return
    nodes, pending = int(union), list(values)
    while pending and nodes <= MAX_SCHEMA_NODES:
        value = pending.pop()
        if isinstance(value, list):
            pending += value
        elif isinstance(value, dict):
            pending += value.values()
        elif isinstance(value, (int, float)) and not isinstance(value, bool):
            nodes += len(spellings(value))
        else:
            nodes += 1
    if nodes > MAX_SCHEMA_NODES:
        msg = (
            f"{_PAST_VALGEBRAS_LIMIT}: schema is too large: {what} spans {nodes} nodes or"
            f" more, past the limit of {MAX_SCHEMA_NODES}"
        )
        raise Unsupported(msg)


def _bounded(values: Sequence[object], *, union: bool) -> bool:
    """Return whether ``values`` fit the budget with every scalar counted at two nodes.

    A scalar spells one node or two, so where that bound fits, `_within_budget`'s count does,
    and no number is asked for its spellings. Values holding no container are bounded by
    their number alone.
    """
    for value in values:
        if isinstance(value, (list, dict)):
            break
    else:
        return int(union) + 2 * len(values) <= MAX_SCHEMA_NODES
    bound, pending = int(union), list(values)
    while pending and bound <= MAX_SCHEMA_NODES:
        value = pending.pop()
        if isinstance(value, list):
            pending += value
        elif isinstance(value, dict):
            pending += value.values()
        else:
            bound += 2
    return bound <= MAX_SCHEMA_NODES


#: The order bounds and the marker each is read as.
_BOUNDS: Mapping[str, Callable[[float], object]] = {
    "minimum": Ge,
    "maximum": Le,
    "exclusiveMinimum": Gt,
    "exclusiveMaximum": Lt,
}


def _bounds(c: Compiler, s: dict[str, Any]) -> Validator[Any]:
    """Return the numbers within a schema object's order bounds: one interval a kind.

    The bounds of one object meet, and the meet of intervals is the interval holding every
    bound, so the object's bounds are one set: the integers and the floats each under all of
    them, read in one pass of each kind, where a set per bound met the kinds' guards once per
    bound. NaN is no value of either, since it orders against no bound.
    """
    markers = [marker(_bound(s[key])) for key, marker in _BOUNDS.items() if key in s]
    return c.guard("number", _number(*markers))


def _bound(value: float) -> float:
    """Return an order bound in one spelling of its number: an integral float as its int.

    ``0`` and ``0.0`` are one JSON number, and `typing.Annotated` caches a subscript by its
    arguments' equality, where ``Ge(0) == Ge(0.0)``: built from both spellings, a later
    bound would hold the one its process built first, and its error would read ``>= 0`` or
    ``>= 0.0`` by what was compiled before it. valgebra orders an int against a float
    exactly, past 2**53 too, so the set is the same in either spelling.
    """
    return int(value) if isinstance(value, float) and value.is_integer() else value


#: The largest integral step valgebra's `MultipleOf` decides exactly over the floats: past
#: it a step has no float equal to it, and a float multiple of the float nearest it reads
#: as a multiple, so ``1e16`` passed ``multipleOf: 10000000000000001``.
EXACT_STEP = 2**53


class _IntegralStep(MultipleOf):
    """`MultipleOf` of an integral step, a class of its own so no float step stands for it.

    `typing.Annotated` caches a subscript by its arguments' equality, and
    ``MultipleOf(2) == MultipleOf(2.0)``, so in a process that built
    ``Annotated[int, MultipleOf(2.0)]`` first a later ``Annotated[int, MultipleOf(2)]`` held
    the float step, which reads ``2**53 + 1`` as its float, a multiple of 2. valgebra reads
    a marker by the class in its MRO, so this one is read as `MultipleOf`.
    """

    __slots__ = ()


def _multiple_of(c: Compiler, s: dict[str, Any]) -> Validator[Any]:
    """Return multiples of the step: decided for an integral step, in part past that.

    An integral step up to `EXACT_STEP` is valgebra's `MultipleOf`, decided exactly. Past
    it, and for a fraction, the step is checked on the exact rationals the numbers written
    denote: ``0.0075 % 0.0001`` is not zero in binary floating point, and JSON Schema
    means the decimal numbers written. `decimal` would round past its context's 28 digits,
    so ``1e26`` would be refused as a multiple of ``0.01``. What a set still states of such
    multiples, `_multiples_of` writes beside the check.
    """
    step = s["multipleOf"]
    whole = isinstance(step, int) or step.is_integer()
    if whole and abs(int(step)) <= EXACT_STEP:
        return c.guard("number", _number(_IntegralStep(int(step))))
    exact = Fraction(int(step)) if whole else Fraction(str(step))
    multiples, outside = _multiples_of(exact)
    if exact.denominator != _HALF:
        c.opaque.add("multipleOf")
    return intersection(c.guard("number", multiples), complement(outside))


#: The denominator of a step in halves, the fractional step a float's remainder reads exactly.
_HALF = 2


@functools.cache
def _multiples_of(exact: Fraction) -> tuple[Validator[Any], Validator[Any]]:
    """Return the multiples of a step past `EXACT_STEP` or a fraction, and a set of no multiple.

    An integer is a multiple of ``p/q``, in lowest terms, exactly where it is one of ``p``,
    so the integral numbers among them are a set valgebra decides, in either spelling. So are
    all of them where ``q`` is 2: a float with a half in it lies below ``2**52`` and prints as
    the decimal it is, so its binary remainder by the step is the one the decimals have. Any
    other fraction is checked (`_multiples`). The second set holds the number halfway from zero
    to the least fraction the step's denominator writes: a set holding it is refuted to lie
    among the multiples, as a predicate alone refutes none.
    """
    step, multiple = exact.numerator, _multiples(exact)
    if step > EXACT_STEP:
        return opaque(int | float, multiple), _constant(1)
    integral = _number(_IntegralStep(step))
    if exact.denominator == _HALF:
        return union(integral, Annotated[float, MultipleOf(float(exact))]), nothing
    fractions = intersection(opaque(float, multiple), complement(Annotated[float, MultipleOf(1)]))
    halfway = float(1 / Fraction(2 * exact.denominator))
    return union(integral, fractions), nothing if multiple(halfway) else _constant(halfway)


def _asserting(formats: bool | Collection[str]) -> bool | frozenset[str]:  # noqa: FBT001
    """Return which ``format`` values a caller asks to assert, each named one this package reads.

    A name it does not read is the caller's mistake, where a schema holding it is refused.
    """
    if isinstance(formats, bool):
        return formats
    named = frozenset(formats)
    if not named <= READ:
        unread = ", ".join(sorted(map(repr, named - READ)))
        msg = f"{unread}: no format read here, which are {', '.join(sorted(READ))}"
        raise ValueError(msg)
    return named


@functools.cache
def _integers(name: str) -> Validator[Any]:
    """Return the integers an integer format holds, in either spelling, built once a process."""
    least, most = INTEGER_FORMATS[name]
    return intersection(INTEGER, _number(Ge(least), Le(most)))


@functools.cache
def _language(name: str) -> Validator[Any]:
    """Return the strings of a format a regular expression reads, built once a process.

    valgebra reads a pattern into its automaton at each build, about 70 us for ``date``'s, and
    a set is a value: every schema asserting one format holds one set, and the guard around it
    costs a microsecond.
    """
    return Validator(Annotated[str, Regex(LANGUAGES[name])])


@functools.cache
def _multiples(exact: Fraction) -> Callable[[float], bool]:
    """Return the test of a multiple of ``exact``, one callable per step.

    Two schemas asking one step hold one predicate, which valgebra relates to itself.
    """
    step, parts = exact.numerator, exact.denominator

    def multiple(value: float) -> bool:
        # An integral value is the integer it is, as an integral step reads it; the shortest
        # decimal of a large float is not: 3 * 2**70 as a float prints 3.541774862152234e+21,
        # which is no multiple of 1.5, while the integer is one, as a multiple of 3 must be.
        # An integer is a multiple of a fraction in lowest terms where it is one of its numerator.
        if isinstance(value, int) or value.is_integer():
            return int(value) % step == 0
        if not math.isfinite(value):
            return False
        # The decimal the number is written as, over the step, with no fraction reduced: `Decimal`
        # reads the text whole, past the digits its context would round to.
        numerator, denominator = Decimal(str(value)).as_integer_ratio()
        return numerator * parts % (denominator * step) == 0

    return multiple


def _count(s: dict[str, Any], key: str) -> int:
    """Return a length keyword's value as an int: ``2.0`` is the integer 2 in 2020-12.

    valgebra takes an int, and `typing.Annotated` caches ``MaxLen(2.0)`` as equal to
    ``MaxLen(2)``, so a float reaching it would make every later ``MaxLen(2)`` fail too.
    """
    value = s[key]
    integral = isinstance(value, int) or (isinstance(value, float) and value.is_integer())
    if isinstance(value, bool) or not integral or value < 0:
        msg = f"{key} {value!r} is not a non-negative integer"
        raise Unsupported(msg)
    return int(value)


def _min_length(c: Compiler, s: dict[str, Any]) -> Validator[Any]:
    return c.guard("string", Annotated[str, MinLen(_count(s, "minLength"))])


def _max_length(c: Compiler, s: dict[str, Any]) -> Validator[Any]:
    return c.guard("string", Annotated[str, MaxLen(_count(s, "maxLength"))])


def _pattern(c: Compiler, s: dict[str, Any]) -> Validator[Any]:
    return c.guard("string", _search(s["pattern"], c.patterns))


def _min_items(c: Compiler, s: dict[str, Any]) -> Validator[Any]:
    return c.guard("array", Annotated[list[Any], MinLen(_count(s, "minItems"))])


def _max_items(c: Compiler, s: dict[str, Any]) -> Validator[Any]:
    return c.guard("array", Annotated[list[Any], MaxLen(_count(s, "maxItems"))])


def _items(c: Compiler, s: dict[str, Any]) -> Validator[Any]:
    """Compile ``prefixItems`` and ``items`` together, as draft 2020-12 couples them.

    ``prefixItems`` constrains the first positions and admits shorter arrays; ``items``
    constrains every position after the prefix (Attouche et al. 2022, §3.3). A one-element
    list literal is valgebra's homogeneous list, so a fixed length of one is written as a
    length refinement. With no prefix, the repeated tail is the whole set: it holds the
    empty array.
    """
    prefix = [c.compile(p) for p in s.get("prefixItems", [])]
    rest = c.compile(s["items"]) if "items" in s else JSON
    if not prefix:
        return c.guard("array", Validator([rest, ...]))
    shapes: list[object] = [fixed(prefix[:n]) for n in range(len(prefix))]
    shapes.append(Validator([*prefix, rest, ...]))
    return c.guard("array", union(*shapes))


def _contains(c: Compiler, s: dict[str, Any]) -> Validator[Any]:
    """Return the arrays holding as many elements in the subschema as the two counts ask.

    ``minContains`` and ``maxContains`` without ``contains`` assert nothing. Some element is
    in the subschema where not every one is outside it (Attouche et al. 2022, §3.3), which
    valgebra decides. A count past one it does not, and a predicate counts (`_counted`)
    beside what it does: a list of the length whose every element is in the subschema holds
    that many, and a shorter one, or one with no element in it, does not. "At most" is what
    holds no one more, so one count two schemas write under either keyword is one predicate.
    """
    if "contains" not in s:
        return JSON
    low = _count(s, "minContains") if "minContains" in s else 1
    high = _count(s, "maxContains") if "maxContains" in s else math.inf
    # No meet with `ARRAY`: what it would remove, a value that is no list or a list holding
    # one that is no JSON value, the guard's other half or `type` decides, and the
    # universe the set is met with; a meet with the recursive universe leaves a relation
    # to a list of subschemas undecided.
    body = c.compile_body(s["contains"])
    if low > high:
        return c.guard("array", nothing)
    some, every = complement(each(complement(body))), each(body)

    def counted(count: int) -> Validator[Any]:
        c.opaque.add("minContains/maxContains")
        return opaque(list[Any], c.shared(_counted, [s["contains"]], count))

    # A set that reads each element names the ones it refuses, and here none of them is at
    # fault, the list is: each such set stands under a complement, whose failure is the list's.
    parts: list[object] = []
    if low > 0:
        parts.append(some)
    if low > 1:
        held = complement(intersection(complement(every), complement(counted(low))))
        parts += [Annotated[list[Any], MinLen(low)], held]
    if isinstance(high, int):
        none = complement(intersection(some, list[Any]))
        if high == 0:
            parts.append(none)
        else:
            longer = intersection(Annotated[list[Any], MinLen(high + 1)], every)
            most = Annotated[list[Any], MaxLen(high)]
            parts += [complement(longer), union(none, most, complement(counted(high + 1)))]
    # A least count of zero and no greatest one refuse no list.
    return intersection(*(c.guard("array", part) for part in parts)) if parts else JSON


def _counted(parts: _Sets, count: int) -> Callable[[list[Any]], bool]:
    """Return the test of a list holding at least ``count`` elements in the one set given."""

    def counted(items: list[Any]) -> bool:
        (inner,) = parts()
        return sum(map(inner.is_valid, items)) >= count

    return counted


#: The keys an object group with no ``required`` requires.
_NO_KEYS: AbstractSet[str] = frozenset()


def _object(c: Compiler, s: dict[str, Any]) -> Validator[Any]:
    """Compile ``properties``, ``required`` and ``additionalProperties`` as one record.

    ``additionalProperties`` governs every key ``properties`` does not name (Attouche et al.
    2022, §3.5), a required one included, so a required key outside ``properties`` takes the
    additional schema. Absent, it admits any JSON value; ``false``, it refuses every undeclared
    key.
    """
    if "patternProperties" in s:
        return _object_by_pattern(c, s)
    props: dict[str, Any] = s.get("properties", {})
    required = set(s["required"]) if "required" in s else _NO_KEYS
    before = c.compiled
    others = s.get("additionalProperties", True)
    extra = c.compile(others)
    size = c.compiled - before
    record, largest = c.named(props, required)
    if not required <= props.keys():
        for key in sorted(required - props.keys()):
            record[_record_key(key, required=True)] = extra
    if extra is JSON or (others is not False and not c.holds_none([others])):
        record = {str: extra, **record} if size > largest else {**record, str: extra}
    return c.guard("object", _of_record(record, required))


#: ECMA-262's ``\d``, ``\w`` and ``\s`` as code point ranges: ASCII digits, ASCII word
#: characters, and ``WhiteSpace`` with ``LineTerminator``. Unicode's White_Space, which
#: valgebra's engine reads ``\s`` as, adds U+0085 and lacks U+FEFF.
_SHORTHANDS: Mapping[str, tuple[tuple[int, int], ...]] = {
    "d": ((0x30, 0x39),),
    "w": ((0x30, 0x39), (0x41, 0x5A), (0x5F, 0x5F), (0x61, 0x7A)),
    "s": (
        (0x09, 0x0D),
        (0x20, 0x20),
        (0xA0, 0xA0),
        (0x1680, 0x1680),
        (0x2000, 0x200A),
        (0x2028, 0x2029),
        (0x202F, 0x202F),
        (0x205F, 0x205F),
        (0x3000, 0x3000),
        (0xFEFF, 0xFEFF),
    ),
}
#: The last code point, and the scalar values: the code points a string valgebra's engine
#: reads can hold.
_LAST = 0x10FFFF
_SCALARS = ((0, 0xD7FF), (0xE000, _LAST))
#: UTF-16's lead and trail surrogates, which ``\uHHHH\uHHHH`` pairs into one code point.
_LEADS, _TRAILS = range(0xD800, 0xDC00), range(0xDC00, 0xE000)
#: ECMA-262's ``.``: every code point but its four line terminators.
_DOT = r"[^\x{A}\x{D}\x{2028}\x{2029}]"
#: The control escapes; inside a class ``\b`` is a backspace and ``\-`` a hyphen too.
#: The control escapes, and `\b`, a backspace where `_code` reads it: in a class, since outside
#: one `_token` reads it first, as a word boundary.
_CONTROL = {"f": 0x0C, "n": 0x0A, "r": 0x0D, "t": 0x09, "v": 0x0B, "b": 0x08}
#: What an escape makes literal under the ``u`` flag: ``SyntaxCharacter`` and ``/``.
_SYNTAX = frozenset("^$\\.*+?()[]{}|/")
#: The General_Category values ECMA-262 names, short, long and alias, which valgebra's
#: engine reads alike. A binary property or a Script value without ``sc=`` is refused
#: rather than read through the engine's looser matching.
_CATEGORIES = frozenset(
    {
        *("L", "Lu", "Ll", "Lt", "LC", "Lm", "Lo", "M", "Mn", "Mc", "Me", "N", "Nd", "Nl"),
        *("No", "P", "Pc", "Pd", "Ps", "Pe", "Pi", "Pf", "Po", "S", "Sm", "Sc", "Sk", "So"),
        *("Z", "Zs", "Zl", "Zp", "C", "Cc", "Cf", "Cs", "Co", "Cn", "Letter", "Cased_Letter"),
        *("Uppercase_Letter", "Lowercase_Letter", "Titlecase_Letter", "Modifier_Letter"),
        *("Other_Letter", "Mark", "Nonspacing_Mark", "Spacing_Mark", "Enclosing_Mark"),
        *("Number", "Decimal_Number", "Letter_Number", "Other_Number", "Punctuation"),
        *("Connector_Punctuation", "Dash_Punctuation", "Open_Punctuation"),
        *("Close_Punctuation", "Initial_Punctuation", "Final_Punctuation"),
        *("Other_Punctuation", "Symbol", "Math_Symbol", "Currency_Symbol", "Modifier_Symbol"),
        *("Other_Symbol", "Separator", "Space_Separator", "Line_Separator"),
        *("Paragraph_Separator", "Other", "Control", "Format", "Surrogate", "Private_Use"),
        *("Unassigned", "digit", "punct", "cntrl", "Combining_Mark"),
    }
)
_SCRIPT = re.compile(r"(?:Script|sc|Script_Extensions|scx)=[A-Z][a-z]+(?:_[A-Z][a-z]+)*")
_HEX = frozenset("0123456789abcdefABCDEF")
_QUANTIFIER = re.compile(r"\{([0-9]+)(,([0-9]*))?\}")
_GROUP = re.compile(r"\(\?(?::|=|!|<=|<!|<[A-Za-z_$][A-Za-z0-9_$]*>)")

#: A pattern atom: a code point, a set of code point ranges, or a property escape.
_Atom: TypeAlias = int | tuple[tuple[int, int], ...] | str


def _refuse(pattern: str, what: str) -> Unsupported:
    return Unsupported(f"pattern {pattern!r} holds {what}, which ECMA-262 refuses under `u`")


def _point(cp: int) -> str:
    return f"\\x{{{cp:X}}}"


def _ranges(ranges: tuple[tuple[int, int], ...]) -> str:
    return "".join(_point(a) if a == b else f"{_point(a)}-{_point(b)}" for a, b in ranges)


def _complement(ranges: tuple[tuple[int, int], ...]) -> tuple[tuple[int, int], ...]:
    """Return the scalar values outside ``ranges``, which are sorted and disjoint."""
    out: list[tuple[int, int]] = []
    for low, high in _SCALARS:
        at = low
        for a, b in ranges:
            if b < at or a > high:
                continue
            if a > at:
                out.append((at, a - 1))
            at = max(at, b + 1)
        if at <= high:
            out.append((at, high))
    return tuple(out)


def _hex(pattern: str, at: int, digits: int) -> int | None:
    text = pattern[at : at + digits]
    return int(text, 16) if len(text) == digits and set(text) <= _HEX else None


def _unicode_escape(pattern: str, i: int) -> tuple[int, int]:
    r"""Read ``\uHHHH``, a surrogate pair of two, or ``\u{H...}`` at ``i``."""
    if pattern.startswith("{", i + 2):
        close = pattern.find("}", i + 3)
        text = pattern[i + 3 : close] if close > 0 else ""
        if not text or not set(text) <= _HEX or int(text, 16) > _LAST:
            raise _refuse(pattern, r"a malformed \u{...} escape")
        return int(text, 16), close + 1
    lead = _hex(pattern, i + 2, 4)
    if lead is None:
        raise _refuse(pattern, r"a \u escape without four hex digits")
    trail = _hex(pattern, i + 8, 4) if pattern.startswith("\\u", i + 6) else None
    if lead in _LEADS and trail is not None and trail in _TRAILS:
        return 0x10000 + ((lead - _LEADS.start) << 10) + (trail - _TRAILS.start), i + 12
    return lead, i + 6


#: A property escape's letter, its braces and the name between them, read past the backslash.
_PROPERTY_NAME = re.compile(r"[pP]\{([^}]*)\}")


def _property(pattern: str, i: int) -> tuple[str, int]:
    r"""Read ``\p{...}`` or ``\P{...}`` at ``i``, refusing a name ECMA-262 does not define."""
    braced = _PROPERTY_NAME.match(pattern, i + 1)
    name = braced[1] if braced else ""
    end = braced.end() if braced else i + 2
    category = name.removeprefix("General_Category=").removeprefix("gc=")
    if category not in _CATEGORIES and not _SCRIPT.fullmatch(name):
        raise _refuse(pattern, f"the property escape {pattern[i:end]!r}")
    return pattern[i:end], end


def _escape(pattern: str, i: int) -> tuple[_Atom, int]:
    r"""Read the escape at ``i``: a code point, a set of ranges, or a property escape.

    Every escape ECMA-262 defines under ``u`` is read as it says. An escape of any other
    punctuation is read as the character, as Annex B and Python's ``re`` read it; any
    other letter or digit is refused, since the dialects read it apart: ``\A`` is an anchor
    to valgebra's engine and the letter ``A`` to Annex B.
    """
    if i + 1 >= len(pattern):
        raise _refuse(pattern, "a trailing backslash")
    nxt = pattern[i + 1]
    if nxt.lower() in _SHORTHANDS:
        ranges = _SHORTHANDS[nxt.lower()]
        return (_complement(ranges) if nxt.isupper() else ranges), i + 2
    if nxt in "pP":
        return _property(pattern, i)
    if nxt == "u":
        return _unicode_escape(pattern, i)
    if nxt in "123456789" or pattern.startswith("k<", i + 1):
        msg = f"pattern {pattern!r} holds a backreference, which valgebra's engine does not read"
        raise Unsupported(msg)
    code = _code(pattern, i)
    if code is None:
        raise _refuse(pattern, f"the escape \\{nxt}")
    return code


def _code(pattern: str, i: int) -> tuple[int, int] | None:
    """Return the code point a one-character escape at ``i`` spells and the index after it."""
    nxt, after = pattern[i + 1], pattern[i + 2 : i + 3]
    if nxt == "x" and (code := _hex(pattern, i + 2, 2)) is not None:
        return code, i + 4
    if nxt == "c" and after.isascii() and after.isalpha():
        return ord(after) % 32, i + 3
    if nxt == "0" and not after.isdigit():
        return 0, i + 2
    if nxt in _CONTROL:
        return _CONTROL[nxt], i + 2
    if nxt in _SYNTAX or not nxt.isalnum():
        return ord(nxt), i + 2
    return None


def ecma(pattern: str) -> str:
    r"""Rewrite an ECMA-262 pattern into valgebra's regex dialect, with ECMA-262's meaning.

    The pattern is read as ECMA-262 reads it under the ``u`` flag and written back with
    nothing valgebra's engine could read otherwise: every literal is a ``\x{...}`` code
    point, every class a list of code point ranges and General_Category or Script
    property escapes, ``\d``, ``\w``, ``\s`` and their complements the ASCII and ECMA-262
    ranges they denote there, ``.`` every code point but ECMA-262's four line terminators,
    and ``\b``, ``\B`` boundaries of its ASCII word characters. Annex B's literals, which
    every dialect reads as the character -- an escape of punctuation, a lone ``]`` or
    ``}``, a ``{`` that opens no count -- are read so. Every other construct ECMA-262
    refuses under ``u`` is refused: an escape it does not define, a quantifier with
    nothing to repeat, a group form other than ``(?:``, a lookaround or a named group, a
    class range with a class escape at an end. A construct valgebra's engine refuses -- a
    lookaround, a backreference -- is refused when the set is built.
    """
    out: list[str] = []
    repeatable = False
    depth = i = 0
    while i < len(pattern):
        # The pattern sits inside `(?:...)` in `_search`, so an unmatched `)` would close
        # that group and pair with a later `(`: `a)|(b` would read as `(.*a)|(b.*)`.
        depth += {"(": 1, ")": -1}.get(pattern[i], 0)
        if depth < 0:
            raise _refuse(pattern, "an unmatched )")
        part, i, repeatable = _token(pattern, i, repeatable=repeatable)
        out.append(part)
    if depth:
        raise _refuse(pattern, "an unclosed group")
    return "".join(out)


def _token(pattern: str, i: int, *, repeatable: bool) -> tuple[str, int, bool]:
    """Return the rewrite of the token at ``i``, the index after it, and whether it repeats."""
    ch = pattern[i]
    if ch == "\\":
        if pattern[i + 1 : i + 2] in ("b", "B"):
            return f"(?-u:\\{pattern[i + 1]})", i + 2, False
        atom, end = _escape(pattern, i)
        return _atom(atom), end, True
    if ch == "[":
        close = _class_end(pattern, i)
        return _class(pattern, i + 1, close), close + 1, True
    if ch in "*+?" or (ch == "{" and _QUANTIFIER.match(pattern, i)):
        if not repeatable:
            raise _refuse(pattern, "a quantifier with nothing to repeat")
        end = _quantifier_end(pattern, i)
        return pattern[i:end], end, False
    if ch == "{" and pattern.startswith(",", i + 1):
        raise _refuse(pattern, "a count with no lower bound")
    if ch in ".{}]":
        return (_DOT if ch == "." else _point(ord(ch))), i + 1, True
    if ch == "(" and pattern.startswith("?", i + 1):
        group = _GROUP.match(pattern, i)
        if group is None:
            raise _refuse(pattern, "a group form other than (?:, a lookaround or a name")
        return group[0], group.end(), False
    return ch, i + 1, ch not in "(|^$"


def _quantifier_end(pattern: str, i: int) -> int:
    """Return the index after the quantifier at ``i`` and its lazy ``?``."""
    count = _QUANTIFIER.match(pattern, i)
    if count is None:
        end = i + 1
    elif count[3] and int(count[1]) > int(count[3]):
        raise _refuse(pattern, f"the count {count[0]} out of order")
    else:
        end = count.end()
    return end + pattern.startswith("?", end)


def _atom(atom: _Atom) -> str:
    if isinstance(atom, int):
        return _point(atom)
    if isinstance(atom, str):
        return atom
    return f"[{_ranges(atom)}]"


def _class_end(pattern: str, start: int) -> int:
    """Return the index of the ``]`` that closes the class opened at ``start``.

    In ECMA-262 a ``]`` right after ``[`` or ``[^`` closes the class -- ``[]`` matches
    nothing and ``[^]`` anything -- and an escaped ``]`` does not close it.
    """
    # A `^` opening the class is read as any character the loop passes, which no `]` is.
    i = start + 1
    while i < len(pattern):
        if pattern[i] == "\\":
            i += 2
            continue
        if pattern[i] == "]":
            return i
        i += 1
    msg = f"pattern {pattern!r} has an unclosed class"
    raise Unsupported(msg)


def _class(pattern: str, start: int, close: int) -> str:
    """Rewrite the class between ``start`` and ``close`` as code point ranges.

    ECMA-262's grammar: an atom followed by ``-`` and another atom is a range; a ``-``
    first, last or right after a range is the character. A range with a class escape at
    an end is refused, as ECMA-262 refuses it under ``u``. A negated shorthand is its
    complement's ranges, so a class holding one, negated or not, is one class.
    """
    negated = pattern.startswith("^", start)
    i = start + negated
    if i == close:
        return "(?s:.)" if negated else r"[^\s\S]"
    ranges: list[tuple[int, int]] = []
    properties: list[str] = []
    while i < close:
        atom, i = _class_atom(pattern, i)
        if pattern[i] == "-" and i + 1 < close:
            high, i = _class_atom(pattern, i + 1)
            if not isinstance(atom, int) or not isinstance(high, int):
                raise _refuse(pattern, "a class range with a class escape at an end")
            if atom > high:
                raise _refuse(pattern, "a class range whose ends are out of order")
            ranges.append((atom, high))
        elif isinstance(atom, int):
            ranges.append((atom, atom))
        elif isinstance(atom, str):
            properties.append(atom)
        else:
            ranges += atom
    return f"[{'^' if negated else ''}{_ranges(tuple(ranges))}{''.join(properties)}]"


def _class_atom(pattern: str, i: int) -> tuple[_Atom, int]:
    if pattern[i] == "\\":
        return _escape(pattern, i)
    return ord(pattern[i]), i + 1


def _search(pattern: str, written: dict[str, set[str]] | None = None) -> Validator[Any]:
    """Return the strings ``pattern`` finds a match in, as ECMA-262's ``test`` does.

    valgebra's engine holds no lookaround, and two shapes of one are read as the sets they
    denote, of patterns it holds. Lookaheads ``^(?!A)(?=C)B`` opening a pattern hold where
    ``^B`` finds a match, no match of ``A`` starts the string and one of ``C`` does, so long
    as ``B`` alternates at no top level, where the lookaheads would bind its first branch
    alone. ``^((?!A).)*$`` holds the strings with no line terminator in which ``A`` occurs
    nowhere, so long as ``A`` matches no empty string and asserts no position, where it
    could match at the end, which the loop never tests. Any other lookaround is refused.

    A pattern with no lookaround is one text valgebra matches whole, recorded in ``written``
    under the schema's text; the parts a lookaround is read as are not the pattern, and a
    failure names the part.
    """
    if not isinstance(pattern, str):
        msg = f"pattern {pattern!r} is no string, as a JSON object's every key is"
        raise Unsupported(msg)
    try:
        if "(?=" not in pattern and "(?!" not in pattern:
            return _one_text(pattern, written)
        if (bodies := _tempered(pattern)) is not None:
            return intersection(
                _regex(f"{_DOT}*"),
                *(complement(_regex(f"(?s:.*)(?:{ecma(a)})(?s:.*)")) for a in bodies),
            )
        if (split := _lookaheads(pattern)) is not None:
            looks, rest = split
            return intersection(
                _regex(f"(?s:.*)(?:{ecma(rest)})(?s:.*)"),
                *(
                    _regex(f"(?:{ecma(a)})(?s:.*)")
                    if positive
                    else complement(_regex(f"(?:{ecma(a)})(?s:.*)"))
                    for positive, a in looks
                ),
            )
        return _one_text(pattern, written)
    except _OutsideDialectError as outside:
        refused = outside.__cause__
        msg = f"pattern {pattern!r} is outside valgebra's regex dialect: {refused}"
        raise Unsupported(msg) from refused


def _one_text(pattern: str, written: dict[str, set[str]] | None) -> Validator[Any]:
    """Return the strings ``pattern`` finds a match in, its text recorded in ``written``."""
    body = f"(?s:.*)(?:{_ecma(pattern)})(?s:.*)"
    if written is not None:
        written.setdefault(body, set()).add(pattern)
    return _regex(body)


@functools.lru_cache(maxsize=4096)
def _ecma(pattern: str) -> str:
    """Return `ecma` of ``pattern``, kept while it is among the last 4096 asked.

    `ecma` reads a pattern a token at a time in Python, and a document names one pattern at
    many keys: compiling every fourth schema of the corpus study once, in one process,
    translates 10,295 patterns, 773 of them distinct. A pattern refused is asked again, and
    refused again.
    """
    return ecma(pattern)


class _OutsideDialectError(Exception):
    """A text valgebra's engine refuses, its refusal the cause; `_search` names the pattern."""


@functools.lru_cache(maxsize=4096)
def _regex(body: str) -> Validator[Any]:
    """Return the strings ``body`` matches whole, kept while it is among the last 4096 asked.

    valgebra reads a pattern into its automaton at each build, as `_language` says, and a
    document names one pattern at many keys: compiling each schema of the corpus study once,
    in one process, builds 17,958 patterns, 2,369 of them distinct. A pattern refused is
    asked again, and refused again.
    """
    try:
        return Validator(Annotated[str, Regex(body)])
    except Exception as exc:
        raise _OutsideDialectError from exc


def _tokens(pattern: str) -> list[tuple[int, str]]:
    """Return where each token of ``pattern`` starts, and its rewrite, with its end last."""
    out: list[tuple[int, str]] = []
    i, repeatable = 0, False
    while i < len(pattern):
        part, end, repeatable = _token(pattern, i, repeatable=repeatable)
        out.append((i, part))
        i = end
    return [*out, (len(pattern), "")]


def _opens(part: str) -> bool:
    return part == "(" or _GROUP.fullmatch(part) is not None


def _group(tokens: list[tuple[int, str]], k: int) -> int:
    """Return the index of the token after the group token ``k`` opens, or 0 if none closes it."""
    depth = 0
    for j in range(k, len(tokens) - 1):
        part = tokens[j][1]
        depth += _opens(part) - (part == ")")
        if depth == 0:
            return j + 1
    return 0


def _lookaheads(pattern: str) -> tuple[list[tuple[bool, str]], str] | None:
    """Return the lookaheads opening ``^(?!A)(?=C)B``, and ``^B``.

    Each lookahead is whether it is positive and its body. None for any other pattern, or
    where ``B`` alternates at its top level.
    """
    tokens = _tokens(pattern)
    if tokens[0][1] != "^":
        return None
    looks: list[tuple[bool, str]] = []
    k = 1
    while tokens[k][1] in ("(?=", "(?!") and (end := _group(tokens, k)):
        looks.append((tokens[k][1] == "(?=", pattern[tokens[k + 1][0] : tokens[end - 1][0]]))
        k = end
    depth = 0
    for _, part in tokens[k:]:
        if part == "|" and depth == 0:
            return None
        depth += _opens(part) - (part == ")")
    return (looks, "^" + pattern[tokens[k][0] :]) if looks else None


#: What a token asserting a position is rewritten to: a lookahead body holding one may match
#: the empty string at one position and not at another.
_POSITIONS = frozenset({"^", "$", "(?-u:\\b)", "(?-u:\\B)"})


def _tempered(pattern: str) -> list[str] | None:
    """Return the bodies ``A`` of ``^((?!A).)*$``.

    None for any other pattern, or where an ``A`` matches the empty string or asserts a
    position.
    """
    tokens = _tokens(pattern)
    if [part for _, part in tokens[:2]] not in (["^", "("], ["^", "(?:"]):
        return None
    bodies: list[str] = []
    k = 2
    while tokens[k][1] == "(?!" and (end := _group(tokens, k)):
        inner = tokens[k + 1 : end - 1]
        if any(part in _POSITIONS for _, part in inner):
            return None
        bodies.append(pattern[tokens[k + 1][0] : tokens[end - 1][0]])
        k = end
    if not bodies or [part for _, part in tokens[k:]] != [_DOT, ")", "*", "$", ""]:
        return None
    if any(_regex(ecma(a)).is_valid("") for a in bodies):
        return None
    return bodies


#: How many patterns one object group splits its keys by where two may match one key: the cells
#: number two to this. Where no two may, they number one more than the patterns.
_CELLS_FROM = 4
#: A pattern that opens with the anchor and a run of characters meaning themselves, some behind
#: a backslash, and ends with the anchor right after it, or goes on with no bar but inside one
#: last group: the run opens every string it matches, less its last character under a quantifier.
_OPENING = re.compile(
    r"""\^((?:[\w @:/\#%&=~,;'"<>!-]|\\[./$-])+)"""
    r"""(?:(\$)|(?=([?*{]?))(?:[^|]*|\([^()\[\]\\]*\)\$?))"""
)


@functools.lru_cache(maxsize=4096)
def _opening(pattern: str) -> str:
    """Return a text opening every string ``pattern`` matches, as its own text shows it.

    It is empty where the text shows none, and ends in a line feed where the pattern matches
    that one string alone: no run `_OPENING` reads holds one, so it ends the string.
    """
    if (read := _OPENING.fullmatch(pattern)) is None:
        return ""
    text = read[1].replace("\\", "")
    if read[2]:
        return text + "\n"
    return text[:-1] if read[3] else text


class _Keyed(NamedTuple):
    """The keys the patterns of one value schema match, and what the values there are."""

    keys: Validator[Any]
    values: Validator[Any]
    schema: object
    openings: tuple[str, ...]

    def match(self, key: str) -> bool:
        """Return whether a pattern matches ``key``: none does where no opening opens it."""
        return f"{key}\n".startswith(self.openings) and self.keys.is_valid(key)


def _none_opens_another(openings: Iterable[str]) -> bool:
    """Return whether no key opens with two of ``openings``, none of them empty.

    Two strings that open with two texts differ where neither text opens the other, and among
    sorted texts one that opens another opens the next.
    """
    texts = sorted(openings)
    return all(texts) and not any(b.startswith(a) for a, b in itertools.pairwise(texts))


def _closed_keys(part: tuple[dict[str, Any], str]) -> list[str] | None:
    """Return what opens each key a closed object may hold, or None for an open one.

    A name opens itself alone, as a pattern of one string does (`_opening`).
    """
    schema, _ = part
    if schema.get("additionalProperties") is not False:
        return None
    named = [f"{name}\n" for name in schema.get("properties", ())]
    return named + [_opening(pattern) for pattern in schema.get("patternProperties", ())]


def _patterns(c: Compiler, s: dict[str, Any]) -> list[_Keyed]:
    """Return each value schema of ``patternProperties`` with the keys its patterns match.

    A key two patterns match takes both schemas, which are one where they are equal, so the
    patterns of equal schemas are one set of keys. The sets are told apart by their size, and by
    their hash where several are of one size: a hash reads the whole of a set once, and a
    comparison with each of the others the whole of it each time. The largest comes first
    (`Compiler.all_of`).
    """
    of_a_size: dict[int, list[tuple[str, Validator[Any], object]]] = {}
    for pattern, value in s["patternProperties"].items():
        before = c.compiled
        built = c.compile(value)
        of_a_size.setdefault(c.compiled - before, []).append((pattern, built, value))
    read: list[_Keyed] = []
    for size in sorted(of_a_size, reverse=True):
        if len(of_a_size[size]) == 1:
            alike = [([pattern], built, value) for pattern, built, value in of_a_size[size]]
        else:
            equal: dict[Validator[Any], tuple[list[str], Validator[Any], object]] = {}
            for pattern, built, value in of_a_size[size]:
                equal.setdefault(built, ([], built, value))[0].append(pattern)
            alike = list(equal.values())
        for named, built, value in alike:
            regexes = [_search(pattern, c.patterns) for pattern in named]
            keys = regexes[0] if len(regexes) == 1 else union(*regexes)
            read.append(_Keyed(keys, built, value, tuple(map(_opening, named))))
    return read


def _object_by_cells(
    c: Compiler, s: dict[str, Any], patterns: list[_Keyed], *, apart: bool
) -> Validator[Any]:
    """Compile an object group with ``patternProperties`` to one clause per cell of keys.

    A key takes the schema of every pattern it matches, a conjunction, and valgebra reads
    two clauses over one key as a disjunction. So the keys are split where the patterns
    part: one clause over the keys exactly these patterns match, keyed by their meet with
    the others' complements (Attouche et al. 2022, Def. 8), and no two clauses share a key.
    Where no key matches two patterns, ``apart``, a cell of two is empty, and the cell of one
    is the keys it matches: the cells number one more than the patterns, not two to them.
    """
    props: dict[str, Any] = s.get("properties", {})
    required = set(s.get("required", []))
    others = s.get("additionalProperties", True)
    extra = c.compile(others)
    record: dict[object, object] = {}

    def reading(key: str, named: list[object]) -> Validator[Any]:
        matched = [part.values for part in patterns if part.match(key)]
        return _body([*named, *matched]) if named or matched else extra

    for key, sub in props.items():
        record[_record_key(key, required=key in required)] = reading(key, [c.compile(sub)])
    for key in sorted(required - props.keys()):
        record[_record_key(key, required=True)] = reading(key, [])
    if apart:
        record |= {part.keys: part.values for part in patterns if not c.holds_none([part.schema])}
    no_other = c.holds_none([others])
    unmatched = [] if apart and no_other else [complement(part.keys) for part in patterns]
    for chosen in itertools.product((False,) if apart else (True, False), repeat=len(patterns)):
        taken = [part for take, part in zip(chosen, patterns, strict=True) if take]
        if c.holds_none([part.schema for part in taken]) if taken else no_other:
            continue
        # A pattern matches strings alone, and a complement holds every other kind's values too.
        keys: list[object] = [part.keys for part in taken] or [str]
        keys += [rest for take, rest in zip(chosen, unmatched, strict=True) if not take]
        record[_body(keys)] = _body([part.values for part in taken]) if taken else extra
    return c.guard("object", _of_record(record, required))


def _object_by_each(c: Compiler, s: dict[str, Any], patterns: list[_Keyed]) -> Validator[Any]:
    """Compile an object group with ``patternProperties`` to one record a value schema, met.

    The meet of two records is a conjunction at each key, as the keyword is at a key two
    patterns match, so a record splits the keys by one pattern alone, or by the patterns of
    one value schema together: the records are no more than the patterns, where the cells
    number two to that. One record more holds ``properties`` and gives
    ``additionalProperties`` to the keys no pattern matches (Attouche et al. 2022, §3.5). A
    walk reads a key once a record and once a cell, so `_object_by_cells` is the faster
    while the cells are few.
    """
    props: dict[str, Any] = s.get("properties", {})
    required = set(s.get("required", []))
    extra = c.compile(s.get("additionalProperties", True))
    record, _ = c.named(props, required)
    for key in sorted(required - props.keys()):
        matched = any(part.match(key) for part in patterns)
        record[_record_key(key, required=True)] = JSON if matched else extra
    unmatched = [complement(part.keys) for part in patterns]
    if extra == JSON:
        record[str] = JSON
    else:
        outside = intersection(*unmatched)
        record[complement(outside)] = JSON
        record[outside] = extra
    each_one: list[object] = [
        {part.keys: part.values, rest: JSON}
        for part, rest in zip(patterns, unmatched, strict=True)
        if part.values != JSON
    ]
    # The largest first (`Compiler._keywords`): the patterns come by size, and the record of the
    # named keys is most often the smallest.
    return c.guard("object", intersection(*each_one, record, *_carried(required)))


def _object_by_pattern(c: Compiler, s: dict[str, Any]) -> Validator[Any]:
    """Compile an object group with ``patternProperties``.

    A key takes the schema of every pattern it matches, and of ``properties`` if named
    there; ``additionalProperties`` governs only a key matched by neither. The patterns are
    clauses over the keys, in cells up to `_CELLS_FROM` of them, and a predicate in a schema
    past valgebra's limit.
    """
    if c.by_clauses:
        split = _patterns(c, s)
        apart = _none_opens_another(text for part in split for text in part.openings)
        if apart or len(split) <= _CELLS_FROM:
            return _object_by_cells(c, s, split, apart=apart)
        return _object_by_each(c, s, split)
    c.opaque.add("patternProperties")
    props, patterns = s.get("properties", {}), s["patternProperties"]
    admits = c.shared(
        _by_pattern,
        [s.get("additionalProperties", True), *props.values(), *patterns.values()],
        tuple(props),
        tuple(_search(p, c.patterns) for p in patterns),
    )
    keys = (has(_field(key)) for key in s.get("required", []))
    return c.guard("object", intersection(*keys, opaque(dict[str, Any], admits)))


def _by_pattern(
    parts: _Sets, names: tuple[str, ...], patterns: tuple[Validator[Any], ...]
) -> Callable[[dict[str, Any]], bool]:
    """Return the test of an object each of whose values is in the sets its key takes.

    The sets are the one for a key neither named nor matched, one a name, and one a pattern.
    """

    def admits(obj: dict[str, Any]) -> bool:
        extra, *subs = parts()
        props = {name: subs[at] for at, name in enumerate(names)}
        read = [(regex, subs[at]) for at, regex in enumerate(patterns, len(names))]
        for key, value in obj.items():
            matched = [sub for regex, sub in read if regex.is_valid(key)]
            if key in props:
                matched.append(props[key])
            if not all(sub.is_valid(value) for sub in matched or [extra]):
                return False
        return True

    return admits


#: What a property name's schema may hold and keep a clause: words, read over strings.
_NAMES = ANNOTATIONS | {"pattern", "minLength", "maxLength", "type"}
#: What a schema object that is one ``not`` and no more holds.
_NEGATION = ANNOTATIONS - {"format"} | {"not"}
#: What a schema object that is one reference and no more holds.
_REFERENCE = ANNOTATIONS - {"format"} | {"$ref"}


def _property_names(c: Compiler, s: dict[str, Any]) -> Validator[Any]:
    """Compile ``propertyNames``: every key of an object is a name its schema admits.

    A name is a string (draft 2020-12, section 10.3.2.4). A schema spelling its values out,
    `constants`, names finitely many keys, so an object of them is the closed record of those
    keys, each optional: keys as `properties` and `required` write them, which a relation
    reads key by key. A map keyed by the names' strings instead would hold a key that is a
    subclass of `str`, which no JSON text decodes to, and lose the relation to a record over
    it. Words are a clause over the strings they admit, so a key they do not admit is refused
    (Attouche et al. 2022, §3.5); any other schema is a predicate. A reference with annotations
    alone beside it is read as the schema it names.
    """
    schema = c.past_references(s["propertyNames"])
    if schema is False:
        # No string is a name, so the one object every name passes is the empty one.
        return c.guard("object", Validator({}))
    if schema is True:
        schema = {}
    keyed: dict[object, object] | None = None
    if (names := constants(schema)) is not None:
        keyed = _listed(names)
    elif isinstance(schema, dict) and set(schema) <= _NAMES:
        keyed = _words(c, schema) if schema.get("type") in (None, "string") else None
    if keyed is not None and not _asserts_a_format(c, schema) and c.by_clauses:
        return c.guard("object", Validator(keyed))
    c.opaque.add("propertyNames")
    admits = c.shared(_named, [s["propertyNames"]])
    unkeyed = Annotated[dict[str, Any], MaxLen(0)]
    return c.guard("object", union(unkeyed, opaque(dict[str, Any], admits)))


def _listed(names: list[Any]) -> dict[object, object]:
    """Return the closed record of the strings among ``names``, each key optional."""
    keys = sorted({name for name in names if isinstance(name, str)})
    return {f"{_field(key)}?": JSON for key in keys}


def _words(c: Compiler, schema: dict[str, Any]) -> dict[object, object]:
    """Return the map keyed by the strings a ``pattern`` and the two lengths admit."""
    parts: list[object] = [str]
    if "pattern" in schema:
        parts.append(_search(schema["pattern"], c.patterns))
    if schema.get("minLength") is not None:
        parts.append(Annotated[str, MinLen(_count(schema, "minLength"))])
    if schema.get("maxLength") is not None:
        parts.append(Annotated[str, MaxLen(_count(schema, "maxLength"))])
    return {intersection(*parts): JSON}


def _asserts_a_format(c: Compiler, schema: object) -> bool:
    """Return whether a ``format`` asserts in a schema `constants` reads, or in a branch of it.

    Such a ``format`` refuses some of the values listed, and is an annotation to `constants`.
    A schema of words has no branch, so it is the schema's own.
    """
    if not isinstance(schema, dict):
        return False
    if "format" in schema and c.asserts(schema["format"]):
        return True
    return any(
        _asserts_a_format(c, b) for b in (*schema.get("anyOf", ()), *schema.get("oneOf", ()))
    )


def _named(parts: _Sets) -> Callable[[dict[str, Any]], bool]:
    """Return the test of an object every key of which is in the one set given."""

    def admits(obj: dict[str, Any]) -> bool:
        (names,) = parts()
        return all(names.is_valid(k) for k in obj)

    return admits


#: The keywords a schema spells its values out with, beside annotations.
_SPELLED = frozenset({"const", "enum", "anyOf", "oneOf"})
#: The keywords a schema `constants` reads may hold: those, a ``type`` and annotations.
_CONSTANT_KEYS = ANNOTATIONS | _SPELLED | {"type"}


def constants(schema: object) -> list[Any] | None:
    """Return the JSON values ``schema`` admits where it spells them out, or ``None``.

    A schema of one ``const``, one ``enum``, or an ``anyOf`` or ``oneOf`` of such schemas,
    beside annotations alone, admits the values it lists, and ``oneOf`` those exactly one
    branch lists under JSON's equality; ``false`` admits none. A ``type`` beside them keeps
    the listed values of its kinds, the schema being the meet of the two: the spelling
    pydantic writes for a ``Literal``, ``{"type": "string", "enum": [...]}``. A finite set
    lies inside another exactly where each of its values does (Frisch et al. 2008, §4.1), so
    membership relates such a schema to any other, predicates included: every leaf answers a
    value's spellings alike, and the compiler's predicates answer from the value alone. A
    draft-04 ``const`` is an annotation, so the document `upgrade` returns is the one to read.
    """
    if not isinstance(schema, dict):
        return [] if schema is False else None
    keys = set(schema)
    spelled = keys & _SPELLED
    if len(spelled) != 1 or keys - _CONSTANT_KEYS:
        return None
    (key,) = spelled
    listed = schema[key]
    if key == "const":
        found: list[Any] | None = [listed]
    elif not isinstance(listed, list):
        return None
    elif key == "enum":
        found = list(listed)
    else:
        found = _in_branches([constants(b) for b in listed], exactly_one=key == "oneOf")
    if found is None or "type" not in schema:
        return found
    names = schema["type"]
    if isinstance(names, str) and names in KINDS:
        kind = KINDS[names]
        return [value for value in found if kind.is_valid(value)]
    if not isinstance(names, list):
        return None
    if not names or not all(isinstance(name, str) and name in KINDS for name in names):
        return None
    return [value for value in found if any(KINDS[name].is_valid(value) for name in names)]


def _in_branches(branches: list[list[Any] | None], *, exactly_one: bool) -> list[Any] | None:
    """Return the values some branch lists, or exactly one does, under JSON's equality."""
    if any(values is None for values in branches):
        return None
    distinct = [{json_key(v): v for v in values or []} for values in branches]
    if not exactly_one:
        return list({k: v for values in distinct for k, v in values.items()}.values())
    held = Counter(k for values in distinct for k in values)
    return [v for values in distinct for k, v in values.items() if held[k] == 1]


#: The types whose values Python compares as JSON Schema does, one beside another: a boolean
#: equals a number in Python, and a list and a dict have no hash.
_PLAIN = frozenset({str, int, float, type(None)})


def json_key(value: Any) -> object:
    """Return a hashable key under which two JSON values are equal iff JSON Schema says so.

    Numbers compare by exact value (``1`` equals ``1.0``) and never equal a boolean; arrays
    compare in order and objects as sets of key-value pairs. A text, a number and a null are
    their own keys: Python compares an int and a float by their exact values, and hashes equal
    ones alike.
    """
    if type(value) in _PLAIN:
        return value
    if isinstance(value, bool):
        return ("boolean", value)
    if isinstance(value, (str, int, float)):
        return value
    if isinstance(value, list):
        return ("array", tuple(map(json_key, value)))
    if isinstance(value, dict):
        # Each value is its own key where all are plain.
        plain = _PLAIN.issuperset(map(type, value.values()))
        pairs = value.items() if plain else [(k, json_key(v)) for k, v in value.items()]
        return ("object", frozenset(pairs))
    return ("other", id(value))


#: A value of each kind a ``type`` names, the one a list is known to repeat.
_OF_A_KIND: Mapping[str, object] = {
    "null": None,
    "boolean": False,
    "number": 0,
    "integer": 0,
    "string": "",
    "array": [],
    "object": {},
}


def _unique_items(c: Compiler, s: dict[str, Any]) -> Validator[Any]:
    if not s["uniqueItems"]:
        return JSON
    c.opaque.add("uniqueItems")
    return c.guard("array", *_distinct_but(_repeating(c, s)))


@functools.lru_cache(maxsize=4096)
def _distinct_but(repeating: Validator[Any]) -> tuple[Validator[Any], Validator[Any]]:
    """Return the lists repeating no item, less ``repeating``, and with any value but a list.

    The two are kept by ``repeating``, which is one set for each combination of types and one
    for each first value of an ``enum``, so a compile after the first builds no set for the
    keyword. A list of one item or none is read with no callback.
    """
    distinct = union(Annotated[list[Any], MaxLen(1)], opaque(list[Any], _unique))
    outside = complement(repeating)
    guarded = intersection(guard(FAMILIES["array"][1], distinct), outside)
    return intersection(distinct, outside), guarded


def _repeating(c: Compiler, s: dict[str, Any]) -> Validator[Any]:
    """Return lists known to hold one value twice, of the values ``items`` beside them admits.

    A set of lists is refuted to lie inside ``uniqueItems`` by a list it holds that repeats an
    item, and the predicate names none: leaving these out of the set is what names them, and
    changes no member. An ``enum`` repeats a value it lists, a ``type`` one value of each kind
    it names, and any other ``items`` one of every kind. A list of a kind ``items`` refuses is
    outside the schema without this, and each one left out is a part of the set that every
    relation reads, and every ``oneOf`` around it.
    """
    items = None if "prefixItems" in s else c.past_references(s.get("items"))
    if isinstance(items, dict):
        # Read here before `compile` reaches it.
        _checked(items)
        if items.get("enum"):
            return _twice(items["enum"][0])
        if (named := items.get("type")) is not None:
            return _twice_each(frozenset([named] if isinstance(named, str) else named))
    return _twice_each(frozenset(_OF_A_KIND))


@functools.cache
def _twice_each(types: frozenset[str]) -> Validator[Any]:
    """Return the list holding twice the value `_OF_A_KIND` names, for each of ``types``."""
    return union(*(_twice(value) for name, value in _OF_A_KIND.items() if name in types))


def _twice(value: object) -> Validator[Any]:
    return fixed([_constant(value)] * 2)


#: The longest list whose items are compared one by one before their keys are built.
_COMPARED = 24


def _unique(items: list[Any]) -> bool:
    """Return whether no two items are equal as JSON values.

    One callable serves every schema, so valgebra relates the keyword to itself.

    Two items equal as JSON values are equal in Python too, which equates a boolean and a number
    beside them, so a list no two of whose items Python equates repeats none. Each item's key
    (`json_key`) costs a walk of the item, where most pairs part at their first difference: the
    pairs are compared while they are few, and the keys settle a longer list, a list Python
    finds an equal pair in, and one holding a value that refuses to be compared.
    """
    if _PLAIN.issuperset(map(type, items)):
        return len(set(items)) == len(items)
    if _LEAVES.issuperset(map(type, items)):
        # A boolean equals a number in Python and none in JSON, so it alone is set apart.
        return len({(item,) if type(item) is bool else item for item in items}) == len(items)
    if len(items) <= _COMPARED:
        with contextlib.suppress(Exception):
            # Each item stands first where `index` finds it, if none before it is equal.
            firsts = [*map(items.index, items)]
            if firsts == [*range(len(items))]:
                return True
            # Two items equal in Python are one JSON value but for a boolean inside one.
            at = next(at for at, first in enumerate(firsts) if at != first)
            if json_key(items[at]) == json_key(items[firsts[at]]):
                return False
    return len(set(map(json_key, items))) == len(items)


def _min_properties(c: Compiler, s: dict[str, Any]) -> Validator[Any]:
    return c.guard("object", Annotated[dict[str, Any], MinLen(_count(s, "minProperties"))])


def _max_properties(c: Compiler, s: dict[str, Any]) -> Validator[Any]:
    return c.guard("object", Annotated[dict[str, Any], MaxLen(_count(s, "maxProperties"))])


def _dependent(c: Compiler, s: dict[str, Any]) -> Validator[Any]:
    """Compile ``dependentRequired``, ``dependentSchemas`` and ``dependencies`` together.

    ``dependencies`` is the keyword of drafts up to 07 that draft 2019-09 split into the two
    others, an array of names or a subschema under each key, asserted where the object holds
    the key (Attouche et al. 2022, §3.5). Draft 2020-12's meta-schema still defines it, "in
    order to prevent incompatible extensions", and names the two it was split into, so it
    asserts here what they do.
    """
    rules = [
        *(
            implies(has(_field(key)), intersection(*(has(_field(d)) for d in names)))
            for _, key, names in _dependent_names_of(s)
            if names
        ),
        *(implies(has(_field(key)), c.compile(sub)) for _, key, sub in _dependent_schemas_of(s)),
    ]
    return c.guard("object", intersection(OBJECT, *rules))


def _all_of(c: Compiler, s: dict[str, Any]) -> Validator[Any]:
    built = intersection(*c.all_of(s["allOf"]))
    return nothing if _complementary(c, s["allOf"]) else built


def _any_of(c: Compiler, s: dict[str, Any]) -> Validator[Any]:
    built = union(*(c.compile(sub) for sub in s["anyOf"]))
    return JSON if _complementary(c, s["anyOf"]) else built


def _complementary(c: Compiler, branches: list[object]) -> bool:
    """Return whether one branch is the ``not`` of another: their union is every value.

    One schema object has one meaning wherever one base URI surrounds it, so the two are a set
    and its complement, and their union and meet are every value and none, a fact about the two
    subschemas and not about what they hold. valgebra folds neither past a predicate, since a
    predicate may answer two calls apart. Each one this module writes answers from the value
    alone. A registered keyword's is the caller's, so a schema read with one is left to valgebra.
    """
    if c.keywords:
        return False
    negated = [
        sub["not"]
        for sub in branches
        if isinstance(sub, dict) and "not" in sub and set(sub) <= _NEGATION
    ]
    if not negated:
        return False
    held = {json_key(sub) for sub in branches}
    return any(json_key(sub) in held for sub in negated)


def _one_of(c: Compiler, s: dict[str, Any]) -> Validator[Any]:
    """Return the values in exactly one branch."""
    if c.by_predicate:
        return _one_of_by_count(c, s["oneOf"])
    branches = s["oneOf"]
    compiled = [c.compile_with_body(sub) for sub in branches]
    wholes = [whole for whole, _ in compiled]
    if len(branches) == 1:
        return wholes[0]
    if _plainly_apart(branches):
        return union(*wholes)
    told = [c.outline(sub, c.base) for sub in branches]
    if len(branches) > _FEW and c.apart(told):
        return union(*wholes)
    if c.share_no_key(told):
        # Each branch less every other is each less `{}`, and the branches are written once.
        return intersection(union(*wholes), _SOME_KEY)
    return exactly_one(
        *wholes,
        complemented=[body for _, body in compiled],
        asked=c.asked,
        known=lambda i, j: c.meeting(told[i], told[j]),
    )


#: Every value but the object of no key.
_SOME_KEY = complement(_constant({}))

#: At most this many branches are told apart a pair at a time: `Compiler.apart` reads a key of
#: every branch before it compares one.
_FEW = 3


def _plainly_apart(branches: list[object]) -> bool:
    """Return whether each branch names one kind of its own, or lists values no other does."""
    named: list[str] = []
    listed: list[frozenset[object]] = []
    for branch in branches:
        if not isinstance(branch, dict):
            return False
        name, values = branch.get("type"), _spelled_out(branch)
        if isinstance(name, str):
            named.append("number" if name == "integer" else name)
        elif values is None:
            return False
        if values is not None:
            listed.append(frozenset(map(json_key, values)))
    count = len(branches)
    return len(set(named)) == count or (len(listed) == count and _disjoint(listed))


def _one_of_by_count(c: Compiler, branches: list[object]) -> Validator[Any]:
    """Return the values in some branch that no second branch holds, counted at membership.

    "Exactly one" of two branches is their exclusive or, which no formula spells writing each
    branch once, so the exact union of differences writes each branch once per branch; this
    spelling writes each once and counts the branches that hold a value.
    """
    c.opaque.add("oneOf")
    one, sets = c.shared_beside(_in_one_at_most, branches)
    return intersection(union(*sets), opaque(object, one))


def _in_one_at_most(parts: _Sets) -> Callable[[Any], bool]:
    """Return the test of a value in no two of the sets given."""
    return lambda value: sum(part.is_valid(value) for part in parts()) <= 1


def _not(c: Compiler, s: dict[str, Any]) -> Validator[Any]:
    return intersection(JSON, complement(c.compile_body(s["not"])))


def _if(c: Compiler, s: dict[str, Any]) -> Validator[Any]:
    """Return ``(if & then) | (~if & else)`` (Attouche et al. 2022, §3.5).

    ``then`` and ``else`` with no ``if`` assert nothing.
    """
    if "if" not in s:
        return JSON
    condition, body = c.compile_with_body(s["if"])
    then, otherwise = c.compile(s.get("then", True)), c.compile(s.get("else", True))
    return implies(condition, then, otherwise, complemented=body)


def _ref(c: Compiler, s: dict[str, Any]) -> Validator[Any]:
    return c.ref(s["$ref"])


def _dynamic_ref(c: Compiler, s: dict[str, Any]) -> Validator[Any]:
    """Return the set a ``$dynamicRef`` names.

    It resolves as ``$ref`` does, and reads the dynamic scope only where that target sets a
    ``$dynamicAnchor`` of the fragment's name: then it names the outermost schema object of
    the scope that sets one (draft 2020-12, section 8.2.3.2). Where at most one schema
    object of every document sets that name, the two are one, and the reference is a
    ``$ref``.
    """
    return c.ref(s["$dynamicRef"], dynamic=True)


def _unevaluated_properties(c: Compiler, s: dict[str, Any]) -> Validator[Any]:
    """Return the objects whose keys no keyword or holding subschema evaluates are in a set.

    On each case of what the schema evaluates (`Compiler.evaluations`), those keys are the
    ones ``properties`` and ``patternProperties`` would leave to ``additionalProperties``
    if they named the keys evaluated there: so each case reads as that object group, the
    keyword pushed into it (Attouche et al. 2026, §6.6).
    """
    rest = s["unevaluatedProperties"]
    shapes = [
        intersection(*conds)
        if done.every_key
        else intersection(
            *conds,
            c.compile(
                {
                    "properties": dict.fromkeys(done.names, True),
                    "patternProperties": dict.fromkeys(done.patterns, True),
                    "additionalProperties": rest,
                }
            ),
        )
        for conds, done in c.evaluations(s)
    ]
    return c.guard("object", union(*shapes))


def _unevaluated_items(c: Compiler, s: dict[str, Any]) -> Validator[Any]:
    """Return the arrays whose items no keyword or holding subschema evaluates are in a set.

    On each case, those are the items past the evaluated prefix that are in no ``contains``
    set evaluated there, so each item past it is in the set or in one of those, the keyword
    pushed into the case (Attouche et al. 2026, §6.6).
    """
    rest = c.compile(s["unevaluatedItems"])
    shapes: list[Validator[Any]] = []
    for conds, done in c.evaluations(s):
        if done.every_item:
            shapes.append(intersection(*conds))
            continue
        prefix = [JSON] * done.prefix
        tail = union(rest, *done.contained)
        lists: list[object] = [fixed(prefix[:n]) for n in range(len(prefix))]
        lists.append(Validator([*prefix, tail, ...]))
        shapes.append(intersection(*conds, union(*lists)))
    return c.guard("array", union(*shapes))


def _schema_id(_c: Compiler, s: dict[str, Any]) -> Validator[Any]:
    del s
    msg = "keyword '$id' starts a resource that declares another dialect"
    raise Unsupported(msg)


def _is_number(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _is_schema(value: object) -> bool:
    return isinstance(value, (dict, bool))


def _are_schemas(value: object) -> bool:
    return isinstance(value, list) and len(value) > 0 and _each_is_schema(value)


def _each_is_schema(values: Collection[object]) -> bool:
    """Return whether each of ``values`` is a schema, their types read as one set where they can."""
    return set(map(type, values)) <= _SCHEMA_TYPES or all(map(_is_schema, values))


#: The types a document decodes a schema to.
_SCHEMA_TYPES = frozenset({dict, bool})


def _are_names(value: object) -> bool:
    return isinstance(value, list) and all(isinstance(v, str) for v in value)


def _is_type(value: object) -> bool:
    if isinstance(value, str):
        return value in KINDS
    return (
        isinstance(value, list)
        and len(value) > 0
        and all(isinstance(v, str) and v in KINDS for v in value)
        and len(set(value)) == len(value)
    )


class _RecursiveAnchor(str):
    """The name `upgrade` gives draft 2019-09's ``$recursiveAnchor``: the empty one.

    No draft 2020-12 anchor may spell it, and no JSON text parses to this type, so the shape
    check admits it where `upgrade` wrote it alone, and it meets no anchor of a document.
    """

    __slots__ = ()


def _is_anchor(value: object) -> bool:
    """Return whether ``value`` is a name draft 2020-12's ``$anchor`` may spell."""
    return isinstance(value, str) and _ANCHOR.fullmatch(value) is not None


#: What each keyword's value must be for the draft 2020-12 meta-schema to admit it. A count
#: is checked where it is read (`_count`), a subschema where it is compiled.
_SHAPES: Mapping[str, Callable[[object], bool]] = {
    "type": _is_type,
    "enum": lambda v: isinstance(v, list),
    "required": lambda v: _are_names(v) and len(set(v)) == len(v),  # ty: ignore[invalid-argument-type]
    "multipleOf": lambda v: _is_number(v) and v > 0,  # ty: ignore[unsupported-operator]
    "minimum": _is_number,
    "maximum": _is_number,
    "exclusiveMinimum": _is_number,
    "exclusiveMaximum": _is_number,
    "pattern": lambda v: isinstance(v, str),
    "$ref": lambda v: isinstance(v, str),
    "$dynamicRef": lambda v: isinstance(v, str),
    "$dynamicAnchor": lambda v: isinstance(v, _RecursiveAnchor) or _is_anchor(v),
    "$anchor": _is_anchor,
    "uniqueItems": lambda v: isinstance(v, bool),
    "items": _is_schema,
    "contains": _is_schema,
    "not": _is_schema,
    "if": _is_schema,
    "then": _is_schema,
    "else": _is_schema,
    "additionalProperties": _is_schema,
    "propertyNames": _is_schema,
    "prefixItems": _are_schemas,
    "allOf": _are_schemas,
    "anyOf": _are_schemas,
    "oneOf": _are_schemas,
    "properties": lambda v: isinstance(v, dict) and _each_is_schema(v.values()),
    "patternProperties": lambda v: isinstance(v, dict) and _each_is_schema(v.values()),
    "dependentSchemas": lambda v: isinstance(v, dict) and _each_is_schema(v.values()),
    "dependentRequired": lambda v: isinstance(v, dict) and all(_are_names(s) for s in v.values()),
    "dependencies": lambda v: (
        isinstance(v, dict) and all(_is_schema(s) or _are_names(s) for s in v.values())
    ),
}

#: An array index in a JSON pointer, as RFC 6901 writes one: no sign, no leading zero.
_INDEX = re.compile(r"0|[1-9][0-9]*", re.ASCII)
#: A plain-name fragment, as draft 2020-12's meta-schema writes ``$anchor``.
_ANCHOR = re.compile(r"[A-Za-z_][-A-Za-z0-9._]*", re.ASCII)


def _checked(schema: dict[str, Any]) -> list[str]:
    """Return what reads each keyword of ``schema``, or refuse one holding what no schema may.

    A keyword is read by its group, named once, and one outside the vocabularies by itself; an
    annotation is read by nothing. Every keyword is checked before any is compiled: a group's
    handler reads its siblings, and `{"additionalProperties": {}, "properties": true}` would
    reach `properties` first through it. Any reading of a refused value would be invented:
    `{"required": "ab"}` read as the keys `a` and `b`.
    """
    read: list[str] = []
    for keyword, value in schema.items():
        if (known := _KEYWORDS.get(keyword)) is None:
            read.append(keyword)
            continue
        shape, group = known
        if shape is not None and not shape(value):
            msg = f"keyword {keyword!r} holds {value!r:.60}, as no schema may"
            raise Unsupported(msg)
        if group is not None and group not in read:
            read.append(group)
    return read


#: The keywords a failure is read through and not named by: an applicator whose subschemas
#: the walk enters, and a keyword that only alters another.
_ENTERED = frozenset(
    {"allOf", "$ref", "if", "then", "else", "dependentSchemas", "minContains", "maxContains"}
)

#: The keywords whose subschemas evaluate an object's fields or an array's items, which
#: ``unevaluatedProperties`` and ``unevaluatedItems`` leave out (draft 2020-12, section 11).
_EVALUATING = (
    *("properties", "patternProperties", "additionalProperties", "prefixItems", "items"),
    *("contains", "minContains", "maxContains", "allOf", "anyOf", "oneOf", "$ref"),
    *("$dynamicRef", "if", "then", "else", "dependentSchemas", "dependencies"),
)

#: The keywords a keyword depends on, beside which it is compiled to be named.
_BESIDE: Mapping[str, tuple[str, ...]] = {
    "items": ("prefixItems",),
    "contains": ("minContains", "maxContains"),
    "additionalProperties": ("properties", "patternProperties"),
    "unevaluatedProperties": _EVALUATING,
    "unevaluatedItems": _EVALUATING,
}

#: The order an object's failing keywords are named in: the ones pinning a kind, the ones
#: asserting on the value, and the ones reading its items or fields.
_ASSERTED = 3
_RANK: Mapping[str, int] = {
    "type": 0,
    "const": 1,
    "enum": 2,
    "properties": 4,
    "patternProperties": 4,
    "additionalProperties": 4,
    "unevaluatedProperties": 4,
    "prefixItems": 4,
    "items": 4,
    "unevaluatedItems": 4,
}


def _escaped(token: str) -> str:
    """Return a JSON pointer's reference token for ``token`` (RFC 6901, section 3)."""
    return token.replace("~", "~0").replace("/", "~1")


#: Keywords draft 2020-12 couples: each group compiles once, from all its members.
_GROUPS: Mapping[str, str] = {
    "maximum": "minimum",
    "exclusiveMinimum": "minimum",
    "exclusiveMaximum": "minimum",
    "prefixItems": "items",
    "minContains": "contains",
    "maxContains": "contains",
    "required": "properties",
    "additionalProperties": "properties",
    "patternProperties": "properties",
    "then": "if",
    "else": "if",
    "dependentSchemas": "dependentRequired",
    "dependencies": "dependentRequired",
}

_HANDLERS: dict[str, Callable[[Compiler, dict[str, Any]], Validator[Any]]] = {
    "type": _type,
    "enum": _enum,
    "const": _const,
    "minimum": _bounds,
    "multipleOf": _multiple_of,
    "minLength": _min_length,
    "maxLength": _max_length,
    "pattern": _pattern,
    "items": _items,
    "minItems": _min_items,
    "maxItems": _max_items,
    "contains": _contains,
    "properties": _object,
    "propertyNames": _property_names,
    "uniqueItems": _unique_items,
    "minProperties": _min_properties,
    "maxProperties": _max_properties,
    "dependentRequired": _dependent,
    "allOf": _all_of,
    "anyOf": _any_of,
    "oneOf": _one_of,
    "not": _not,
    "if": _if,
    "$ref": _ref,
    "$dynamicRef": _dynamic_ref,
    "unevaluatedProperties": _unevaluated_properties,
    "unevaluatedItems": _unevaluated_items,
    "$id": _schema_id,
}

#: The group `Compiler._keywords` compiles each keyword in, the keyword a handler is
#: registered by, or None for one it reads as asserting nothing: an annotation, and an anchor,
#: which names its schema object. Any other keyword is outside them.
_READS: Mapping[str, str | None] = {
    **{keyword: keyword for keyword in _HANDLERS},
    **_GROUPS,
    **dict.fromkeys(("$anchor", "$dynamicAnchor", *ANNOTATIONS)),
}
#: The shape each keyword's value has, or None for any, and its group, one lookup for the two.
_KEYWORDS: Mapping[str, tuple[Callable[[object], bool] | None, str | None]] = {
    keyword: (_SHAPES.get(keyword), _READS.get(keyword, keyword)) for keyword in (*_SHAPES, *_READS)
}


def finite(schema: object, root: object = None, depth: int = 0) -> list[Any] | None:
    """Return every JSON value ``schema`` admits when it lists them, else None.

    A schema with ``enum`` or ``const``, a ``boolean`` or ``null`` type, or an ``allOf``
    holding one of these admits only the values listed there, filtered by the rest of the
    schema. Each integral number is listed in both spellings, ``1`` and ``1.0``, which are
    one JSON number and two Python values, and a zero also as ``-0.0``: membership compares
    a float by value, so ``-0.0`` lies wherever ``0.0`` does, and a predicate written in
    Python can still tell the two apart. The list is what lets a cell inside such a schema
    be decided by checking each value rather than by asking about the cell's set.

    A listed array or object is not enumerated: each number inside it has its spellings
    too, and a list missing one of the combinations would let a cell holding it be called
    empty. Such a schema returns None and its cells are left to valgebra, as does an
    ``allOf`` nested past valgebra's depth limit, which no compiled schema holds.
    """
    if not isinstance(schema, dict):
        return [] if schema is False else None
    # Counted from 0, the object at `MAX_SCHEMA_DEPTH` is the first past the depth
    # `Compiler._compile_object` takes, so no compiled schema holds it.
    if depth >= MAX_SCHEMA_DEPTH:
        return None
    if "enum" in schema:
        listed = list(schema["enum"])
    elif "const" in schema:
        listed = [schema["const"]]
    elif schema.get("type") == "boolean":
        listed = [True, False]
    elif schema.get("type") == "null":
        listed = [None]
    else:
        subs = [finite(sub, root, depth + 1) for sub in schema.get("allOf", [])]
        known = [s for s in subs if s is not None]
        if not known:
            return None
        listed = known[0]
    if any(isinstance(value, (list, dict)) for value in listed):
        return None
    spelled = [v for value in listed for v in _spelled(value)]
    compiled = Compiler(root if root is not None else schema).compile(schema)
    out: list[Any] = []
    for value in spelled:
        if compiled.is_valid(value) and not any(_same(value, v) for v in out):
            out.append(value)
    return out


def _spelled(value: object) -> list[Any]:
    """Return the Python values membership can admit for one listed JSON value.

    NaN is none: `json.loads` builds one only from the token ``NaN``, and no schema admits it.
    An infinity is `json.loads`'s reading of a number past the float range, such as ``1e400``,
    and its one spelling.
    """
    if isinstance(value, float) and not math.isfinite(value):
        return [] if math.isnan(value) else [value]
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return [value]
    # A zero is each of its spellings and -0.0, whichever of them was listed.
    return [*spellings(abs(value)), -0.0] if value == 0 else spellings(value)


@dataclass(frozen=True, slots=True)
class Interval:
    """A numeric schema that is a range and nothing more: its kind, bounds and step.

    A missing bound is None. A bound is the exact value of the number ``json.loads``
    returned, which is what membership compares against: ``1e23`` is the double
    99999999999999991611392, not 10**23, and ``0.1`` is the double nearest one tenth. A
    reading of the decimal written would prove inclusions membership refutes, at the
    integers between the two. ``step`` is an integral
    ``multipleOf``: the range then holds only the multiples of it, which are integers
    whatever ``type`` says.
    """

    integer: bool
    low: Fraction | None = None
    low_open: bool = False
    high: Fraction | None = None
    high_open: bool = False
    step: int | None = None


_RANGE_KEYS = frozenset(
    {"type", "minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum", "multipleOf"}
)


def interval(schema: object) -> Interval | None:
    """Return the range a schema denotes when it is ``type``, bounds and a step alone.

    A fractional ``multipleOf`` is not a step: it is opaque (`_multiple_of`), so a schema
    carrying one is not a range. Nor is one with a non-finite bound, which ``json.loads``
    returns for ``1e400``: no exact rational denotes it.
    """
    # A tuple, not a set: `type` may be a list, which a set lookup would try to hash.
    if not isinstance(schema, dict) or schema.get("type") not in ("integer", "number"):
        return None
    if set(schema) - _RANGE_KEYS - ANNOTATIONS:
        return None
    bounds = [schema.get(k) for k in _RANGE_KEYS - {"type"}]
    if any(
        b is not None and (isinstance(b, bool) or not isinstance(b, (int, float))) for b in bounds
    ):
        return None
    if any(isinstance(b, float) and not math.isfinite(b) for b in bounds):
        return None
    step = schema.get("multipleOf")
    if step is not None and (step <= 0 or not (isinstance(step, int) or step.is_integer())):
        return None
    low = high = None
    low_open = high_open = False
    # The closed bound is read first, so one equal to it is the open one, the tighter.
    for key, is_open in (("minimum", False), ("exclusiveMinimum", True)):
        if key in schema:
            value = Fraction(schema[key])
            if low is None or value >= low:
                low, low_open = value, is_open
    for key, is_open in (("maximum", False), ("exclusiveMaximum", True)):
        if key in schema:
            value = Fraction(schema[key])
            if high is None or value <= high:
                high, high_open = value, is_open
    return Interval(
        schema["type"] == "integer",
        low,
        low_open,
        high,
        high_open,
        None if step is None else int(step),
    )


@dataclass(frozen=True, slots=True)
class Length:
    """A sized schema that is a length range and nothing more: its kind and its bounds.

    ``least`` and ``most`` count what the kind's length keywords count: a string's code
    points, an array's elements and an object's properties. A missing upper bound is None.
    """

    kind: str
    least: int = 0
    most: int | None = None


#: The kinds a length bounds, and the two keywords each reads its bounds from.
_LENGTH_KEYS: Mapping[str, tuple[str, str]] = {
    "string": ("minLength", "maxLength"),
    "array": ("minItems", "maxItems"),
    "object": ("minProperties", "maxProperties"),
}


def length(schema: object) -> Length | None:
    """Return the length range a schema denotes when it is ``type`` and its length bounds alone.

    The reader beside `interval`: ``{"type": "string", "minLength": 2, "maxLength": 5}`` is a
    `Length` of strings from two to five code points, and an array's ``minItems`` and
    ``maxItems`` and an object's ``minProperties`` and ``maxProperties`` read alike. A count
    is read as the compiler reads it, ``2.0`` as the integer 2. A schema holding any other
    assertion, a ``type`` list, or a count no non-negative integer is, is no length range.
    """
    if not isinstance(schema, dict) or schema.get("type") not in ("string", "array", "object"):
        return None
    kind = schema["type"]
    low_key, high_key = _LENGTH_KEYS[kind]
    if set(schema) - {"type", low_key, high_key} - ANNOTATIONS:
        return None
    try:
        least = _count(schema, low_key) if low_key in schema else 0
        most = _count(schema, high_key) if high_key in schema else None
    except Unsupported:
        return None
    return Length(kind, least, most)


#: Each kind as a reader of JSON Schema names it.
_KIND_WORDS: Mapping[str, str] = {
    "string": "a string",
    "integer": "an integer",
    "number": "a number",
    "boolean": "a boolean",
    "object": "an object",
    "array": "an array",
    "null": "null",
}


def admitted(schema: object) -> list[str] | None:
    """Return what ``schema`` admits, one phrase for each value or branch, or ``None``.

    The words compose the four readers: each value `constants` reads as its JSON text, each
    branch of `branches` as its own phrases, a number `interval` reads as its kind and range,
    ``an integer from 1 to 5`` or ``a number greater than 0, a multiple of 2``, and a string or
    an array `length` reads as its kind and length, with a string's ``pattern`` after it, ``a
    string of 1 to 300 characters matching ^[a-z]+$``. An object, or a kind with nothing
    beside it, is its kind: a record's fields are worded where one of them fails, and an
    array's items where an item does. Any other schema, a reference among them, is ``None``:
    `Compiler.at` gives the object a failing keyword sits in, its references followed. How the
    phrases are joined, ``"mug", "bottle" or "box"`` or ``one of "mug", "bottle", "box"``, is
    the caller's. A ``format`` asserts only where a compiler is asked to read it so, which a
    schema alone does not say, so a schema holding one is ``None`` too.
    """
    if isinstance(schema, dict) and "format" in schema:
        return None
    listed = constants(schema)
    if listed is not None:
        return [json.dumps(value) for value in listed]
    split = branches(schema)
    if split is not None:
        phrases: list[str] = []
        for branch in split:
            words = admitted(branch)
            if words is None:
                return None
            phrases += words
        return phrases
    phrase = _kind_words(schema)
    return None if phrase is None else [phrase]


def _kind_words(schema: object) -> str | None:
    """Return the phrase of a schema of one kind: its kind and its range or length, or None."""
    if not isinstance(schema, dict) or schema.get("type") not in _KIND_WORDS:
        return None
    kind = schema["type"]
    if kind in ("integer", "number"):
        span = interval(schema)
        return None if span is None else _KIND_WORDS[kind] + _range_words(span)
    if kind in ("string", "array"):
        sized = {key: schema[key] for key in schema if key not in ("pattern", "items")}
        counted = length(sized)
        if counted is None or ("pattern" in schema and kind != "string"):
            return None
        pattern = f" matching {schema['pattern']}" if "pattern" in schema else ""
        unit = "character" if kind == "string" else "item"
        return _KIND_WORDS[kind] + _length_words(counted, unit) + pattern
    if kind == "object" or not set(schema) - ANNOTATIONS - {"type"}:
        return _KIND_WORDS[kind]
    return None


def _number_words(value: Fraction) -> str:
    """Return a bound as JSON writes it: an integer in full up to 2**53, else the float."""
    whole = value.denominator == 1 and abs(value) <= EXACT_STEP
    return str(value.numerator) if whole else repr(float(value))


def _range_words(span: Interval) -> str:
    """Return a range's words after its kind: `` from 1 to 5``, `` of at least 0``."""
    low = None if span.low is None else _number_words(span.low)
    high = None if span.high is None else _number_words(span.high)
    if low is not None and high is not None and not (span.low_open or span.high_open):
        words = f" from {low} to {high}"
    else:
        parts = []
        if low is not None:
            parts.append(f"greater than {low}" if span.low_open else f"at least {low}")
        if high is not None:
            parts.append(f"less than {high}" if span.high_open else f"at most {high}")
        closed = len(parts) == 1 and parts[0].startswith("at ")
        words = f" {'of ' if closed else ''}{' and '.join(parts)}" if parts else ""
    return words if span.step is None else f"{words}, a multiple of {span.step}"


def _length_words(span: Length, unit: str) -> str:
    """Return a length's words after its kind: `` of 1 to 300 characters``, or none."""
    low, high = span.least, span.most
    if high is None:
        if not low:
            return ""
        text, count = f"at least {low}", low
    elif low == high:
        text, count = f"{low}", low
    else:
        text, count = (f"{low} to {high}" if low else f"at most {high}"), high
    return f" of {text} {unit}{'' if count == 1 else 's'}"


def branches(schema: object) -> list[object] | None:
    """Return the subschemas whose union ``schema`` is, when it is a union and nothing more.

    An ``anyOf`` with no other assertion is the union of its branches, and a ``type`` list
    with nothing else the union of its kinds; a branch that is itself such a union is
    flattened. Each branch compiles, against the same root, to a set whose union is the
    one ``schema`` compiles to, so a question about the union can be asked of each branch.
    """
    if not isinstance(schema, dict):
        return None
    keys = set(schema) - ANNOTATIONS
    if keys == {"anyOf"} and isinstance(schema["anyOf"], list) and len(schema["anyOf"]) > 1:
        out: list[object] = []
        for sub in schema["anyOf"]:
            out += branches(sub) or [sub]
        return out
    if keys == {"type"} and isinstance(schema["type"], list) and len(schema["type"]) > 1:
        return [{"type": name} for name in schema["type"]]
    return None


def _same(a: object, b: object) -> bool:
    """Return whether two listed values are one Python value: ``0.0`` and ``-0.0`` are two."""
    if isinstance(a, float) and isinstance(b, float):
        return a == b and math.copysign(1.0, a) == math.copysign(1.0, b)
    return type(a) is type(b) and json_key(a) == json_key(b)


_ONE = frozenset({"not", "if", "then", "else", "additionalProperties", "contains", "propertyNames"})
#: The codes valgebra's walk and parser write for a failure no schema makes (its error model,
#: "The set of codes"): a value nested past the walk's bound, one holding itself, one changed
#: while the walk read it, a document the parser refused. `Compiler.located` names no keyword
#: for one.
_NO_KEYWORD = frozenset(
    {"recursion_limit", "recursion_loop", "mutated_during_validation", "json_invalid"}
)
#: The keywords holding one subschema beside those `_ONE` names: draft 2020-12's ``items``,
#: the two ``unevaluated`` keywords and ``contentSchema``.
_ONE_BESIDE = frozenset({"items", "unevaluatedItems", "unevaluatedProperties", "contentSchema"})
#: The characters a URI fragment holds as written (RFC 3986, section 3.5): any other is
#: percent-encoded, as a JSON Pointer in a fragment is (RFC 6901, section 6).
_FRAGMENT = "/?:@!$&'()*+,;=-._~"
_MANY = frozenset({"allOf", "anyOf", "oneOf"})
#: The keywords holding a list of subschemas.
_LISTS = _MANY | {"prefixItems"}
_MAP = frozenset(
    {
        *("properties", "patternProperties", "definitions", "$defs", "dependentSchemas"),
        "dependencies",
    }
)
#: What each keyword holding subschemas holds, as `Compiler.at` steps into it: a map of them, a
#: list, or one; a keyword missing holds a value, which no step enters.
_HOLDS: Mapping[str, str] = {
    **dict.fromkeys(_ONE | _ONE_BESIDE, "schema"),
    **dict.fromkeys(_MANY | {"prefixItems"}, "list"),
    **dict.fromkeys(_MAP, "map"),
}
#: Keywords drafts after 07 added. No older draft knows them, so in an older schema they
#: are annotations, and `upgrade` drops them rather than let draft 2020-12 assert them.
#: ``$defs`` stays: it asserts nothing in either draft, and a pointer may name it.
_LATER = frozenset(
    {
        "prefixItems",
        "minContains",
        "maxContains",
        "dependentRequired",
        "dependentSchemas",
        "unevaluatedItems",
        "unevaluatedProperties",
        "$anchor",
        "$dynamicRef",
        "$dynamicAnchor",
        "$recursiveRef",
        "$recursiveAnchor",
        "$vocabulary",
    }
)


#: The keywords each older draft does not know, so reads as annotations: `upgrade` drops
#: them rather than let draft 2020-12 assert them. Draft-06 added `const`, `contains` and
#: `propertyNames`; draft-07 added `if`, `then` and `else`.
_UNKNOWN = {
    # Draft 2019-09 knows all but what 2020-12 added.
    DRAFT2019: frozenset({"prefixItems", "$dynamicRef", "$dynamicAnchor"}),
    7: _LATER,
    6: _LATER | {"if", "then", "else"},
    4: _LATER | {"if", "then", "else", "const", "contains", "propertyNames"},
}


#: Draft 2019-09's recursion keywords, which `_recursion` writes as draft 2020-12's dynamic ones.
_RECURSION = frozenset({"$recursiveAnchor", "$recursiveRef"})
#: The keywords `_upgrade` writes anew: the dialect, an older ``$id``, the keywords whose
#: meaning changed, the recursion keywords and every keyword holding subschemas. Any other is
#: copied as it stands.
_REWRITTEN = _ONE | _MANY | _MAP | {"$schema", "$id", "items"} | _RECURSION
#: The keywords `_upgrade_draft4` reads.
_DRAFT4 = frozenset({"id", "exclusiveMinimum", "exclusiveMaximum"})
#: The keywords of each older draft that `_upgrade` rewrites or drops.
_CHANGED: Mapping[int, frozenset[str]] = {
    draft: _REWRITTEN
    | unknown
    | {"$ref", "additionalItems", "dependencies"}
    | (_DRAFT4 if draft == DRAFT4 else frozenset())
    for draft, unknown in _UNKNOWN.items()
}


def upgrade(schema: object, draft: int = 7) -> object:
    """Rewrite an older schema into the draft 2020-12 one with the same meaning.

    The keywords whose meaning changed: an ``items`` array is ``prefixItems``, with
    ``additionalItems`` as ``items``; ``dependencies`` splits into ``dependentRequired``
    and ``dependentSchemas``; and a ``$ref`` overrides its siblings, so they are dropped,
    but for ``definitions`` and ``$defs``, which a pointer may name. ``definitions`` keeps
    its name, so every JSON pointer into the document still resolves. A keyword the draft
    does not know is an annotation there and is dropped (`_UNKNOWN`). Draft-04 also writes
    ``exclusiveMinimum`` and ``exclusiveMaximum`` as flags on ``minimum`` and ``maximum``,
    and ``$id`` as ``id``. An ``$id`` fragment that is a plain name names its schema object
    as draft 2020-12's ``$anchor`` does, and is written as one; any other fragment names
    nothing a reference resolves to. Only the keywords that hold subschemas are descended
    into: a property named ``items`` is a name, not a keyword. A keyword holding a value of
    the wrong shape is copied as it is, for the compiler's shape check to name. A schema
    object a keyword was dropped from that draft 2020-12 would read as an assertion carries
    its name, and a compiler records it in `Compiler.ignored` where it compiles the object.

    Draft 2019-09 differs less: a ``$ref`` keeps its siblings, ``dependencies`` is left for the
    compiler to read, and the array ``items`` is the one change of meaning, beside its
    recursion. Its ``$recursiveAnchor: true`` is a ``$dynamicAnchor`` whose name is empty, on
    the root of a resource, and its ``$recursiveRef: "#"`` the ``$dynamicRef: "#"`` that reads
    it, as the draft 2020-12 release notes say the two pairs agree. A ``$recursiveAnchor: true``
    starting no resource, and a ``$recursiveRef`` of any other value, are refused. The empty
    name is one no draft 2020-12 anchor may spell, so no anchor of a document meets it, and it
    is written as a `str` no JSON text parses to, which the compiler admits there alone.
    """
    _check_nesting(schema)
    return _upgrade(schema, draft, resource=True)


def _upgrade(schema: object, draft: int, *, resource: bool = False) -> object:
    # Most schema objects hold no keyword a draft changed, and are the same read as 2020-12.
    if not isinstance(schema, dict) or schema.keys().isdisjoint(_CHANGED[draft]):
        return schema
    if "$ref" in schema and draft != DRAFT2019:
        return _upgrade_ref(schema, draft)
    if draft == DRAFT4 and not schema.keys().isdisjoint(_DRAFT4):
        schema = _upgrade_draft4(schema)
    out: dict[str, Any] = {}
    unknown = _UNKNOWN[draft]
    dropped: list[str] | None = None
    for key, value in schema.items():
        # `_upgrade_items` reads `additionalItems` beside the `items` it qualifies; alone, it
        # says nothing.
        if key in unknown or key == "additionalItems":
            if key in unknown or not isinstance(schema.get("items"), list):
                dropped = dropped or []
                dropped.append(key)
            continue
        if key in _REWRITTEN:
            _rewrite(out, schema, key, draft, resource=resource)
        else:
            # Most keywords hold a value whose meaning no draft changed.
            out[key] = value
    # Most objects drop nothing, and are returned as built.
    return out if dropped is None else _kept(out, dropped)


class _Dropped(dict[str, Any]):
    """A schema object `upgrade` wrote, and the keywords its draft ignores that it dropped.

    Each one asserts where draft 2020-12 reads it: a sibling of an older draft's ``$ref``, or
    a keyword a later draft added. `Compiler.compile` records them in `Compiler.ignored` where
    it compiles the object, as it records a keyword outside the vocabularies, so a bound the
    draft ignores is named where one misspelled is.
    """

    __slots__ = ("dropped",)

    def __init__(self, kept: dict[str, Any], dropped: frozenset[str]) -> None:
        super().__init__(kept)
        self.dropped = dropped


def _kept(out: dict[str, Any], dropped: Iterable[str]) -> dict[str, Any]:
    """Return ``out``, carrying the keywords of ``dropped`` that are no annotation."""
    # Most are annotations beside a `$ref`. The test reads each of the few against the many
    # names, where a difference from them would read every name.
    if ANNOTATIONS.issuperset(dropped):
        return out
    return _Dropped(out, frozenset(dropped) - ANNOTATIONS)


def _rewrite(
    out: dict[str, Any], schema: dict[str, Any], key: str, draft: int, *, resource: bool
) -> None:
    """Write into ``out`` what the keyword ``key`` of an older ``schema`` is in 2020-12."""
    value = schema[key]
    if key == "$schema":
        out[key] = DRAFT
    elif key == "$id" and draft != DRAFT2019 and isinstance(value, str):
        out |= _upgrade_id(value)
    elif key == "items":
        out |= _upgrade_items(schema, draft)
    elif key == "dependencies" and draft != DRAFT2019:
        out |= _upgrade_dependencies(value, draft)
    elif key in _ONE:
        out[key] = _upgrade(value, draft)
    elif key in _MANY and isinstance(value, list):
        out[key] = [_upgrade(v, draft) for v in value]
    elif key in _MAP and isinstance(value, dict):
        out[key] = {k: _upgrade(v, draft) for k, v in value.items()}
    elif key in _RECURSION:
        out |= _recursion(key, value, resource=resource or isinstance(schema.get("$id"), str))
    else:
        out[key] = value


def _recursion(key: str, value: object, *, resource: bool) -> dict[str, Any]:
    """Return a draft 2019-09 recursion keyword as the dynamic one it is in 2020-12."""
    if key == "$recursiveRef":
        if value != "#":
            # Draft 2019-09 defines the keyword for "#" alone (section 8.2.4.2.1).
            msg = f"keyword '$recursiveRef' holds {value!r:.60}, not '#'"
            raise Unsupported(msg)
        return {"$dynamicRef": "#"}
    if value is not True:
        return {}
    if not resource:
        # Draft 2019-09's text reads one anywhere in the scope, by its resource's root,
        # and the 2020-12 release notes hold it to a root: the two part off a root.
        msg = "keyword '$recursiveAnchor' on a schema object that starts no resource"
        raise Unsupported(msg)
    return {"$dynamicAnchor": _RecursiveAnchor()}


def _upgrade_ref(schema: dict[str, Any], draft: int) -> dict[str, Any]:
    """Return a ``$ref`` without the siblings an older draft ignores, but the definitions."""
    out: dict[str, Any] = {"$ref": schema["$ref"]}
    for key in ("definitions", "$defs"):
        if isinstance(schema.get(key), dict):
            out[key] = {k: _upgrade(v, draft) for k, v in schema[key].items()}
    # Most references stand alone, or beside the definitions kept, and most others beside
    # annotations alone.
    if len(schema) == len(out) or _BESIDE_REF.issuperset(schema):
        return out
    return _kept(out, [key for key in schema if key not in out])


#: The keywords of a reference an older draft reads, and those that assert nothing beside it.
_BESIDE_REF = ANNOTATIONS | {"$ref"}


def _upgrade_draft4(schema: dict[str, Any]) -> dict[str, Any]:
    """Return a draft-04 schema object with its exclusive flags and ``id`` as 2020-12's."""
    out = dict(schema)
    for bound, exclusive in (("minimum", "exclusiveMinimum"), ("maximum", "exclusiveMaximum")):
        if exclusive not in out:
            continue
        flag = out.pop(exclusive)
        if not isinstance(flag, bool):
            # Draft-04's meta-schema makes it a flag; read as draft 2020-12's number, it
            # would assert a bound the schema never wrote.
            msg = f"keyword {exclusive!r} holds {flag!r:.60}, as no draft-04 schema may"
            raise Unsupported(msg)
        if flag and bound in out:
            out[exclusive] = out.pop(bound)
    if isinstance(out.get("id"), str):
        out["$id"] = out.pop("id")
    return out


def _upgrade_id(value: str) -> dict[str, Any]:
    """Return an older ``$id`` as a base URI and the ``$anchor`` its fragment names."""
    base, _, fragment = value.partition("#")
    out: dict[str, Any] = {"$id": base} if base else {}
    if _ANCHOR.fullmatch(fragment):
        out["$anchor"] = fragment
    return out


def _upgrade_items(schema: dict[str, Any], draft: int) -> dict[str, Any]:
    """Map an older ``items``/``additionalItems`` to 2020-12 ``prefixItems``/``items``."""
    items = schema["items"]
    if not isinstance(items, list):
        return {"items": _upgrade(items, draft)}
    out: dict[str, Any] = {"prefixItems": [_upgrade(v, draft) for v in items]}
    if "additionalItems" in schema:
        out["items"] = _upgrade(schema["additionalItems"], draft)
    return out


def _upgrade_dependencies(value: object, draft: int) -> dict[str, Any]:
    """Split an older ``dependencies`` into ``dependentRequired`` and ``dependentSchemas``."""
    if not isinstance(value, dict):
        msg = f"keyword 'dependencies' holds {value!r:.60}, as no schema may"
        raise Unsupported(msg)
    out: dict[str, dict[str, Any]] = {}
    for name, dep in value.items():
        if isinstance(dep, list):
            out.setdefault("dependentRequired", {})[name] = dep
        else:
            out.setdefault("dependentSchemas", {})[name] = _upgrade(dep, draft)
    return out


#: How deep a document may nest arrays and objects: twice the schema depth the compiler
#: takes, since a schema level puts at most two on a path (a keyword's list or map, then
#: the subschema). It keeps every recursive walk of a document, and of a constant inside
#: one, inside Python's recursion limit.
MAX_NESTING = 2 * MAX_SCHEMA_DEPTH


def _check_nesting(document: object) -> None:
    """Refuse a document that nests arrays and objects past `MAX_NESTING`, without recursing.

    The walk reads a level at a time and keeps the arrays and objects of the next one alone:
    a scalar, most of a document, is read once and held nowhere.
    """
    level = [document] if isinstance(document, (dict, list)) else []
    depth = 1
    while level:
        if depth > MAX_NESTING:
            msg = f"the document nests past {MAX_NESTING} arrays and objects"
            raise Unsupported(msg)
        level = [
            child
            for node in level
            for child in (node.values() if isinstance(node, dict) else node)
            if type(child) not in _LEAVES and isinstance(child, (dict, list))
        ]
        depth += 1


#: The vocabularies of draft 2020-12 this package reads, each by its URI.
_VOCABULARIES = frozenset(
    f"https://json-schema.org/draft/2020-12/vocab/{name}"
    for name in (
        "core",
        "applicator",
        "unevaluated",
        "validation",
        "meta-data",
        "format-annotation",
        "content",
    )
)
#: The vocabularies whose keywords assert: a dialect leaving one out makes its keywords
#: annotations, which the compiler would assert, so it is not read.
_ASSERTING = frozenset(
    f"https://json-schema.org/draft/2020-12/vocab/{name}"
    for name in ("core", "applicator", "unevaluated", "validation")
)


def dialect(
    schema: object,
    documents: Mapping[str, object],
    vocabularies: Mapping[str, Mapping[str, Keyword]],
) -> dict[str, Keyword] | None:
    """Return the keywords a schema's own meta-schema registers, or None for draft 2020-12's.

    A ``$schema`` naming a meta-schema among ``documents`` is read where its ``$vocabulary``
    declares every vocabulary of draft 2020-12 whose keywords assert, and each other one it
    declares is registered in ``vocabularies``, by URI, with the keywords it defines, or is
    optional. An implementation not recognizing a required vocabulary "MUST refuse to process
    any schemas that declare this meta-schema" (draft 2020-12, section 8.1.2), and an optional
    one's keywords are annotations, so `UnsupportedDialect` names the first refused.
    """
    uri = schema.get("$schema") if isinstance(schema, dict) else None
    if not isinstance(uri, str) or uri == DRAFT or uri in OLDER:
        return None
    meta = documents.get(uri, documents.get(uri.rstrip("#")))
    declared = meta.get("$vocabulary") if isinstance(meta, dict) else None
    if not isinstance(declared, dict):
        return None
    if missing := sorted(_ASSERTING - set(declared)):
        msg = f"$schema {uri!r} leaves out {missing[0]!r}, whose keywords this compiler asserts"
        raise UnsupportedDialect(msg)
    keywords: dict[str, Keyword] = {}
    for vocabulary, required in declared.items():
        if vocabulary in _VOCABULARIES:
            continue
        if vocabulary in vocabularies:
            keywords.update(vocabularies[vocabulary])
        elif required:
            msg = f"$schema {uri!r} requires the vocabulary {vocabulary!r}, which is not registered"
            raise UnsupportedDialect(msg)
    return keywords


def compile_schema(
    schema: object,
    *,
    assert_format: bool | Collection[str] = False,
    documents: Mapping[str, object] | None = None,
    keywords: Mapping[str, Keyword] | None = None,
    vocabularies: Mapping[str, Mapping[str, Keyword]] | None = None,
) -> Validator[Any]:
    """Compile a root schema document, upgrading a 2019-09, -07, -06 or -04 one first.

    A document with no ``$schema`` is draft 2020-12, as the Model Context Protocol states,
    and one naming any other dialect raises `UnsupportedDialect`. With ``assert_format``, a
    ``format`` this package reads asserts rather than annotates, and any other raises
    `Unsupported`; given names, such as `INTEGER_FORMATS`, those assert and any other
    annotates. ``documents`` maps a URI to the document a reference to it names; one
    declaring no ``$schema`` is read in the dialect of the document compiled. ``keywords``
    maps a name to a `Keyword` the caller registers, which asserts as a predicate where any
    other keyword outside the vocabularies is an annotation. A ``$schema`` naming a meta-schema
    among ``documents`` is read as `dialect` reads it, ``vocabularies`` mapping a vocabulary's URI
    to the keywords it defines.
    """
    read = dialect(schema, documents or {}, vocabularies or {})
    if read is not None and isinstance(schema, dict):
        # The dialect is draft 2020-12's vocabularies and the registered ones, read as such.
        schema = {**schema, "$schema": DRAFT}
        keywords = {**read, **(keywords or {})}
    if documents and isinstance(schema, dict) and isinstance(schema.get("$schema"), str):
        documents = in_dialect(documents, schema["$schema"])
    if (draft := older(schema)) is not None:
        schema = upgrade(schema, draft)
    return compile_with_fallbacks(
        schema,
        schema,
        assert_format=assert_format,
        documents=documents,
        keywords=keywords,
        nesting_read=draft is not None,
    )[1]


#: The readings `compile_with_fallbacks` asks in turn: a clause per cell of keys is more
#: nodes than the predicate it reads, and an exact ``oneOf`` or a definition inlined at each
#: use more than the predicate counting or checking it, so a schema past valgebra's limit
#: keeps its membership these ways, and the relations that read inside those parts go
#: undecided.
_FALLBACKS: tuple[dict[str, bool], ...] = (
    {"by_clauses": True, "by_predicate": False},
    {"by_clauses": False, "by_predicate": False},
    {"by_clauses": False, "by_predicate": True},
)


def compile_with_fallbacks(
    root: object,
    schema: object,
    *,
    assert_format: bool | Collection[str] = False,
    documents: Mapping[str, object] | None = None,
    keywords: Mapping[str, Keyword] | None = None,
    nesting_read: bool = False,
) -> tuple[Compiler, Validator[Any]]:
    """Return a compiler of ``root`` and the set ``schema`` compiles to.

    It is read the first way `_FALLBACKS` lists that stays inside valgebra's limit, each way
    after the first by `Compiler.replace` of the one refused before it, which keeps what that
    one read of the document. A way turning off only ``by_clauses``, which the refused compile
    never read (`Compiler.by_clauses_read`), compiles as that one did and is refused as it was,
    so it is passed over. ``nesting_read`` says the root is one `upgrade` returned, which reads
    the nesting of what it is given and adds none.
    """
    compiler = Compiler(
        root, assert_format=assert_format, documents=documents, keywords=keywords, **_FALLBACKS[0]
    )
    compiler.nesting_read = nesting_read
    refused: Compiler | None = None
    for options in _FALLBACKS[1:]:
        if (
            refused is None
            or refused.by_clauses_read
            or compiler.by_predicate != refused.by_predicate
        ):
            try:
                return compiler, compiler.compile(schema)
            except Unsupported as exc:
                if not str(exc).startswith(_PAST_VALGEBRAS_LIMIT):
                    raise
            refused = compiler
        compiler = refused.replace(**options)
    return compiler, compiler.compile(schema)


def in_dialect(documents: Mapping[str, object], dialect: str) -> dict[str, object]:
    """Return ``documents`` with each declaring no ``$schema`` declaring ``dialect``.

    A supplied document is read in its own dialect, and one declaring none in the dialect of
    the document a reference to it sits in, as `compile_schema` reads it.
    """
    return {
        # A document's own `$schema` is written over the one given.
        uri: {"$schema": dialect, **d} if isinstance(d, dict) else d
        for uri, d in documents.items()
    }


def _in_this_dialect(document: object) -> object:
    """Return a supplied document in draft 2020-12, or raise `Unsupported` for its dialect."""
    if (draft := older(document)) is not None:
        return upgrade(document, draft)
    if isinstance(document, dict) and document.get("$schema", DRAFT) != DRAFT:
        msg = f"$schema {document['$schema']!r}: this dialect is not supported"
        raise UnsupportedDialect(msg)
    return document
