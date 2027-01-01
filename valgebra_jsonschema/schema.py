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
  valgebra's ``Regex`` matches the whole string, so ``p`` compiles to the strings it finds a
  match in, which `patterns.search` reads by ECMA-262's grammar.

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
from _thread import get_ident
from collections import Counter
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping, Sequence
from collections.abc import Set as AbstractSet
from dataclasses import dataclass
from decimal import Decimal
from fractions import Fraction
from typing import Annotated, Any, Literal, NamedTuple, TypeAlias, TypeVar
from urllib.parse import quote, unquote, urljoin
from weakref import WeakValueDictionary

from annotated_types import Ge, Gt, Le, Lt, MaxLen, MinLen, MultipleOf

from valgebra_jsonschema._valgebra import (
    MAX_SCHEMA_DEPTH,
    MAX_SCHEMA_NODES,
    NOT_BOOL,
    Asked,
    Regex,
    ValidationError,
    Validator,
    anything,
    complement,
    each,
    exactly_one,
    fixed,
    has,
    implies,
    intersection,
    nothing,
    opaque,
    recursive,
    union,
)
from valgebra_jsonschema.errors import Unsupported, UnsupportedDialect
from valgebra_jsonschema.formats import (
    AROUND,
    FIRST,
    INSIDE,
    INTEGER_FORMATS,
    LANGUAGES,
    PREDICATES,
    READ,
    WIDER,
    written,
)
from valgebra_jsonschema.patterns import Written, expression, first, in_order, search, words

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
#: Draft 2020-12's URI as a document may write it: an empty fragment names the same document
#: (draft 2020-12, section 4.3.5), and the scheme is either, as each older draft's is in `OLDER`.
_THIS_DRAFT = frozenset(
    f"{scheme}://json-schema.org/draft/2020-12/schema{end}"
    for scheme in ("http", "https")
    for end in ("", "#")
)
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


def _is_this_draft(uri: object) -> bool:
    """Return whether a ``$schema`` names draft 2020-12, as any of its spellings."""
    return isinstance(uri, str) and uri in _THIS_DRAFT


def older(schema: object) -> int | None:
    """Return the older draft -- 2019, 7, 6 or 4 -- a document's ``$schema`` names, or None."""
    uri = schema.get("$schema") if isinstance(schema, dict) else None
    return OLDER.get(uri) if isinstance(uri, str) else None


def _through_upgrade(draft: int) -> str:
    """Return why a schema of an older draft is refused where one of draft 2020-12 is read."""
    name = "2019-09" if draft == DRAFT2019 else f"0{draft}"
    return (
        f"a draft-{name} document is read through `upgrade(document)` first, "
        "as `compile_schema` reads it"
    )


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


#: How a refusal of valgebra's own starts, which `compile_schema` reads.
_PAST_VALGEBRAS_LIMIT = "valgebra refuses the schema"

#: How valgebra's refusal of a fixpoint that holds itself in place starts.
_UNGUARDED = "recursive schema is not contractive"


class _DynamicScope(Exception):  # noqa: N818 - a signal inside the compiler, never raised past it
    """A ``$dynamicRef`` reads the dynamic scope: the compilation starts again keeping one."""


class _HoldsItself(Exception):  # noqa: N818 - a signal inside the compiler, never raised past it
    """What an ``unevaluated*`` reads holds it: it is read again as a fixpoint (`unevaluated`)."""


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


def _constant(value: object, written: Written | None = None) -> Validator[Any]:
    """Return the JSON values equal to ``value`` under JSON Schema's equality.

    Numbers compare by value and never equal a boolean, and strings by their code points;
    arrays and objects compare element-wise and key-wise, so a constant compiles structurally
    (Baazizi et al. 2023, Fig. 3) rather than as one `Literal`, which would compare with
    Python's ``==`` and admit ``True`` for ``1``. An infinity is `json.loads`'s reading of a
    number past the float range, such as ``1e400``, and equals the instance read from the same
    text, as ``type`` and ``maximum`` read it; ``nan`` is no JSON value, so a constant of it
    holds none. Each string is recorded in ``written`` (`_strings_set`).
    """
    if isinstance(value, str):
        return _strings_set((value,), written)
    if value is None or isinstance(value, bool):
        return _literal_set(value)
    if isinstance(value, (int, float)):
        if isinstance(value, float) and math.isnan(value):
            return nothing
        return _number_set(_as_json(value))
    if isinstance(value, list):
        return fixed([_constant(v, written) for v in value])
    if isinstance(value, dict):
        record = Validator(
            {_record_key(k, required=True): _constant(v, written) for k, v in value.items()}
        )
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


def _is_unicode(text: str) -> bool:
    """Return whether ``text`` holds no lone surrogate.

    Only a text holding a code point past ASCII is scanned, as no surrogate is one: `isascii`
    reads a flag the string carries, and the scan reads each character in Python.
    """
    return text.isascii() or not any(ord(ch) in _SURROGATES for ch in text)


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
    if not _is_unicode(key):
        msg = f"property name {key!r} holds a lone surrogate, which is no Unicode text"
        raise Unsupported(msg)
    return key


def _whole(parts: list[object], *, met: bool) -> Validator[Any]:
    """Return the meet of a schema's keyword sets, with the universe where ``met``."""
    if met:
        return intersection(*parts, JSON)
    return _body(parts) if parts else JSON


#: The keywords whose set lies inside the kind ``type`` names, by the kinds it names: one alone.
_INSIDE: Mapping[frozenset[str], frozenset[str]] = {
    frozenset({"string"}): frozenset({"pattern", "minLength", "maxLength"}),
    frozenset({"array"}): frozenset({"items", "prefixItems"}),
    frozenset({"object"}): frozenset(
        {"properties", "required", "additionalProperties", "patternProperties"}
    ),
}
#: The keywords beside which the kinds may add nothing: the ones above, and the ones listing values.
_IMPLYING = frozenset({"const", "enum", "anyOf", "oneOf"}).union(*_INSIDE.values())


def _implied(
    c: Compiler, parts: list[object], schema: dict[str, Any], typed: frozenset[str]
) -> list[object]:
    """Return ``parts`` without the kinds ``type`` adds where another part lies inside them.

    A set lies inside another exactly where their meet is the set, so the kinds add nothing to
    the values and a check to each of them. The strings under a ``pattern`` or a length are
    strings. ``items`` and ``prefixItems`` compile to lists whose every item is a compiled
    subschema, and the object group to a record whose every value is one: each compiled
    subschema lies inside the universe, so that set lies inside `ARRAY` or `OBJECT`, whose walk
    would read every value it holds a second time. ``patternProperties`` read by a predicate is
    one over every ``dict``, which implies no kind. The values a schema lists lie inside the
    kinds where each does (Frisch et al. 2008, §4.1), a kind holding every spelling of a number
    or none.
    """
    if _IMPLYING.isdisjoint(schema):
        return parts
    implied = not _INSIDE.get(typed, frozenset()).isdisjoint(schema) and (
        "patternProperties" not in schema or c.by_clauses
    )
    if not implied:
        listed = _listing(schema)
        if listed is None:
            return parts
    kinds = _type(c, schema)
    if implied or all(map(kinds.is_valid, listed)):
        return [part for part in parts if part is not kinds]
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
    return intersection(*parts) if parts else anything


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

    node: Any
    #: The base URI around it.
    base: str
    #: Its location along the evaluation path, and what led to it: an applicator, and the key or
    #: the place it is at where it is one of several. None leads to the root.
    where: str
    by: str | None
    #: The part of the instance it applies to.
    value: object


#: A failure by its path and the set it names, which tell it from another of one value.
_Failed: TypeAlias = tuple[tuple[object, ...], object]


#: The branches of a union that list each value (`json_key`), by the key they list it for.
_Tags: TypeAlias = dict[str, dict[object, list[tuple[int, object]]]]


class _Asked:
    """The failures a walk of the schemas around one of them is asked about, and what it read."""

    __slots__ = ("entered", "failures", "named", "path", "several", "sites", "told", "whole")

    #: The path of the failure asked about, from the root of the instance.
    path: tuple[object, ...]
    #: Each schema object read and how many steps are left at it, in the order met, and what tells
    #: one read: its identity, its base and those steps. None while each was led to by one alone.
    sites: list[tuple[_Site, int]]
    entered: set[tuple[int, str, int]] | None

    def __init__(self, failures: Sequence[Mapping[str, Any]] = (), *, whole: bool = False) -> None:
        #: The failures valgebra reports, and whether they are all it reports.
        self.failures, self.whole = failures, whole
        #: Each by what tells it from another, read at the first union of several branches.
        self.named: frozenset[_Failed] | None = None
        #: The branches each union read is told by, by its object, its keyword, its base and the
        #: path of its value.
        self.told: dict[tuple[int, str, str, tuple[object, ...]], Sequence[tuple[int, object]]] = {}
        #: Whether one of them is told by several.
        self.several = False


class _Absent:
    """The type of `_ABSENT` alone, so no value a document or its caller holds is of it."""

    __slots__ = ()


#: No value: what a step that leads nowhere in an instance answers, and a keyword not written.
_ABSENT = _Absent()


#: What JSON's object is read as: a ``dict``, told by its class, before any other mapping, which
#: an abstract class is asked for in Python.
_MAPPINGS = (dict, Mapping)


def _at(value: object, step: object) -> object:
    """Return the field or item one ``step`` inside ``value``, or `_ABSENT`."""
    if isinstance(value, _MAPPINGS):
        return value.get(step, _ABSENT)
    if isinstance(value, list) and isinstance(step, int) and 0 <= step < len(value):
        return value[step]
    return _ABSENT


def _refusal(
    values: Validator[Any], value: object, limit: int | None = None
) -> Sequence[Mapping[str, Any]]:
    """Return the failures valgebra reports of ``value`` against ``values``, none where it is in."""
    told: list[Mapping[str, Any]] = []
    try:
        values.validate(value, limit=limit)
    except ValidationError as refused:
        told.extend(refused.errors)
    return told


def _shared_keys(maps: Sequence[Mapping[str, object]]) -> list[str]:
    """Return the keys every one of ``maps`` holds."""
    first, *rest = maps
    return [key for key in first if all(key in one for one in rest)]


def _placed(failure: Mapping[str, Any], at: tuple[object, ...]) -> dict[str, object]:
    """Return a failure of the value at ``at``, its path and its message from the root."""
    if not at:
        return dict(failure)
    message = failure["message"]
    if failure["path"]:
        message = message.removeprefix("at ")
        message = message if message.startswith("[") else f".{message}"
    else:
        message = f": {message}"
    where = "".join(f"[{step}]" if isinstance(step, int) else _key_told(step) for step in at)
    path = (*at, *failure["path"])
    return {**failure, "path": path, "message": f"at {where.removeprefix('.')}{message}"}


def _key_told(key: object) -> str:
    """Return how valgebra's message writes a key after another step: ``.name`` or ``['a b']``."""
    (failure,) = _refusal(_TO_A_NUMBER, {key: None})
    told = failure["message"].removeprefix("at ").removesuffix(_NO_NUMBER)
    return told if told.startswith("[") else f".{told}"


#: The objects of integers, and what a message says after the key a null is under in one.
_TO_A_NUMBER, _NO_NUMBER = Validator({str: int}), ": expected int, got None [int_type]"

#: What a predicate's test reads when a value is checked: the sets its subschemas compile to.
_Sets: TypeAlias = Callable[[], Sequence[Validator[Any]]]
#: What makes a predicate's test of the sets it reads, and of what it holds beside them.
_Test: TypeAlias = Callable[..., Callable[[Any], bool]]


#: The test of each group of sets a living schema holds, by what it was made from: a schema
#: compiled while another holds one is given the same, whatever was compiled between them.
_SHARED: WeakValueDictionary[tuple[object, ...], Callable[[Any], bool]] = WeakValueDictionary()


def _shared(
    test: _Test, sets: tuple[Validator[Any], ...], beside: tuple[object, ...], *, deep: int
) -> Callable[[Any], bool]:
    """Return ``test`` of ``sets``, the one a schema holds where one does.

    Two validators are equal where their normal forms are, and equal ones denote one set.
    ``deep`` says how many such tests stand inside each other in a set of ``sets``. One test is
    asked of a part by each keyword around it, so where one alone stands inside, none is asked
    of a part more often than keywords are written, and past that the test keeps its answers
    (`_asked_once`).
    """
    made = test(lambda: sets, *beside)
    if deep > 1:
        made = _asked_once(made)
    return _SHARED.setdefault((test, sets, beside), made)


class _StoppedError(Exception):
    """A test read a value no set answers for, as one nested past valgebra's walk."""


#: By thread, while a test runs there, what the tests answered of the parts of its value
#: (`_asked_once`): by a test and a value's identity, the answer, None where the test stopped,
#: beside the value, which so keeps its identity from another.
_ANSWERS: dict[int, dict[tuple[object, int], tuple[bool | None, object]]] = {}


def _asked_once(test: Callable[[Any], bool]) -> Callable[[Any], bool]:
    """Return ``test``, asked once of a value for as long as the first such test runs.

    A test asks its sets of a value's parts, and a set holding other tests asks each of them
    of the parts below. Two that reach one part ask everything below it twice, so a check costs
    a factor more with every level of the value. With each answer kept beside its test and its
    value, a check costs at most as many as there are pairs of the two (Attouche et al. 2024,
    Alg. 2, Thm. 9), and answers as without (Attouche et al. 2024, Thm. 8). A stop is kept as
    an answer is: a set and its complement both ask of a part that stops (`_told`).
    """
    # In place of the function itself, which would hold itself and wait for a collection.
    this = object()

    def asked(value: Any) -> bool:
        thread = get_ident()
        kept = _ANSWERS.get(thread)
        if kept is None:
            _ANSWERS[thread] = {}
            try:
                return test(value)
            finally:
                del _ANSWERS[thread]
        key = this, id(value)
        if (found := kept.get(key)) is None:
            try:
                found = test(value), value
            except _StoppedError:
                found = None, value
            kept[key] = found
        if (answer := found[0]) is None:
            raise _StoppedError
        return answer

    asked.__qualname__ = getattr(test, "__qualname__", asked.__qualname__)
    return asked


def _standing_last(read: Sequence[tuple[object, int | None, object]]) -> str:
    """Return the JSON Pointer of the last entry of `Compiler._standing`'s list, from its root."""
    _, around, step = read[-1]
    steps = [step]
    while around is not None:
        _, around, above = read[around]
        steps.append(above)
    return "/".join([str(steps.pop()), *(_escaped(str(one)) for one in steps[::-1])])


class _Side:
    """The two questions of one set: whether a value is inside it, and whether it is outside.

    valgebra refuses a value its walk stops on under a set and under the set's complement
    alike, so neither admits what was not read. A predicate that takes "refused" for "outside"
    undoes that under a count or a ``not``, whose "no" is then a "yes". So a refused value is
    asked of the complement, and where that refuses it too the test raises (`_StoppedError`),
    which valgebra reads as a stop of the walk around it. The complement is built for the first
    value refused.
    """

    __slots__ = ("_outside", "_part", "inside")

    def __init__(self, part: Validator[Any]) -> None:
        self._part, self.inside = part, part.is_valid
        self._outside: Callable[[object], bool] | None = None

    @property
    def outside(self) -> Callable[[object], bool]:
        """The question of the complement."""
        if self._outside is None:
            self._outside = complement(self._part).is_valid
        return self._outside

    def holds_all(self, values: Iterable[object]) -> bool:
        """Return whether all of ``values`` are inside, or raise where the ones that stop decide."""
        stopped = False
        for value in itertools.filterfalse(self.inside, values):
            if self.outside(value):
                return False
            stopped = True
        if stopped:
            raise _StoppedError
        return True


_T = TypeVar("_T")


def _read_once(parts: _Sets, read: Callable[[Sequence[Validator[Any]]], _T]) -> Callable[[], _T]:
    """Return what gives ``read`` of the sets of ``parts``, read at the first value and kept.

    A test is made before its sets may be: one holding the placeholder of a fixpoint is compiled
    at the first check that asks for it (`Compiler.compile_closed`), and every check asks for
    each. Two threads that find none kept both read them, to one end.
    """
    kept: list[_T] = []

    def got() -> _T:
        if not kept:
            kept.append(read(parts()))
        return kept[0]

    return got


def _in_it(parts: _Sets) -> Callable[[Any], bool]:
    """Return the test of a value in the one set given."""
    side = _Side(parts()[0])

    def holds(value: object) -> bool:
        if side.inside(value):
            return True
        if side.outside(value):
            return False
        raise _StoppedError

    return holds


class _Opened:
    """What a compiler keeps for the sets a fixpoint being built leaves open."""

    __slots__ = ("copies", "edges", "named", "reached", "texts", "uncounted", "unnested")

    def __init__(self) -> None:
        #: Each schema a reference names where no keyword reads one, beside it as it is read in
        #: its draft (`Compiler._in_a_value`).
        self.named: dict[int, tuple[object, object]] = {}
        #: Each array and object of the documents beside its copy (`Compiler.compile_closed`).
        self.copies: dict[int, tuple[object, Any]] = {}
        #: Each schema a reference names beside its text, by its identity, and what references
        #: reach, by the ones it begins at (`Compiler._source`).
        self.texts: dict[int, tuple[object, str | None]] = {}
        self.reached: dict[frozenset[tuple[str, str]], frozenset[object] | None] = {}
        #: The references in a node's subtree that name a schema, each with the base it
        #: resolves against, by the node and the base URI around it (`Compiler._edges_under`).
        self.edges: dict[_Target, tuple[object, tuple[tuple[str, str], ...]]] = {}
        #: Whether an ``unevaluatedItems`` met an older draft's ``contains`` (`_Older`).
        self.uncounted = False
        #: Each ``unevaluated*`` found to hold itself (`Compiler.unevaluated`).
        self.unnested: set[_Key] = set()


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
_STRING_ALONE = frozenset({"string"})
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
#: The sample of each kind that `_rank` puts first (`_OF_A_KIND`); ``false`` is where ``true`` is.
_FIRST_HELD = {
    "object": _NO_KEY,
    "array": _NO_ITEM,
    "string": _NO_TEXT,
    "number": _ZERO,
    "null": _NULL,
    "boolean": _TRUE,
}
#: What `Compiler.first` returns where no value is; null is a value.
_NO_VALUE = object()
#: The most branches, required keys and items `Compiler.first` reads at one level.
_SPLIT = 64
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


def _listing(schema: Mapping[str, Any]) -> list[Any] | None:
    """Return the values the text of ``schema`` lists, or each branch of a choice in it, or None."""
    if (listed := _spelled_out(schema)) is not None:
        return listed
    branches = schema.get("anyOf") or schema.get("oneOf")
    if not branches:
        return None
    each = [_spelled_out(branch) if isinstance(branch, dict) else None for branch in branches]
    return None if None in each else [value for values in each for value in values or ()]


def _kinds_named(schema: Mapping[str, Any]) -> frozenset[str]:
    """Return the kinds the ``type`` of ``schema`` names, and every one without it."""
    if "type" not in schema:
        return _EVERY_KIND
    named = schema["type"]
    if isinstance(named, str):
        return _KIND_NAMED[named]
    return frozenset().union(*(_KIND_NAMED[name] for name in named))


def _kind_of(key: Any) -> str | None:
    """Return the kind of the values `json_key` gives ``key`` for, None of no document's."""
    return key[0] if type(key) is tuple else _KIND_OF.get(type(key))


#: The keys (`json_key`) of the values of each kind that has a few.
_KEYS_OF_KIND: Mapping[str, frozenset[object]] = {
    "null": frozenset({None}),
    "boolean": frozenset({("boolean", False), ("boolean", True)}),
}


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
    and `oneOf` among them, ``tags`` what `Compiler.tag` read of a key, ``firsts`` what
    `Compiler.first` read of a kind, and ``listing`` what `Compiler._tags` read of every key.
    """

    __slots__ = ("either", "firsts", "kinds", "listed", "listing", "met", "samples", "tags")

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
        self.firsts: dict[tuple[str, int], Any] = {}
        self.listing: Mapping[str, frozenset[object]] | None = None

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

    def drawn_from(self) -> frozenset[object] | None:
        """Return the keys of the values these are among, where the text lists them, or None.

        A schema object lists them, and so does each of the branches it reads one of, and
        ``null`` and ``boolean`` are kinds of one value and of two. One the text refuses beside
        them is left out (`may_hold`).
        """
        lists = [] if self.listed is None else [self.listed]
        if self.kinds <= _KEYS_OF_KIND.keys():
            lists.append(frozenset().union(*(_KEYS_OF_KIND[kind] for kind in self.kinds)))
        for branches in self.either:
            drawn = [keys for branch in branches if (keys := branch.drawn_from()) is not None]
            if len(drawn) == len(branches):
                lists.append(frozenset().union(*drawn))
        if not lists:
            return None
        held = frozenset.intersection(*lists)
        if not self.either and self.kinds.issuperset(map(_KIND_OF.get, set(map(type, held)))):
            return held
        return frozenset(filter(self.may_hold, held))

    def may_hold(self, key: object) -> bool:
        """Return False where the kinds and the lists of the text refuse the value ``key`` is of."""
        return (
            _kind_of(key) in self.kinds
            and (self.listed is None or key in self.listed)
            and all(any(branch.may_hold(key) for branch in branches) for branches in self.either)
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


def _of_types(*names: str) -> _Outline:
    """Return the outline of a schema object that is a ``type`` of ``names`` and no more."""
    kinds = frozenset().union(*(_KIND_NAMED[name] for name in names))
    return _Outline(kinds, sum(_OF_A_KIND_HELD[kind] for kind in kinds))


#: The outline of a schema object that is one ``type`` and no more, by the type.
_OF_KIND = {name: _of_types(name) for name in _KIND_NAMED}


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
        "_beside_none",
        "_bound",
        "_by_clauses",
        "_by_predicate",
        "_claimed_twice",
        "_deep",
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
        "_parted",
        "_placed",
        "_reading",
        "_recursive",
        "_refused",
        "_resources",
        "_root_base",
        "_root_read",
        "_scope",
        "_scoped",
        "_shaped",
        "_sizes",
        "_tagging",
        "_tested",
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
            msg = (
                ", ".join(map(repr, defined))
                + ": a keyword draft 2020-12 defines is not registered"
            )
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
        #: The keywords a schema object may hold and be one kind whole, or every value
        #: (`_at_once`): beside a ``type``, with each one outside the vocabularies a compile has
        #: met, and read as an annotation (`_annotates`).
        self._beside_none = self._beside_a_kind = (
            _KIND_AND_FORMAT if self.assert_format is False else _KIND_ALONE
        )
        self.opaque: set[str] = set()
        #: The schema's texts of each pattern compiled whole, and the strings of each ``const``
        #: and ``enum``, by the text valgebra was given for it, which a failure names; `reworded`
        #: names the failure by what the schema writes.
        self.patterns: Written = {}
        #: Each target by its node and the base URI around it, which every reference
        #: inside it resolves against.
        self._done: dict[_Key, Validator[Any]] = {}
        self._open: dict[_Key, Validator[Any]] = {}
        #: The open fixpoints whose placeholder each reference returned, in order.
        self._used: list[_Key] = []
        #: Sets built around open placeholders, with the fixpoints they need open: each is
        #: reused while those are, and dropped when one closes.
        self._scoped: dict[_Key, tuple[Validator[Any], frozenset[_Key]]] = {}
        #: Each ``unevaluated*`` being read, with how many fixpoints were open where its reading
        #: began (`unevaluated`).
        self._reading: tuple[tuple[_Key, int], ...] = ()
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
        #: The set of each part of a schema object `located` asks a value of (`_holds`), by the
        #: object, the part and the base around it, and None for a part this compiler refuses.
        self._parted: dict[tuple[int, str, str], Validator[Any] | None] = {}
        #: The branches of a union that list each value of a key all of them list some for
        #: (`_tagged`), by the object, the union's keyword and the base around it.
        self._tagging: dict[tuple[int, str, str], _Tags] = {}
        #: Each pair of ``oneOf`` branches asked whether it meets (`exactly_one`).
        self.asked = Asked()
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
        #: Whether the documents are indexed, whether the root has passed `_read_root`, and
        #: whether `upgrade` read the root's nesting, for `_read_root` to leave.
        self._indexed, self._root_read, self.nesting_read = False, False, False
        #: The base URI inside each schema object being compiled.
        self._bases: list[str] = [""]
        self._typed: list[frozenset[str] | None] = []
        #: Whether a keyword of each schema being compiled has guarded itself past the
        #: universe (`guard`): only then does the schema need its meet with ``JSON``.
        self._escaped: list[bool] = []
        #: How many schema objects were compiled, a set a reference names again counting as
        #: many as it took (`_sizes`): the difference over one part is the part's size.
        self.compiled = self._deep = 0
        self._sizes: dict[_Key, int] = {}
        #: The set of each target whose compile read `by_clauses` nowhere, which is the same set
        #: under either setting of it, and of each that read `by_predicate` nowhere either:
        #: `replace` hands them on. Each stands beside its schema, so no other object takes the
        #: identity a target is found by, and its size (`_sizes`).
        self._alike: dict[_Key, _Built] = {}
        self._exact: dict[_Key, _Built] = {}
        #: How many tests over sets (`shared_beside`) stand inside each other in what is being
        #: compiled, and in the set of each target holding one.
        self._tested: dict[_Key, int] = {}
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
        if self._beside_a_kind.issuperset(schema) and isinstance(named := schema.get("type"), str):
            return _OF_KIND.get(named, _UNREAD)
        if len(schema) == 1 and hops and isinstance(named := schema.get("$ref"), str):
            return self.outline(*self._locate(named, base), hops - 1)
        if id(schema) not in self._shaped:
            # A reference still being compiled names keywords `compile` has yet to reach.
            _checked(schema)
        inside = _within(base, schema) if "$id" in schema else base
        if (listed := _spelled_out(schema)) is not None:
            # The values are few, and what stands beside them only leaves some out.
            kinds = _kinds_of(listed) & _kinds_named(schema)
            return _Outline(kinds, 0, frozenset(map(json_key, listed)))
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

    def first(self, told: _Outline, kind: str, hops: int = _HOPS) -> Any:
        """Return the key of a value of ``kind`` no later in order than any of ``told``'s is.

        The key is `json_key`'s, the order `_rank`'s, and the value the first of theirs where they
        hold it. A keyword not read here leaves the value one they may refuse. A value no later
        than those of one set is no later than those the set shares with others, and of branches
        it is the first of their firsts. ``hops`` bounds the branches and the values inside values
        that are read. `_NO_VALUE` is returned where the text shows ``told`` to hold none of the
        kind.
        """
        if told.samples & _FIRST_HELD[kind] or not hops:
            return _OF_A_KIND[kind]
        if (kind, hops) not in told.firsts:
            told.firsts[kind, hops] = self._read_first(told, kind, hops)
        return told.firsts[kind, hops]

    def _read_first(self, told: _Outline, kind: str, hops: int) -> Any:
        listed = told.drawn_from()
        if listed is None and told.either and math.prod(map(len, told.either)) <= _SPLIT:
            branches, *rest = told.either
            whole = _Outline(told.kinds, 0, None, told.met, rest)
            held = [whole.beside(branch) for branch in branches if kind in branch.kinds]
            return _first_among(self.first(branch, kind, hops - 1) for branch in held)
        bound = self._first_by(told.met, kind, hops - 1)
        if listed is None or bound is _NO_VALUE:
            return bound
        keys = [key for key in listed if _kind_of(key) == kind]
        if bound != _OF_A_KIND[kind]:
            least = _rank(bound)
            keys = [key for key in keys if _rank(key) >= least]
        # A schema may list thousands of strings, and a shorter one is before the others.
        texts = [key for key in keys if isinstance(key, str)]
        shortest = min(map(len, texts), default=0)
        keys = [text for text in texts if len(text) == shortest] or keys
        return min(keys, key=_rank, default=_NO_VALUE)

    def _first_by(self, met: Sequence[tuple[dict[str, Any], str]], kind: str, hops: int) -> Any:
        """Return `first` of the values each schema object of ``met`` holds, by its keywords."""
        schemas = [schema for schema, _ in met]
        if kind == "string":
            return self._first_text(schemas)
        if kind == "number":
            return _first_number(schemas)
        if kind == "object":
            return self._first_object(met, hops)
        return self._first_array(met, hops) if kind == "array" else _OF_A_KIND[kind]

    def _first_text(self, schemas: Sequence[dict[str, Any]]) -> str:
        """Return the last of the strings each keyword of ``schemas`` holds no string before."""
        least = max([0, *[int(schema["minLength"]) for schema in schemas if "minLength" in schema]])
        text = first("", least)
        for schema in schemas:
            if "pattern" in schema:
                text = max(text, first(schema["pattern"], least), key=in_order)
            if "format" in schema and self.asserts(schema["format"]):
                text = max(text, FIRST.get(schema["format"], ""), key=in_order)
        return text

    def _first_object(self, met: Sequence[tuple[dict[str, Any], str]], hops: int) -> Any:
        """Return the keys each object of ``met`` requires, each with its first value."""
        names = {name for schema, _ in met for name in schema.get("required", ())}
        out = {}
        for name in names if len(names) <= _SPLIT else ():
            told = []
            for schema, base in met:
                if name in (fields := schema.get("properties", {})):
                    told.append(self.outline(fields[name], base))
                elif "patternProperties" not in schema and "additionalProperties" in schema:
                    told.append(self.outline(schema["additionalProperties"], base))
            out[name] = self._first_of(told, hops)
        return self._written("object", frozenset(out.items()), out.values())

    def _first_array(self, met: Sequence[tuple[dict[str, Any], str]], hops: int) -> Any:
        """Return as many items as each array of ``met`` asks for, each the first at its place."""
        least = max((int(schema.get("minItems", 0)) for schema, _ in met), default=0)
        out = []
        for place in range(least if least <= _SPLIT else 0):
            told = []
            for schema, base in met:
                placed = schema.get("prefixItems", ())
                item = placed[place] if place < len(placed) else schema.get("items", True)
                told.append(self.outline(item, base))
            out.append(self._first_of(told, hops))
        return self._written("array", tuple(out), out)

    @staticmethod
    def _written(kind: str, held: object, values: Collection[Any]) -> Any:
        """Return the key of the array or the object ``held`` of ``values``, `_NO_VALUE` for none.

        Past `_VALUES` values it is the first of its kind, which is no later in order.
        """
        if _NO_VALUE in values:
            return _NO_VALUE
        return (kind, held) if _few(values) else _OF_A_KIND[kind]

    def _first_of(self, told: Sequence[_Outline], hops: int) -> Any:
        """Return `first` of the values all of ``told`` hold, a kind's before the next kind's."""
        shared = functools.reduce(_Outline.beside, told) if told else _HOLDS_ALL
        for kind in sorted(shared.kinds):
            if (key := self.first(shared, kind, hops)) is not _NO_VALUE:
                return key
        return _NO_VALUE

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
        of the schemas, the values each lists, or the ones each lists for a key all require. Strings
        that open with texts none of which opens another are apart too.
        `meeting` asks it of a pair, and ``n`` schemas are ``n * (n - 1) / 2`` pairs.
        """
        if _disjoint([one.kinds for one in told]):
            return True
        listed = [one.listed for one in told if one.listed is not None]
        if len(listed) == len(told):
            return _disjoint(listed)
        if all(one.kinds == _STRING_ALONE for one in told):
            texts = list(itertools.takewhile(bool, map(_opens_with, told)))
            return len(texts) == len(told) and _none_opens_another(texts)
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
            strings = self.assert_format and kinds == _STRING_ALONE
            return False if strings and self._formats_apart(told) else None
        met = [part for one in told for part in one.met]
        either = [branches for one in told for branches in one.either]
        held = self._required_hold(met, either, hops)
        # No object at all leaves the other kinds, and the text has no sample of them.
        return None if held is False and kinds != _OBJECT_ALONE else held

    def _formats_apart(self, told: Sequence[_Outline]) -> bool:
        """Return whether two formats ``told`` asserts of one string share none.

        valgebra is asked of a pair of formats once a process (`_apart`), and would be of two
        branches of a ``oneOf`` at each compile.
        """
        named = [part["format"] for one in told for part, _ in one.met if "format" in part]
        if not named[1:]:
            return False
        read = {name for name in named if isinstance(name, str) and name in _OVER_STRINGS}
        asserted = sorted(filter(self.asserts, read))
        return any(_apart(*pair) for pair in itertools.combinations(asserted, 2))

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
            if search(pattern).is_valid(key):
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
        typed = self.confined
        if typed is not None and typed <= names:
            return refined if isinstance(refined, Validator) else Validator(refined)
        self.escape()
        if guarded is not None:
            return guarded
        # A refinement that is the whole kind leaves every value, which the union with the
        # kind's complement folds to and the one with the bare kind's does not.
        return implies(kind if refined == kind else complemented, refined)

    def escape(self) -> None:
        """Record that a keyword of the schema being compiled holds values outside JSON.

        The schema is then met with the universe, once however many keywords say so, and only
        where no ``type``, ``enum`` or ``const`` of its own pins the kind (`_compile_object`).
        """
        if self._escaped:
            self._escaped[-1] = True

    @property
    def confined(self) -> frozenset[str] | None:
        """The types the schema being compiled confines the instance to, or None for every one.

        They are the ones its ``type`` names, or the ones the schema around it does where it
        is applied in place and names none. ``allOf``, ``anyOf``, ``oneOf`` and ``not`` apply a
        subschema to the instance itself, and each is a Boolean operation, so within the types
        ``T`` its set is the one its subschemas' sets within ``T`` make: ``T & (B | C)`` is ``T
        & ((T & B) | (T & C))`` and ``T & ~B`` is ``T & ~(T & B)``. A subschema read so
        (`applied`) leaves the other half of each guard out, as `guard` does under a ``type``
        of its own, and a union of records is one valgebra dispatches on and decides.
        """
        return self._typed[-1] if self._typed else None

    def reworded(self, failure: Mapping[str, object]) -> dict[str, object]:
        r"""Return a failure valgebra reports, each pattern it names in the schema's words.

        valgebra matches a ``pattern`` in its own dialect, its anchors read (`patterns.search`)
        and its classes written out, and names the text it was given: ``a string matching
        '[\x{61}-\x{66}]{2}'`` for ``^[a-f]{2}$``. Where this compiler wrote that text for one
        schema text alone (`patterns`), the failure's ``expected`` names the schema's,
        ``a string matching '^[a-f]{2}$'``, and so does its ``message``. The strings of a
        ``const`` or an ``enum`` are one pattern too (`_strings_set`), named as the literals they
        are: ``one of: the literal 'celsius', the literal 'fahrenheit'`` for ``a string matching
        'celsius|fahrenheit'``. A ``format`` that asserts is named too, ``a string of format
        'email'`` for the patterns and the function it is read by. A text two patterns translate
        to, as ``\d`` and ``[0-9]`` do, or a pattern and a list of strings, and a part a
        lookaround is read as are named as valgebra gave them, and so is
        every other key. A constant of the schema spelling such a label is renamed with it.
        """
        out: dict[str, object] = {**failure}
        expected = out.get("expected")
        if isinstance(expected, str) and (named := self._worded(expected)) != expected:
            _expecting(out, named)
        return out

    def _worded(self, expected: str) -> str:
        """Return the set a failure names in the schema's words, as `reworded` puts it."""
        if "a string matching " in expected:
            expected = self._patterns_worded(expected)
        return _formats_worded(expected) if self.assert_format else expected

    def _patterns_worded(self, expected: str) -> str:
        """Return the set a failure names, each pattern this compiler wrote in the schema's text."""
        for body, texts in self.patterns.items():
            label = _matching(body)
            if len(texts) == 1 and label in expected:
                (text,) = texts
                if isinstance(text, str):
                    expected = expected.replace(label, f"a string matching {text!r}")
                    continue
                strings = _literals(text)
                # Inside a list of alternatives the strings are some of them.
                expected = expected.replace(f"str and {label}", strings)
                listed = strings if len(text) == 1 else f"one of: {strings}"
                expected = expected.replace(label, listed)
        return expected

    def compile(self, schema: object, among: frozenset[str] | None = None) -> Validator[Any]:
        """Return the set of JSON values ``schema`` admits.

        ``among`` names the types the caller confines the value to, as a schema's ``type``
        confines its ``anyOf``'s: the set returned agrees with ``schema``'s on every value of
        those, and the caller meets it with a set that holds no other (`confined`).

        A schema object of the document reads its references against the base URI it sits
        under, the nearest ``$id`` around it resolved as `resolve` resolves one (draft 2020-12,
        sections 8.2.1 and 9.1.1), wherever it is asked: `compile` of a property inside an
        embedded resource reads that resource's ``$defs``, not the root's. Any other object
        reads from the root's base.
        """
        try:
            # Most schemas are objects, asked first.
            if isinstance(schema, dict):
                if (built := self._at_once(schema)) is not None:
                    return built
            elif schema is True:
                return JSON
            # A compile under way reads its subschemas under its own bases, and this frame is one
            # of each level a deep schema nests: only a call starting one asks where it sits, and
            # a schema object inside one asks nothing `_parts` answers.
            if len(self._bases) == 1:
                parts, met = self._placed_parts(schema)
            elif isinstance(schema, dict) and schema is not self.root:
                parts, met = self._compile_object(schema, among)
            else:
                parts, met = self._parts(schema)
            return _whole(parts, met=met)
        except Unsupported as refused:
            self.place(refused, schema)
            raise
        except ValueError as exc:
            raise self.place(_past_valgebras_limit(exc), schema) from exc

    def compile_body(self, schema: object, among: frozenset[str] | None = None) -> Validator[Any]:
        """Return a set that agrees with ``schema``'s on every JSON value, to complement.

        It is the meet of the schema's keywords without the universe `compile` meets it with.
        Every complement the compiler writes is met with a set inside the universe, where
        ``~(P & JSON)`` and ``~P`` agree, and valgebra's set reading declines the complement
        of a meet holding the recursive universe where it decides the bare one. A schema
        object of the document is read under its base URI, as `compile` reads one, and
        ``among`` is `compile`'s.
        """
        try:
            if len(self._bases) > 1:
                parts, _ = self._parts(schema, among)
            else:
                parts, _ = self._placed_parts(schema)
            return _body(parts)
        except Unsupported as refused:
            self.place(refused, schema)
            raise
        except ValueError as exc:
            raise self.place(_past_valgebras_limit(exc), schema) from exc

    def compile_with_body(
        self, schema: object, among: frozenset[str] | None = None
    ) -> tuple[Validator[Any], Validator[Any]]:
        """Return ``schema``'s set and its body (`compile_body`), read in one pass.

        A branch of a ``oneOf`` is used whole and complemented both; a pass for each would
        compile a ``oneOf`` nested ``d`` levels down ``2**d`` times. A schema object of the
        document is read under its base URI, as `compile` reads one, and ``among`` is
        `compile`'s.
        """
        try:
            if isinstance(schema, dict) and (built := self._at_once(schema)) is not None:
                return built, built
            if len(self._bases) > 1:
                parts, met = self._parts(schema, among)
            else:
                parts, met = self._placed_parts(schema)
            whole = _whole(parts, met=met)
            # With no universe to meet, the two are one meet, built once.
            return whole, _body(parts) if met or not parts else whole
        except Unsupported as refused:
            self.place(refused, schema)
            raise
        except ValueError as exc:
            raise self.place(_past_valgebras_limit(exc), schema) from exc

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
        # None where no reader is asked, as for an `anyOf`, which none takes.
        named = None
        if "type" in schema:
            named = schema["type"]
            if self._beside_a_kind.issuperset(schema):
                if type(named) is str:
                    built = KINDS.get(named)
                else:
                    built = _any_of_kinds(tuple(named)) if _is_type(named) else None
                self.compiled += built is not None
                return built
        elif self._beside_none.issuperset(schema):
            self.compiled += 1
            return JSON
        elif "enum" in schema or "const" in schema:
            named = _UNTYPED
        if len(self._bases) == 1:
            return None
        if "$ref" not in schema:
            if type(named) is not str or (self.assert_format is not False and "format" in schema):
                return None
            read = self._refined if named not in _CONTAINING else self._contained
            return read(schema, named)
        if (
            not _REFERENCE_ALONE.issuperset(schema)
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

    def _contained(self, schema: dict[Any, Any], named: str) -> Validator[Any] | None:
        """Return the set of an array or object of its kind's own keywords, or None for another.

        It holds the ``type`` ``named`` and keywords of one group beside annotations, and of the
        group counting its items or keys (`_CONTAINING`), the smaller set. Each set lies inside
        the kind (`_implied`), so their meet with it is theirs alone (Frisch et al. 2008, §4.1).
        None is returned too for a value no schema may hold, which `_compile_object` refuses, and
        under a dynamic scope, which the object a compile starts at enters.
        """
        keywords, shapes, reader, counts, counter = _CONTAINING[named]
        if self._dynamic_scope or not keywords.issuperset(schema):
            return None
        for keyword, shape in shapes:
            if keyword in schema and not shape(schema[keyword]):
                return None
        self._shaped[id(schema)] = schema
        self._typed.append(_NAMED_ALONE[named])
        before = self.compiled
        try:
            built = reader(self, schema)
            if not counts.isdisjoint(schema):
                if self.compiled == before:
                    # Neither set is the larger, and `_keywords` takes them as they are written.
                    return None
                built = intersection(built, counter(self, schema))
        finally:
            self._typed.pop()
        self.compiled += 1
        return built

    def _refined(self, schema: dict[Any, Any], named: str) -> Validator[Any] | None:
        """Return the set of a schema object refining one kind of scalar, or None for another.

        It holds the ``type`` ``named`` and one refinement of it beside annotations
        (`_REFINING`), so its set is told by few values, and kept for the process by them. None is
        returned too for a value no schema may hold and for one valgebra refuses:
        `_compile_object` words both.
        """
        for keyword, keywords, reader in _REFINING.get(named, ()):
            # The first one held decides: no object of two refinements is read here.
            if keyword not in schema:
                continue
            if not keywords.issuperset(schema):
                return None
            try:
                built = reader(self, schema)
            except ValueError:
                return None
            if built is not None:
                self.compiled += 1
                self._shaped[id(schema)] = schema
            return built
        return None

    def _parts(
        self, schema: object, among: frozenset[str] | None = None
    ) -> tuple[list[object], bool]:
        """Return the sets of ``schema``'s keywords, and whether a guard reaches past JSON."""
        if schema is True:
            return [], False
        if schema is False:
            return [nothing], False
        if not isinstance(schema, dict):
            msg = f"a schema is an object or a boolean, got {type(schema).__name__}"
            raise Unsupported(msg)
        if not self._root_read:
            self._read_root()
        try:
            return self._compile_object(schema, among)
        except _DynamicScope:
            # `below` walks again itself, its readings carrying the scope each path entered.
            if self._typed or self._walking:
                raise
            self._keep_the_dynamic_scope()
            return self._parts(schema)

    def place(self, refused: Unsupported, schema: object) -> Unsupported:
        """Return ``refused``, telling where the schema object it refuses stands.

        The object is the innermost one being compiled, whose own refusal is placed first. The
        caller raises it: raised here, this frame and the exception would hold each other until
        the garbage collector ran.
        """
        if refused.location is None:
            refused.location = self._standing(schema)
        return refused

    def _standing(self, schema: object) -> str | None:
        """Return the JSON Pointer of ``schema`` from its document's root, or None for no place.

        It follows the URI and a ``#`` in a document the caller supplied. An object held at two
        places stands at the shallowest, and an object built of two others at none.
        """
        named = self._held_open.named
        roots = [(self.root, "")]
        roots += [
            (held[0], f"{uri}#")
            for uri in (key.partition("#")[0] for key in self.documents)
            if (held := self._resources.get(uri)) is not None
        ]
        for node, place in roots:
            if node is schema:
                return place
        # Each array and object, the one that holds it, and the step to it from there.
        read: list[tuple[object, int | None, object]] = [(node, None, at) for node, at in roots]
        # The list grows as it is read, the places one step further behind every nearer one, and
        # the object is told as it is reached, before what stands beside it is opened.
        for at, (node, around, step) in enumerate(read):
            if isinstance(node, dict):
                inside: Iterable[tuple[object, object]] = node.items()
            elif isinstance(node, list) and not _LEAVES.issuperset(map(type, node)):
                inside = enumerate(node)
            else:
                continue
            for key, held in inside:
                if type(held) not in _LEAVES:
                    read.append((held, at, key))
                    if held is schema:
                        return _standing_last(read)
            if named and id(node) in named:
                read.append((named[id(node)][1], around, step))
                if read[-1][0] is schema:
                    return _standing_last(read)
        return None

    def _read_root(self) -> None:
        """Refuse a document this compiler does not read, and record one it does.

        Read as draft 2020-12, an older document asserts what its draft ignores, the siblings of
        a ``$ref`` and the keywords later drafts added, and so does an older schema inside one.
        Whatever reads the document asks this first, a part of it or a location in it as the
        root itself, and once: the document is fixed for the compiler's life.
        """
        root = self.root
        if not self.nesting_read:
            if (draft := older(root)) is not None:
                raise Unsupported(_through_upgrade(draft))
            if _check_nesting(root) and _written_from(root) is None:
                msg = (
                    "a document naming an older draft inside is read through "
                    "`upgrade(document, None)` first, as `compile_schema` reads it"
                )
                raise Unsupported(msg)
        named = root.get("$schema", DRAFT) if isinstance(root, dict) else DRAFT
        if named != DRAFT and not _is_this_draft(named):
            msg = (
                f"$schema {named!r}: this dialect is not supported; "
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
        self._alike, self._exact, self._parted = {}, {}, {}
        if not self._indexed:
            self._index(self.root)

    def _compile_object(
        self, schema: dict[Any, Any], among: frozenset[str] | None = None
    ) -> tuple[list[object], bool]:
        self.compiled += 1
        read = _checked(schema)
        self._shaped[id(schema)] = schema
        if len(self._typed) >= MAX_SCHEMA_DEPTH:
            # Python's recursion stops a few hundred levels down with no keyword to name.
            # valgebra's own limit bounds the sets it builds; the same bound on the
            # schema's nesting keeps this walk inside Python's.
            msg = f"the schema nests past {MAX_SCHEMA_DEPTH} levels, valgebra's depth limit"
            raise Unsupported(msg)
        own = None
        if "type" in schema:
            named = schema["type"]
            own = _NAMED_ALONE[named] if isinstance(named, str) else frozenset(named)
        parts: list[object] = []
        self._typed.append(among if own is None else own)
        self._escaped.append(False)
        base = _within(self._bases[-1], schema) if "$id" in schema else self._bases[-1]
        self._bases.append(base)
        # A resource setting a dynamic anchor enters the dynamic scope, where one is kept.
        entered = self._dynamic_scope and base in self._dynamic_in
        if entered:
            self._scope.append(self._entering(base))
        try:
            self._keywords(schema, read, parts)
        finally:
            self._typed.pop()
            self._bases.pop()
            if entered:
                self._scope.pop()
            escaped = self._escaped.pop()
        # Every compiled subschema lies inside the universe, and so do the sets that `oneOf`,
        # `if` and `$ref` build of them. A keyword's guard, `~kind | refined`, reaches past it,
        # and so do the complement that is a `not` and a branch of `allOf` or `anyOf` holding
        # either (`escape`). The universe is met
        # there alone, and only where no `type`, `enum` or `const` pins the kind: anywhere
        # else the meet is the same set, with a recursive term every question about it
        # would carry.
        if own is not None:
            return _implied(self, parts, schema, own), False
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
                    if self._reads_recursion(keyword):
                        raise Unsupported(_no_recursion(keyword, schema[keyword]))
                elif keyword == "additionalItems" and "prefixItems" in schema:
                    # Beside an `items` that is one schema, or none, every draft ignores it. The
                    # author of one beside `prefixItems` meant the items past the prefix.
                    msg = (
                        "keyword 'additionalItems' beside 'prefixItems': draft 2020-12 has 'items'"
                    )
                    raise Unsupported(msg)
                else:
                    # An annotation, as `ignored_keywords` lists it, wherever the document holds it.
                    self._annotates(keyword)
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

    def _annotates(self, keyword: str) -> None:
        """Read ``keyword`` as an annotation beside every ``type`` from here on (`_at_once`)."""
        if not isinstance(self._beside_a_kind, set):
            # Copied by the first, since most documents hold none.
            self._beside_a_kind = set(self._beside_a_kind)
        self._beside_a_kind.add(keyword)

    def _reads_recursion(self, keyword: str) -> bool:
        """Return whether a recursion keyword not read here may mean something in the documents.

        A ``$recursiveAnchor`` off the root of a resource is read by a ``$recursiveRef`` whose
        own resource sets one on its root alone (draft 2019-09, section 8.2.4.2.2): where none
        does, each names the root of its resource and no anchor.
        """
        if keyword == "$recursiveAnchor" and isinstance(keyword, _Older):
            return self.dynamic_anchors("") > 0
        return True

    def all_of(self, schemas: Iterable[object]) -> list[Validator[Any]]:
        """Return the set each of ``schemas`` adds to the meet, the largest first (`_keywords`)."""
        built: list[Validator[Any]] = []
        largest = 0
        for schema in schemas:
            before = self.compiled
            built.append(self.applied(schema))
            if (size := self.compiled - before) > largest:
                largest = size
                built.insert(0, built.pop())
        return built

    def applied(self, schema: object) -> Validator[Any]:
        """Return the set of a schema the one being compiled applies to the instance itself.

        A branch of ``allOf`` or ``anyOf`` is such a schema. The set is the meet of its
        keywords alone (`compile_body`), read under the types around it (`confined`): the
        schema applying it is met with the universe, once for every one it applies, since a
        meet with the universe distributes over their union (`escape`).
        """
        try:
            if isinstance(schema, dict) and (built := self._at_once(schema)) is not None:
                if built is not JSON:
                    return built
                self.escape()
                return anything
            parts, met = self._parts(schema, self.confined)
            if met or not parts:
                self.escape()
            return _body(parts)
        except Unsupported as refused:
            self.place(refused, schema)
            raise
        except ValueError as exc:
            raise self.place(_past_valgebras_limit(exc), schema) from exc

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
        holding = opaque(_KINDS[keyword.kind], lambda one: keyword.holds(one, held), name)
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
            return self.guard("string", written(name))
        if isinstance(name, str) and name in PREDICATES:
            self.opaque.add(f"format {name}")
            return self.guard("string", _asked(name))
        msg = f"keyword 'format' holds {name!r:.60}, which is not asserted here"
        raise Unsupported(msg)

    def ref(self, reference: str, *, dynamic: bool = False) -> Validator[Any]:
        """Return the set a reference names, resolved against the base URI it sits under.

        A target that reaches itself through references is a `valgebra.recursive` fixpoint;
        any other is compiled in place. Each fixpoint is a definition, and valgebra admits
        128 in one set, so the 200 `$defs` a generated schema may carry are compiled
        inline, not as 200 definitions. A ``dynamic`` reference names what `dynamic_target`
        returns, and it reaches itself where some scope may lead it back (`_named_under`).

        A set is kept for reuse only when it holds no placeholder of a fixpoint still being
        built: the placeholder stands for its fixpoint inside that fixpoint's builder alone,
        and a set built around one means something else, or nothing, anywhere else. Under the
        dynamic scope it is kept for the scope it is compiled in, the one entering the
        target's own resource, as `_compile_object` enters it.
        """
        if dynamic:
            node, around = self.dynamic_target(reference)
        else:
            node, around = self._locate(reference, self._bases[-1])
        scope = self._entering(_within(around, node)) if self._dynamic_scope else ()
        target: _Key = ((id(node), around), scope)
        by_predicate = self.by_predicate
        # A set named again was compiled under what its own compile read.
        if target in self._done:
            self.compiled += self._sizes[target]
            self._deep = max(self._deep, self._tested.get(target, 0))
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
        deep, self._deep = self._deep, 0
        reads = self.by_clauses_read, self.by_predicate_read
        if self._reaches_itself(node, around):
            # A closure here would make each local it holds a cell, dearer to read on every call.
            build = functools.partial(self._compile_at, node, around)
            built = self._fixpoint(target, build, reference)
        elif by_predicate:
            built = self._checked_at(node, around, target)
        else:
            built = self._compile_at(node, around)
        self._sizes[target] = self.compiled - before
        if self._deep:
            self._tested[target] = self._deep
        self._deep = max(self._deep, deep)
        if needs := frozenset(self._used[mark:]):
            self._scoped[target] = (built, needs)
            return built
        self._done[target] = built
        if self.by_clauses_read == reads[0]:
            self._alike[target] = kept = (node, built, self._sizes[target])
            if self.by_predicate_read == reads[1] and not by_predicate:
                self._exact[target] = kept
        return built

    def _fixpoint(
        self, key: _Key, build: Callable[[], Validator[Any]], reference: str | None = None
    ) -> Validator[Any]:
        """Return the `valgebra.recursive` fixpoint of what ``build`` returns while ``key`` is open.

        A refusal names the ``reference``, or the keyword ``key`` holds. One that reaches itself
        with no step into the value between is refused, for checking it would not end (Attouche
        et al. 2024, Def. 1). Draft 2020-12, section 9.4.1, leaves such a schema undefined.
        """

        def body(this: Validator[Any]) -> Validator[Any]:
            self._open[key] = this
            try:
                return build()
            finally:
                del self._open[key]

        mark = len(self._used)
        try:
            built = recursive(body)
        except Unsupported:
            raise
        except ValueError as exc:
            named = key[-1] if reference is None else f"$ref {reference!r}"
            msg = f"{_PAST_VALGEBRAS_LIMIT}: {named}: {exc}"
            if str(exc).startswith(_UNGUARDED):
                msg = f"{named} reaches itself at one instance, with no property or item between"
            raise Unsupported(msg) from exc
        finally:
            # Sets built around this fixpoint's placeholder mean nothing once it closes.
            self._scoped = {
                t: (v, needs) for t, (v, needs) in self._scoped.items() if key not in needs
            }
        # The fixpoint closes over its own placeholder; what it leaves open is the rest.
        self._used[mark:] = [t for t in self._used[mark:] if t != key]
        return built

    def _checked_at(self, schema: object, base: str, target: _Key) -> Validator[Any]:
        """Return the values of ``schema``, under ``base``, as a predicate over its own set.

        The set is the one a compile before this one built of ``target``, where one did
        (`replace`). It holds no placeholder of a fixpoint being built, which a target naming
        its way back to one is.
        """
        self.opaque.add("$ref")
        if (kept := self._exact.get(target)) is None:
            built = self._compile_at(schema, base)
        else:
            built, self._deep = kept[1], self._tested.get(target, 0)
            self.compiled += kept[2]
        self._deep += 1
        asked = _shared(_in_it, (built,), (), deep=self._deep - 1)
        return intersection(JSON, opaque(object, asked, "$ref"))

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

    def dynamic_target(self, reference: str, base: str | None = None) -> tuple[object, str]:
        """Return the schema a ``$dynamicRef`` names, with the base URI around it.

        It resolves as ``$ref`` does, and where that target sets a ``$dynamicAnchor`` of the
        fragment's name, the scope's binding of the name replaces it (draft 2020-12, section
        8.2.3.2). A name at most one schema object of every document sets needs no scope.

        The empty name is the one `upgrade` writes for draft 2019-09's ``$recursiveAnchor``,
        and its ``$recursiveRef``, ``"#"``, the one reference that reads it.
        """
        node, around = self._locate(reference, self._bases[-1] if base is None else base)
        name = unquote(reference.partition("#")[2])
        if not (isinstance(node, dict) and node.get("$dynamicAnchor") == name):
            return node, around
        if self.dynamic_anchors(name) <= 1 or not (name or reference == "#"):
            return node, around
        if not self._dynamic_scope:
            raise _DynamicScope
        binding = dict(self._scope[-1]).get(name)
        if binding is None:
            return node, around
        bound, outside = self._bound[binding]
        if (_within(outside, bound), name) in self._claimed_twice:
            msg = (
                f"$dynamicRef {reference!r} reaches an anchor two schema objects of one "
                "resource set"
            )
            raise Unsupported(msg)
        return bound, outside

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
        mark, deep, self._deep = len(self._used), self._deep, 0
        read = [self.compile_closed(schema) for schema in schemas]
        sets = [built for built, _ in read]
        inside, self._deep = self._deep, max(self._deep + 1, deep)
        if len(self._used) == mark:
            return _shared(test, tuple(sets), beside, deep=inside), sets
        # The placeholder's fixpoint may hold this very test.
        made = _asked_once(test(lambda: [get() for _, get in read], *beside))
        if (source := self._source(schemas)) is not None:
            made = _SHARED.setdefault((test, source, beside), made)
        return made, sets

    def _source(self, schemas: Sequence[object]) -> tuple[object, ...] | None:
        """Return all that the sets of ``schemas`` are read from here, or None where it is not told.

        A schema's set is read from its text, the base URI around it, the formats that assert,
        and the schema each reference in it names, read the same way. So two of one source are one
        set, whatever else their documents hold. Each reference stands beside what it names: two
        documents may hold the same schemas and name them the other way round. A ``$dynamicRef``
        under the dynamic scope reads every resource entered, a registered keyword asks the
        caller's code, and no text tells an older draft's ``contains`` from draft 2020-12's, so
        a set read with any of the three has no source told here.
        """
        if self._dynamic_scope or self.keywords or self._held_open.uncounted:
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
            for _, reference, around in _references(node, base):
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
        ``$schema``, as a meta-schema declares one, is a name. A resource inside this one is
        asked where it is compiled, since it may declare another (section 9.3.2).
        """
        if resource is self.root:
            return True
        stack: list[object] = [resource]
        while stack:
            here = stack.pop()
            if isinstance(here, dict) and (here is resource or "$id" not in here):
                named = here.get("$schema", DRAFT)
                if named != DRAFT and not _is_this_draft(named):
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
        dialect through `upgrade`, as each schema of another inside it is; one this compiler
        does not read is refused only where a reference names it. The document compiled names
        its own URI, as it does before the index is built, and a supplied document at that URI
        is not read: section 9.1.1 makes the root's ``$id`` its canonical URI, and `jsonschema`
        resolves the same way. ``docs/conformance.md`` records why no error is raised for a URI
        two documents claim.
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
            if "contentSchema" in node:
                stack.append((node["contentSchema"], base, document))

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

    def evaluations(self, schema: dict[str, Any], keyword: str) -> list[Case]:
        """Return the cases a schema object being compiled evaluates on, for its ``keyword``.

        What ``unevaluated*`` reads is what the keywords beside it and the in-place
        subschemas that succeed evaluate at the instance (draft 2020-12, section 11), and
        which of those succeed depends on the instance. Each case is the sets an instance of
        it is in, and what is evaluated there. The schema itself holds on every case, so what
        ``allOf`` and a ``$ref`` apply evaluates on each (`_always`), and only a keyword that
        applies one of several is a choice: ``anyOf`` the branches that hold, ``oneOf`` the one,
        ``if`` holding with ``then`` or failing with ``else``, a ``dependentSchemas`` entry its
        key present or not. The choices multiply; ``not`` evaluates nothing.

        An instance may be in several cases, and any two of them are covered by a third: it is
        in that one too, which evaluates what either does (Attouche et al. 2026, Def. 10).
        Through cases so covered, each evaluating what it states, ``unevaluated*`` is pushed
        exactly (Attouche et al. 2026, Def. 11, §6.6): one holding on any case holds on the
        covering one, so the union is exact. ``if`` is the exception, its two outcomes
        evaluating apart, so each states its own. A ``$ref`` that reaches itself at one instance
        and more than `_EVALUATION_CASES` cases are refused, since eliminating ``unevaluated*``
        can need an exponentially larger schema (Attouche et al. 2026, Thm. 1).
        """
        return self._cases(schema, self._bases[-1], _Evaluating(keyword, schema))

    def unevaluated(
        self,
        schema: dict[str, Any],
        keyword: str,
        read: Callable[[Compiler, dict[str, Any]], Validator[Any]],
    ) -> Validator[Any]:
        """Return the set ``read`` returns of ``schema``, that of its ``unevaluated*`` ``keyword``.

        ``read`` compiles the sets of each case (`evaluations`), and a reference read there may
        lead back to ``schema``. The keyword's set is then a fixpoint, a definition of its own
        as unnesting gives the schema holding one (Attouche et al. 2026, §6.6), and inside
        itself it is the fixpoint's placeholder. That is found where the same reading begins
        again with no fixpoint opened since: from there on it would never end. A fixpoint opened
        since ends it, so most schemas are read once, and with no definition of their own. Once
        one is found, each is cut where its reading begins again: definitions naming each other
        in a ring are read in each other's fixpoints, twice as many ways with every one.

        Fixpoints that hold each other are built again inside each, and the set doubles with
        every one, so more than `_HELD` are refused at the first way through them.
        """
        if not self._located:
            # No reference was read, so none led here: the next reading of ``schema`` tells.
            return read(self, schema)
        key: _Key = ((id(schema), self._bases[-1]), self._scope[-1], keyword)
        unnested = () if self._opened is None else self._opened.unnested
        if key not in unnested:
            reading, around = (key, len(self._open)), self._reading
            if reading in around or (unnested and key in dict(around)):
                raise _HoldsItself(key)
            mark, before = len(self._used), self.compiled
            self._reading = (*around, reading)
            try:
                return read(self, schema)
            except _HoldsItself as signal:
                if signal.args != (key,):
                    raise
                # What the reading left half done is done again.
                del self._used[mark:]
                self.compiled = before
                self._held_open.unnested.add(key)
            finally:
                self._reading = around
        if key in self._open:
            self._used.append(key)
            return self._open[key]
        if key in self._scoped:
            built, needs = self._scoped[key]
            self._used.extend(needs)
            self.compiled += self._sizes[key]
            self._deep = max(self._deep, self._tested.get(key, 0))
            return built
        if sum(len(opened) == len(key) for opened in self._open) == _HELD:
            msg = f"unevaluated* holds itself through more than {_HELD} schema objects"
            raise Unsupported(msg)
        mark, before = len(self._used), self.compiled
        deep, self._deep = self._deep, 0
        built = self._fixpoint(key, functools.partial(read, self, schema))
        self._sizes[key] = self.compiled - before
        if self._deep:
            self._tested[key] = self._deep
        self._deep = max(self._deep, deep)
        self._scoped[key] = built, frozenset(self._used[mark:])
        return built

    def _cases(self, schema: object, here: str, reading: _Evaluating) -> list[Case]:
        """Return the cases of ``schema`` where it holds: one of each of its choices."""
        done, choices = self._always(schema, here, reading)
        cases: list[Case] = [([], done)]
        for options in choices.values():
            cases = _product(cases, options)
        return cases

    def _always(self, schema: object, here: str, reading: _Evaluating) -> _Applied:
        """Return what ``schema`` evaluates wherever it holds, and the choices it makes there.

        ``allOf`` and a reference apply their subschemas wherever the schema holds, so what
        those evaluate joins what it does, and their choices are among its own. A reference's
        target is read once for one ``unevaluated*`` (Attouche et al. 2026, §6.5), and a choice
        reached by two ways is one, so definitions that share a base cost what they hold and
        not the ways to it.
        """
        if not isinstance(schema, dict):
            return _NOTHING_APPLIED
        # A resource entered on the way to a `$dynamicRef` is in its scope here too.
        entered = self._dynamic_scope and here in self._dynamic_in
        if entered:
            self._scope.append(self._entering(here))
        try:
            done = self._evaluated_beside(schema, here, reading)
            choices: dict[int, list[Case]] = {}
            held = [self._always(n, _within(here, n), reading) for n in schema.get("allOf", ())]
            held += [
                self._always_named(keyword, schema[keyword], here, reading)
                for keyword in ("$ref", "$dynamicRef")
                if isinstance(schema.get(keyword), str)
            ]
            for other, theirs in held:
                done |= other
                choices |= theirs
            for options in self._choices(schema, here, reading):
                if options != [_NOTHING]:
                    choices[id(options)] = options
        except (TypeError, IndexError):
            # A subschema is read here before it is compiled, so what no schema may hold is
            # refused here too: by a clause, which costs nothing where nothing is raised, and
            # not by a check of each keyword, which costs 0.5% of a compile.
            try:
                _checked(schema)
            except Unsupported as refused:
                self.place(refused, schema)
                raise
            raise
        except Unsupported as refused:
            self.place(refused, schema)
            raise
        else:
            return done, choices
        finally:
            if entered:
                self._scope.pop()

    def _always_named(
        self, keyword: str, reference: str, here: str, reading: _Evaluating
    ) -> _Applied:
        """Return `_always` of the schema a reference names, read the first time it is named."""
        if keyword == "$dynamicRef":
            node, around = self.dynamic_target(reference, here)
        else:
            node, around = self._locate(reference, here)
        key = ((id(node), around), self._scope[-1])
        if key in reading.named:
            if (found := reading.named[key]) is None:
                msg = f"$ref {reference!r} reaches itself at one instance beside unevaluated*"
                raise Unsupported(msg)
            return found
        reading.named[key] = None
        found = reading.named[key] = self._always(node, _within(around, node), reading)
        return found

    def _choices(
        self, schema: dict[str, Any], here: str, reading: _Evaluating
    ) -> Iterator[list[Case]]:
        """Yield the cases of each keyword of ``schema`` that applies one of several schemas."""

        def inside(node: object) -> list[Case]:
            return self._cases(node, _within(here, node), reading)

        def holding(node: object) -> list[Case]:
            held = self._compile_at(node, here)
            return [([held, *conds], done) for conds, done in inside(node)]

        if isinstance(branches := schema.get("anyOf"), list):
            yield _some_of([holding(node) for node in branches])
        if isinstance(branches := schema.get("oneOf"), list):
            yield _one_of_cases([case for node in branches for case in holding(node)])
        if "if" in schema:
            # An absent branch evaluates nothing, as every schema that is no object does.
            failing = complement(self._compile_at(schema["if"], here))
            otherwise = [([failing, *conds], done) for conds, done in inside(schema.get("else"))]
            yield _one_of_cases(
                [*_product(holding(schema["if"]), inside(schema.get("then"))), *otherwise]
            )
        for _, key, node in _dependent_schemas_of(schema):
            held = has(_field(key))
            yield _one_of_cases(
                [*(([held, *conds], done) for conds, done in inside(node)), _NOTHING]
            )

    def _evaluated_beside(
        self, schema: dict[str, Any], here: str, reading: _Evaluating
    ) -> Evaluated:
        """Return what a schema object's own keywords evaluate, beside its subschemas.

        An ``unevaluated*`` evaluates what it reads only for a schema around this one, so not
        for the one being compiled. Keys tell nothing of items, nor items of keys, so what the
        keyword being read does not ask is left out. The items an older draft's ``contains``
        finds are not evaluated by it.
        """
        every = reading.keyword in schema and schema is not reading.around
        if reading.keyword == "unevaluatedProperties":
            return Evaluated(
                names=frozenset(schema.get("properties", {})),
                patterns=frozenset(schema.get("patternProperties", {})),
                every_key=every or "additionalProperties" in schema,
            )
        contains = schema.get("contains")
        if contains is not None and _is_older(schema, "contains"):
            contains, self._held_open.uncounted = None, True
        return Evaluated(
            prefix=len(schema.get("prefixItems", [])),
            every_item=every or "items" in schema,
            contained=() if contains is None else (self._compile_at(contains, here),),
        )

    def _reaches_itself(self, node: object, around: str) -> bool:
        """Return whether a reference inside ``node`` leads back to it, through any others.

        Every reference string in a subtree counts, at any depth, so a target inside a subtree a
        reference names is reached too. A string that only looks like a reference, inside an
        `enum`, makes a target recursive that is not: the fixpoint it then gets denotes the same
        set.
        """
        key = (id(node), around)
        if key not in self._recursive:
            # Most definitions name no other, or themselves and ones answered already, and need
            # no walk.
            itself, named = False, self._named_under(node, around)
            for target, base in named:
                name = (id(target), base)
                if name == key:
                    itself = True
                elif name not in self._recursive:
                    self._read_cycles(key, named)
                    break
            else:
                self._recursive[key] = itself
        return self._recursive[key]

    def _read_cycles(self, start: _Target, named: _Named) -> None:
        """Record of ``start``, and each target its references lead to, whether it reaches itself.

        ``named`` is what its own references name. One depth-first walk answers for them all, by
        the strongly connected components of the graph of references: a target reaches itself
        where its component holds another, or where it names itself. ``path`` holds the targets
        of the components still open, each at its ``place``, and ``back`` the first place its
        references lead back to. A component closes at the target leading back to no earlier
        one, and is the path from there on.
        """
        answered = self._recursive
        path, place, back = [start], {start: 0}, {start: 0}
        looping: set[_Target] = set()
        walk = [(start, iter(named))]
        while walk:
            at, rest = walk[-1]
            for node, around in rest:
                key = (id(node), around)
                if key in answered:
                    continue
                if key in place:
                    looping.add(key)
                    back[at] = min(back[at], place[key])
                elif inside := self._named_under(node, around):
                    place[key] = back[key] = len(path)
                    path.append(key)
                    walk.append((key, iter(inside)))
                    break
                else:
                    answered[key] = False
            else:
                walk.pop()
                first = place[at]
                if back[at] < first:
                    outer = walk[-1][0]
                    back[outer] = min(back[outer], back[at])
                else:
                    answered.update(dict.fromkeys(path[first:], at in looping))
                    del path[first:]

    def replace(self, *, by_clauses: bool, by_predicate: bool) -> Compiler:
        """Return a compiler of this root, reading keys and definitions as the two flags say.

        It reads the documents, the registered keywords and ``format`` as this one does, and
        keeps what this one read of the document: whether the root's draft and nesting passed,
        and whether each target reaches itself. Each is read from the root and the documents
        alone, and ``by_clauses`` and ``by_predicate`` change how keys and definitions compile,
        none of them.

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
        # What `_read_root` and `_reaches_itself` read.
        again._recursive = self._recursive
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
        again._exact, again._tested = self._exact, dict(self._tested)
        again.opaque = set(self.opaque)
        again.patterns = {text: set(named) for text, named in self.patterns.items()}
        return again

    def _named_under(self, node: object, base: str) -> _Named:
        """Return each schema a reference in ``node``'s subtree names, with the base around it.

        Each is listed once, and asked of each target once a compile. A ``$dynamicRef`` whose
        target sets the anchor it names is listed with every schema setting that anchor, any of
        which a dynamic scope may bind (Attouche et al. 2024, Def. 2). A reference that names
        nothing is left to be refused where it is compiled.
        """
        named: _Named = []
        for keyword, reference, around in _references(node, base):
            try:
                target = self._locate(reference, around)
            except Unsupported:
                found: _Named = []
            else:
                found = [target]
                if keyword == "$dynamicRef":
                    found += self._bindings(reference, target[0])
            named += found
        return named

    def _bindings(self, reference: str, node: object) -> _Named:
        """Return each schema a scope may bind a ``$dynamicRef`` naming ``node`` to.

        An anchor and another resource are located in the index, so the document's own root,
        named by ``#``, is alone read before it. Every schema of the document lies inside that
        root, so what a scope binds in its place reaches nothing the root does not.
        """
        name = unquote(reference.partition("#")[2])
        if not (isinstance(node, dict) and node.get("$dynamicAnchor") == name):
            return []
        return [anchors[name] for anchors in self._dynamic_in.values() if name in anchors]

    def resolve(self, reference: str, *, within: object = None) -> object:
        """Return the schema a reference names, or raise `Unsupported`.

        The reference resolves against the base URI of ``within``, the schema object of the
        document holding it, as a ``$ref`` resolves against its own schema object's (draft
        2020-12, section 8.2.3.1): under an embedded resource, ``#/$defs/x`` names that
        resource's. With no ``within``, or one the document does not hold or holds under two
        bases, it resolves against the root's, as a pointer from the root, an anchor and an
        absolute URI read.
        """
        if not self._root_read:
            self._read_root()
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
        if not self._root_read:
            self._read_root()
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
        if not self._root_read:
            self._read_root()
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
        others' out (Attouche et al. 2024, §4.3). Where each branch lists constants for a key, the
        ones that hold the value's are read, and one schema object two of them lead to is named at
        the first location. A key the object lacks is named by the
        ``required`` or ``dependentRequired`` asking for it, one refused as it stands by
        ``propertyNames`` or ``unevaluatedProperties``, and a value no schema admits by the
        applicator of its ``false``. Where none is found there, the value is a part of one read
        whole, by a ``const`` or an ``enum`` listing an object or an array or by an
        ``unevaluated*`` holding a schema, and the ones that refuse the nearest such value are
        named, as the location of a ``const`` is its own whatever differs inside it. A failure no
        keyword made, as one valgebra reports of a
        branch that does not apply, is named by none, and the list is empty.
        """
        sites = self._sites(instance, tuple(path), _Asked())
        failed = [*self._refusing(sites), *self._missing(sites, path)]
        return failed or self._refusing_around(sites)

    def _sites(
        self, instance: object, path: tuple[object, ...], asked: _Asked
    ) -> Sequence[tuple[_Site, int]]:
        """Return each schema object read on the way to ``path``, and the steps left at it."""
        if not self._root_read:
            self._read_root()
        asked.path, asked.sites, asked.entered = path, [], None
        self._apply(_Site(self.root, "", "", None, instance), path, asked)
        return asked.sites

    def _refusing(
        self, sites: Sequence[tuple[_Site, int]], among: frozenset[str] | None = None
    ) -> Iterator[tuple[str, str]]:
        """Yield each keyword that refuses the value a path ends at, of ``among`` where given."""
        for site, left in sites:
            if left:
                continue
            if isinstance(site.node, dict):
                if among is None:
                    asked = [name for name in site.node if name not in _REFUSING_NONE]
                else:
                    asked = [name for name in site.node if name in among]
                if asked[1:]:
                    asked.sort(key=_place)
                for keyword in asked:
                    if self._refuses(site, keyword):
                        yield keyword, f"{site.where}/{_escaped(keyword)}"
            elif among is None and site.node is False and site.by:
                yield site.by.partition("/")[0], site.where

    def _missing(
        self, sites: Sequence[tuple[_Site, int]], path: Sequence[object]
    ) -> Iterator[tuple[str, str]]:
        """Yield each keyword that refuses the value around a path's last step for that step."""
        for site, left in sites:
            if left == 1:
                yield from self._step_failed(site, path[-1])

    def _refusing_around(self, sites: Sequence[tuple[_Site, int]]) -> list[tuple[str, str]]:
        """Return each keyword that refuses the nearest value read whole around a path's end."""
        for nearest in sorted({left for _, left in sites if left}):
            failed = [
                (keyword, f"{site.where}/{keyword}")
                for site, left in sites
                if left == nearest
                for keyword in _READING_WHOLE
                if keyword in site.node and self._refuses(site, keyword)
            ]
            if failed:
                return failed
        return []

    def located(self, failure: Mapping[str, object], instance: object) -> dict[str, object]:
        """Return a failure valgebra reports, with the keyword that made it and its location.

        The failure gains ``keyword`` and ``keywordLocation``, the first of `keywords_failed`
        at its ``path`` its code is of, or the first of all, as JSON Schema's output names an
        error (draft 2020-12, section 12.3),
        the location a JSON Pointer from the root, the empty pointer the root itself; a
        failure no keyword is found for gains neither. A failure whose code no schema makes
        gains neither without a search: a value nested past the walk's bound, one holding
        itself, one changed while the walk read it, and a document the parser refused before
        any schema saw it, each valgebra's walk or parser reports, and a keyword read on the
        value again would name one that did not make it. Every other key is valgebra's.

        A failure of ``uniqueItems`` is told by the first item equal to one before it, their two
        places in ``repeated`` and at the end of the message: ``expected a list that repeats no
        item, got ['a', 'b', 'a'], whose items 0 and 2 are equal``. Its code is
        ``predicate_failed`` whichever value repeats, where valgebra's is of the part of the set
        that refuses the list first.

        A failure of a union is located in the branch that makes it when checked alone, the first
        of them where several do. Where branches list different constants for the value it is on
        and none holds it, a tag of no branch, it is located at the union, as ``/oneOf``: no one
        branch's constants are all it asks. `failures` reads a whole refusal, which tells the
        branches apart and tells a conditional by the side it picks.
        """
        out = dict(failure)
        if failure.get("code") in _NO_KEYWORD:
            return out
        path = failure.get("path")
        steps = path if isinstance(path, tuple) else ()
        asked = _Asked((failure,))
        self._sites(instance, steps, asked)
        return self._keyworded(out, steps, asked)

    def failures(
        self, error: ValidationError, instance: object, *, limit: int | None = None
    ) -> list[dict[str, object]]:
        """Return the failures of a refusal `located`, a conditional told by the side it picks.

        ``error`` is what a set of this compiler's raised of ``instance``. A set holds no order
        between the two sides of an ``if``, so valgebra reports ``{"mode": "slow", "speed": 0.8}``
        by the nearer one, that ``mode`` is not ``"fast"``, where the schema applies ``else`` and
        its bound on ``speed`` is what the value breaks (draft 2020-12, section 10.2.2). A failure
        of the side not picked is no keyword's: the failures of the side picked take its place,
        as valgebra reports them of that side alone, their paths and messages from the root.

        The branch of a union a failure is of is read off the whole report, where `located` has
        one failure to tell it by. Each failure is told once, and ``limit`` bounds how many are.
        """
        return self._reported(error.errors, instance, "", limit)

    def _reported(
        self,
        failures: Sequence[Mapping[str, Any]],
        instance: object,
        within: str,
        limit: int | None,
    ) -> list[dict[str, object]]:
        """Return `failures` of one report, its conditionals the ones ``within`` a location."""
        asked = _Asked(failures, whole=True)
        out: dict[_Failed, dict[str, object]] = {}
        read: set[tuple[str, tuple[object, ...]]] = set()
        for failure in failures:
            if limit is not None and len(out) >= limit:
                break
            named = path, _ = self._named(failure)
            if failure.get("code") in _NO_KEYWORD:
                out.setdefault(named, dict(failure))
                continue
            sites = self._sites(instance, path, asked)
            one = self._keyworded(dict(failure), path, asked)
            sides = [*self._sides(sites, one.get("keywordLocation"), within)]
            if not sides:
                out.setdefault(named, one)
            for site, left, branch in sides:
                at, side = path[: len(path) - left], f"{site.where}/{branch}"
                if (side, at) not in read:
                    read.add((side, at))
                    refused = self._refusal(site, branch, site.node[branch], limit)
                    made = [_placed(one, at) for one in refused]
                    for one in self._reported(made, instance, side, limit):
                        out.setdefault(self._named(one), one)
        return [*out.values()][:limit]

    def _sides(
        self, sites: Sequence[tuple[_Site, int]], location: object, within: str
    ) -> Iterator[tuple[_Site, int, str]]:
        """Yield each conditional a failure is of, the steps left at it, and the side it picks.

        A failure a keyword made is of the outermost side it was made in, and one no keyword made
        may be of each side that refuses its value, but for the ones inside another.
        """
        told: tuple[str, ...] = ()
        for site, left in sites:
            node, base, where, _, value = site
            if not isinstance(node, dict) or not where.startswith(within) or where.startswith(told):
                continue
            if "if" not in node or (branch := self._picked(site)) is None:
                continue
            side = f"{where}/{branch}"
            inside = location is None or f"{location}/".startswith(f"{side}/")
            if inside and self._holds(node, branch, node[branch], base, value) is False:
                told = (*told, side)
                yield site, left, branch

    def _keyworded(
        self,
        failure: dict[str, object],
        steps: tuple[object, ...],
        asked: _Asked,
    ) -> dict[str, object]:
        """Return a failure with the keyword of ``asked.sites`` that made it, as `located` does."""
        sites = asked.sites
        # Two keywords that fail at one place make a failure each, told by its code, so the ones
        # that make this code are asked first, and the rest where none of them refuses.
        made = next(self._refusing(sites, _OF_CODE.get(failure.get("code"))), None)
        if made is None:
            made = next(itertools.chain(self._refusing(sites), self._missing(sites, steps)), None)
        if made is None:
            made = next(iter(self._refusing_around(sites)), None)
        if made and asked.several:
            made = self._of_no_branch(sites) or made
        if made is not None:
            failure["keyword"], failure["keywordLocation"] = made
            if made[0] == "uniqueItems":
                around = (site.value for site, _ in sites if f"{site.where}/uniqueItems" == made[1])
                _repeat_told(failure, next(around))
            walked = self._walked(made[1])
            if walked[1] is not None:
                failure["absoluteKeywordLocation"] = walked[1]
        return failure

    def _of_no_branch(self, sites: Sequence[tuple[_Site, int]]) -> tuple[str, str] | None:
        """Return the union several branches of which list constants for a value none holds.

        None where the ones that refuse it list the same, so each asks what the union does, or
        stand in no union. A location goes through a union by its keyword and a branch's number,
        and through a property of that name by the name and a keyword.
        """
        refusing: list[list[str]] = []
        asked: set[frozenset[object]] = set()
        for site, left in sites:
            if left or not isinstance(site.node, dict):
                continue
            if (listed := _spelled_out(site.node)) is not None:
                values = frozenset(map(json_key, listed))
                if json_key(site.value) not in values:
                    refusing.append(site.where.split("/"))
                    asked.add(values)
        if len(asked) > 1:
            for at, steps in enumerate(zip(*refusing, strict=False)):
                if len({*steps}) > 1:
                    keyword, branch = refusing[0][at - 1 : at + 1]
                    if keyword in ("anyOf", "oneOf") and branch.isdecimal():
                        return keyword, "/".join(refusing[0][:at])
                    return None
        return None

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
        if not self._root_read:
            self._read_root()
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
                    if key in _ONE or key == "contentSchema":
                        pending.append((value, base))
                    elif key in _MAP and isinstance(value, dict):
                        pending += [(v, base) for v in value.values()]
                    elif key in _LISTS and isinstance(value, list):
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
            named = self._held_open.named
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
                if (read := named.get(id(node), (node, node))[1]) is not node:
                    pending.append((read, base, pointer, False))
                for key, value in node.items():
                    at = f"{pointer}/{_escaped(key)}"
                    if schema and (key in _ONE or key == "contentSchema"):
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

    def _apply(self, site: _Site, path: tuple[object, ...], asked: _Asked) -> None:
        """Add each schema object on the way to ``path`` to `_Asked.sites`, and the steps left.

        The steps left name the value, so an object's answers are the same wherever it is met with
        as many left under one base: each is read once, at the first location it is met at,
        however many branches and references lead to it.

        The failures of the ones with none left, on the value at ``path``, are the site's own, and
        a schema that is ``true`` or ``false`` is added there alone.

        A path most often leads down a chain, one schema object below another, and a chain meets
        none twice: what was read is kept from the first object that leads to several.
        """
        while isinstance(node := site.node, dict):
            left, base, entered = len(path), site.base, asked.entered
            if entered is not None:
                read = id(node), base, left
                if read in entered:
                    return
                entered.add(read)
            if "$id" in node:
                site = site._replace(base=_within(base, node))
            asked.sites.append((site, left))
            if not _APPLIED_IN_PLACE.isdisjoint(node):
                if entered is None:
                    asked.entered = {(id(node), base, left)}
                for child in self._in_place(site, path, asked):
                    self._apply(child, path, asked)
            below = _at(site.value, path[0]) if path else _ABSENT
            if below is _ABSENT:
                return
            children = self._children_at(node, path[0])
            if not children:
                return
            path = path[1:]
            child, at = children.pop()
            if children:
                asked.entered = asked.entered or set()
                for other, there in children:
                    self._apply(
                        _Site(other, site.base, f"{site.where}/{there}", there, below), path, asked
                    )
            site = _Site(child, site.base, f"{site.where}/{at}", at, below)
        if not path:
            asked.sites.append((site, 0))

    def _in_place(self, site: _Site, path: tuple[object, ...], asked: _Asked) -> Iterator[_Site]:
        """Yield the subschemas a schema object applies to its own value and fails by."""
        node, base, where, _, value = site
        for at, member in enumerate(node.get("allOf", ())):
            yield _Site(member, base, f"{where}/allOf/{at}", "allOf", value)
        if isinstance(reference := node.get("$ref"), str):
            target, target_base = self._locate(reference, base)
            yield _Site(target, target_base, f"{where}/$ref", "$ref", value)
        for keyword in ("anyOf", "oneOf"):
            if keyword in node:
                for at, member in self._told(site, keyword, path, asked):
                    yield _Site(member, base, f"{where}/{keyword}/{at}", keyword, value)
        if "if" in node and (branch := self._picked(site)) is not None:
            yield _Site(node[branch], base, f"{where}/{branch}", branch, value)
        for keyword, name, member in _dependent_schemas_of(node):
            if isinstance(value, _MAPPINGS) and name in value:
                at = f"{keyword}/{_escaped(name)}"
                yield _Site(member, base, f"{where}/{at}", keyword, value)

    def _picked(self, site: _Site) -> str | None:
        """Return which of ``then`` and ``else`` a site's ``if`` applies to its value, if either."""
        node, base, _, _, value = site
        held = self._holds(node, "if", node["if"], base, value)
        branch = "then" if held else "else"
        return None if held is None or branch not in node else branch

    def _told(
        self, site: _Site, keyword: str, path: tuple[object, ...], asked: _Asked
    ) -> Sequence[tuple[int, object]]:
        """Return the branches a refusal of the site's value is told by, none where one holds it.

        A branch that holds leaves the others' failures out: an `anyOf` holds, and a `oneOf` fails,
        if it does, by holding twice, which no branch's keyword made.

        valgebra reports a union by one branch: the record whose constants hold the value's own
        where each lists some for one key, as every other refuses that tag whatever else it
        holds, and the one that went furthest where no tag tells. A branch checked alone makes the
        failures the union reports by it, so of the branches left the ones making the most of them
        are told, and all where none makes any.
        """
        node, base, _, _, value = site
        at = asked.path[: len(asked.path) - len(path)]
        known = (id(node), keyword, base, at)
        if known in asked.told:
            return asked.told[known]
        tagged = type(value) not in _LEAVES and isinstance(value, _MAPPINGS)
        branches = self._tagged(site, keyword, value, path) if tagged else None
        alone = branches is not None
        if branches is None:
            branches = [*enumerate(node[keyword])]
            alone = self._are_kept(node, keyword, base, branches)
        if alone:
            # A branch left out refuses the value by its tag, so the ones told answer for all.
            for place, one in branches:
                if self._holds(node, f"{keyword}/{place}", one, base, value) is not False:
                    branches = []
                    break
        else:
            either = {"anyOf": node[keyword]}
            if self._holds(node, f"a branch of {keyword}", either, base, value) is not False:
                branches = []
        # A scalar or an array is refused at its own place by the union, and no branch tells more.
        if branches[1:] and asked.failures and (path or tagged):
            made = [
                self._making(site, f"{keyword}/{place}", member, at, asked)
                for place, member in branches
            ]
            most = max(made)
            if most[0]:
                branches = [*itertools.compress(branches, (count == most for count in made))]
        asked.told[known] = branches
        if branches[1:]:
            asked.several = True
        return branches

    def _are_kept(
        self, node: dict[str, Any], keyword: str, base: str, branches: Sequence[tuple[int, object]]
    ) -> bool:
        """Return whether a few branches were each compiled alone, and are asked with no union."""
        if (
            len(branches) > _ASKED_ALONE
            or (id(node), f"a branch of {keyword}", base) in self._parted
        ):
            return False
        return all((id(node), f"{keyword}/{at}", base) in self._parted for at, _ in branches)

    def _tagged(
        self, site: _Site, keyword: str, value: Mapping[Any, object], path: tuple[object, ...]
    ) -> list[tuple[int, object]] | None:
        """Return the branches whose tags hold those of ``value``, or None where no tag tells.

        None is every branch, as where two tags disagree. A tag is a key every branch lists
        constants for, and one no branch holds tells nothing. At the key itself each branch
        refusing it is told, so a failure there is read by the others alone. The tags of a union
        are read once a compiler.
        """
        known = (id(site.node), keyword, site.base)
        if (tags := self._tagging.get(known)) is None:
            tags = self._tagging[known] = self._tags_of(site.node[keyword], site.base)
        left = None
        for key, holding in tags.items():
            if key in value and key not in path[:1]:
                told = holding.get(json_key(value[key]))
                if told is not None:
                    left = told if left is None else [one for one in left if one in told]
        return left or None

    def _tags_of(self, branches: Sequence[object], base: str) -> _Tags:
        """Return the branches that list each value, for each key every branch lists some for."""
        try:
            listed = [(branch, self._listed_at(branch[1], base)) for branch in enumerate(branches)]
        except (AttributeError, TypeError, Unsupported):
            # A branch no schema may be, or one the compiler refuses, tells nothing.
            return {}
        tags: _Tags = {}
        for key in _shared_keys([one for _, one in listed]):
            holding = tags[key] = {}
            for branch, one in listed:
                for value in one[key]:
                    holding.setdefault(value, []).append(branch)
        return tags

    def _listed_at(self, schema: object, base: str) -> Mapping[str, frozenset[object]]:
        """Return the values a schema lists for each key it lists some for (`json_key`).

        They are read off its own text where it holds no subschema applied in place, and else off
        its outline.
        """
        if not isinstance(schema, dict):
            return {}
        if "$id" in schema or not _APPLIED_IN_PLACE.isdisjoint(schema):
            return self._tags(self.outline(schema, base))
        listed: dict[str, frozenset[object]] = {}
        for key, held in schema.get("properties", {}).items():
            if isinstance(held, bool):
                continue
            if (values := _spelled_out(held)) is not None:
                listed[key] = frozenset(map(json_key, values))
            elif (
                not _APPLIED_IN_PLACE.isdisjoint(held)
                and (read := self.outline(held, base).listed) is not None
            ):
                listed[key] = read
        return listed

    def _tags(self, told: _Outline) -> Mapping[str, frozenset[object]]:
        """Return the values an outline lists for each key it lists some for."""
        if told.listing is None:
            listing: dict[str, frozenset[object]] = {}
            for key in {key for schema, _ in told.met for key in schema.get("properties", ())}:
                if (listed := self.tag(told, key)[1]) is not None:
                    listing[key] = listed
            for either in told.either:
                each = [self._tags(one) for one in either]
                for key in _shared_keys(each):
                    held = frozenset().union(*(one[key] for one in each))
                    listing[key] = listing.get(key, held) & held
            told.listing = listing
        return told.listing

    def _making(
        self, site: _Site, part: str, schema: object, at: tuple[object, ...], asked: _Asked
    ) -> tuple[int, int]:
        """Return how many failures reported a part of the site's object makes, checked alone.

        Beside them, below zero, is how many it makes that are not reported, where the report is
        whole. The first `_REPORTED` are read, so a value failing throughout costs no more.
        """
        refused = map(self._named, self._refusal(site, part, schema, _REPORTED))
        made = {((*at, *path), expected) for path, expected in refused}
        if asked.named is None:
            asked.named = frozenset(map(self._named, asked.failures))
        known = len(made & asked.named)
        return known, (known - len(made)) * asked.whole

    def _refusal(
        self, site: _Site, part: str, schema: object, limit: int | None
    ) -> Sequence[Mapping[str, Any]]:
        """Return the failures of the site's value against a part of its object."""
        # A part that is refused holds nothing.
        kept, key = self._parted, (id(site.node), part, site.base)
        held = kept[key] if key in kept else self._part(key, schema)
        return _refusal(held or nothing, site.value, limit)

    def _named(self, failure: Mapping[str, Any]) -> _Failed:
        """Return what tells a failure of a value from another: its path and the set it names."""
        expected = failure.get("expected")
        return failure["path"], self._worded(expected) if isinstance(expected, str) else expected

    def _part(self, key: tuple[int, str, str], schema: object) -> Validator[Any] | None:
        """Compile a part of a schema object, and keep its set, or None where it is refused.

        ``key`` is the object's identity, the part's name among its parts and the base around it.
        A part's set is compiled at the first value asked of it and kept, so a compiler keeps as
        many as its document has keywords, however many values it is asked about.
        """
        try:
            held = self._compile_at(schema, key[2])
        except _DynamicScope:
            # Start again here: under a base, `compile` reads a schema object past `_parts`.
            self._keep_the_dynamic_scope()
            return self._part(key, schema)
        except Unsupported:
            held = None
        self._parted[key] = held
        return held

    def _holds(
        self, node: dict[str, Any], part: str, schema: object, base: str, value: object
    ) -> bool | None:
        """Return whether a part of ``node`` admits ``value``: None where it is refused."""
        # Most parts were asked of before: the call to `_part` is spared.
        kept, key = self._parted, (id(node), part, base)
        held = kept[key] if key in kept else self._part(key, schema)
        return None if held is None else held.is_valid(value)

    def _refuses(self, site: _Site, keyword: str) -> bool:
        """Return whether ``keyword`` refuses the site's value, its siblings' failures left out."""
        node, base, _, _, value = site
        held = node[keyword]
        named = _BESIDE.get(keyword)
        if named is None and keyword not in {"dependencies", "contains"}:
            return self._holds(node, keyword, {keyword: held}, base, value) is False
        if keyword == "contains" and node.get("minContains") == 0:
            # It holds every list, whatever `contains` alone would ask (draft 2020-12, section
            # 10.3.1.3).
            return False
        # The keywords as the document holds them, an older draft's marked (`_Older`).
        beside = {name: node[name] for name in node if name in named} if named else {}
        if keyword == "dependencies":
            # Its arrays of names refuse as this keyword; its subschemas are walked into.
            held = {key: names for by, key, names in _dependent_names_of(node) if by == keyword}
        if self._holds(node, keyword, {**beside, keyword: held}, base, value) is not False:
            return False
        return not beside or self._holds(node, f"beside {keyword}", beside, base, value) is True

    def _step_failed(self, site: _Site, step: object) -> list[tuple[str, str]]:
        """Return each keyword of a schema object that refuses its value for ``step`` itself."""
        node, base, where, _, value = site
        found: list[str] = []
        if _at(value, step) is not _ABSENT:
            if (
                isinstance(step, str)
                and "propertyNames" in node
                and self._holds(node, "a name", node["propertyNames"], base, step) is False
            ):
                found.append("propertyNames")
            left = "unevaluatedProperties" if isinstance(step, str) else "unevaluatedItems"
            if left in node and (
                self._refuses(site, left)
                or (node[left] is False and not self._may_evaluate(node, base, step))
            ):
                found.append(left)
        elif isinstance(value, _MAPPINGS):
            if step in node.get("required", ()):
                found.append("required")
            for keyword, name, names in _dependent_names_of(node):
                if name in value and step in names and keyword not in found:
                    found.append(keyword)
        return [(keyword, f"{where}/{keyword}") for keyword in found]

    def _may_evaluate(self, node: dict[str, Any], base: str, step: object) -> bool:
        """Return whether a keyword beside a schema object's ``unevaluated*`` may evaluate ``step``.

        What an ``unevaluated*`` reads is evaluated by the keywords beside it and the in-place
        subschemas that hold (draft 2020-12, section 11). Every subschema is read here, held or
        not, a ``$dynamicRef`` as evaluating every step and a ``contains`` every item, so a step
        this answers False of is one an ``unevaluated*`` of ``false`` refuses, whatever else the
        value fails.
        """
        left = "unevaluatedProperties" if isinstance(step, str) else "unevaluatedItems"
        met, held = {(id(node), base)}, [(node, base)]
        while held:
            one, around = held.pop()
            if (
                (left in one and one is not node)
                or "$dynamicRef" in one
                or (isinstance(step, int) and "contains" in one)
                or self._children_at(one, step)
            ):
                return True
            inside = [(member, around) for member in _in_place(one)]
            if "$ref" in one:
                inside.append(self._locate(one["$ref"], around))
            for member, outer in inside:
                if isinstance(member, dict):
                    here = _within(outer, member)
                    if (key := (id(member), here)) not in met:
                        met.add(key)
                        held.append((member, here))
        return False

    def _children_at(self, node: dict[str, Any], step: object) -> list[tuple[object, str]]:
        """Return the subschemas a step's own applicators give it, and the path to each."""
        if isinstance(step, int):
            prefix = node.get("prefixItems")
            if isinstance(prefix, list) and step < len(prefix):
                return [(prefix[step], f"prefixItems/{step}")]
            return [(node["items"], "items")] if "items" in node else []
        if not isinstance(step, str):
            return []
        named, patterns = node.get("properties"), node.get("patternProperties")
        children: list[tuple[object, str]] = []
        if isinstance(named, dict) and step in named:
            children.append((named[step], f"properties/{_escaped(step)}"))
        if isinstance(patterns, dict):
            children += [
                (sub, f"patternProperties/{_escaped(pattern)}")
                for pattern, sub in patterns.items()
                if search(pattern).is_valid(step)
            ]
        if not children and "additionalProperties" in node:
            children.append((node["additionalProperties"], "additionalProperties"))
        return children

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
            if search(pattern).is_valid(step)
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
        top, steps = node, fragment.split("/")[1:]
        for raw in steps:
            part = raw.replace("~1", "/").replace("~0", "~") if "~" in raw else raw
            inside = _within(around, node)
            if isinstance(node, _Rewritten) and part in node.written:
                node = node.written[part]
            elif isinstance(node, dict) and part in node:
                node = node[part]
            elif (
                isinstance(node, dict)
                and part == "items"
                and "prefixItems" in node
                and _written_from(top) is None
            ):
                # An older draft's pointer into an `items` array, in what `upgrade` returned
                # written out as JSON and read back.
                node = node["prefixItems"]
            elif isinstance(node, list) and _INDEX.fullmatch(part) and int(part) < len(node):
                node = node[int(part)]
            else:
                msg = f"$ref {reference!r} names nothing in the document"
                raise Unsupported(msg)
            around = inside
        # Most references name a definition, which `upgrade` writes as a schema.
        if len(steps) != _TO_A_DEFINITION or steps[0] not in _DEFINING:
            node = self._in_a_value(node, top, steps)
        return node, around

    def _in_a_value(self, node: object, top: object, steps: list[str]) -> object:
        """Return ``node``, which a pointer finds from the ``top`` of a resource, as it is read.

        `upgrade` leaves a value no keyword reads as a schema as it stands, since it may be
        anything. Draft 2020-12 leaves open what a reference to one means (section 9.4.2): it
        is a schema where a reference names it, and is read in the draft of the schema object
        around it, as python-jsonschema and jsonschema-rs read it, once for every reference to
        name one object. A document `upgrade` did not write is read as it stands.
        """
        if (told := _written_from(top)) is None:
            return node
        # What the keywords on the way hold, None below one that holds no schema.
        kind: str | None = "schema"
        here: Any = top
        for raw in steps:
            part = raw.replace("~1", "/").replace("~0", "~")
            told = _written_from(here) or told
            if isinstance(here, list):
                here, kind = here[int(part)], kind and "schema"
                continue
            names = here.written if isinstance(here, _Rewritten) and part in here.written else here
            here = names[part]
            kind = _HOLDS_IN_SOME.get(part) if kind == "schema" else kind and "schema"
        if kind:
            return node
        named = self._held_open.named
        if id(node) not in named:
            named[id(node)] = node, _upgrade(node, told[0])
            # The objects written now are placed with the others.
            self._placed = None
        return named[id(node)][1]


#: How a pointer to a definition begins, and the steps it takes.
_DEFINING = frozenset({"definitions", "$defs"})
_TO_A_DEFINITION = 2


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

#: A target, under the dynamic scope it is compiled in, or the ``unevaluated*`` keyword of one.
_Key: TypeAlias = tuple[_Target, _Scope] | tuple[_Target, _Scope, str]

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
            tuple(dict.fromkeys(self.contained + other.contained)),
        )

    def within(self, other: Evaluated) -> bool:
        """Return whether ``other`` states every key and every item this one does."""
        keys = other.every_key or (
            not self.every_key and self.names <= other.names and self.patterns <= other.patterns
        )
        return keys and (
            other.every_item
            or (
                not self.every_item
                and self.prefix <= other.prefix
                and set(self.contained) <= set(other.contained)
            )
        )


#: One case of what a schema evaluates: the sets an instance of it is in, and what it
#: evaluates there.
Case: TypeAlias = tuple[list[Validator[Any]], Evaluated]
#: What a schema evaluates wherever it holds, and the cases of each choice it makes there,
#: by the identity of their list.
_Applied: TypeAlias = tuple[Evaluated, dict[int, list[Case]]]
#: The cases one ``unevaluated*`` reads before it is refused: each is a set built.
_EVALUATION_CASES = 64
#: How many ``unevaluated*`` may each be read inside the one before (`Compiler.unevaluated`).
_HELD = 4


#: The case of no condition, on which nothing is evaluated: what `_product` multiplies by.
_NOTHING: Case = ([], Evaluated())


#: What a schema that is no object applies.
_NOTHING_APPLIED: _Applied = (Evaluated(), {})


class _Evaluating:
    """What one ``unevaluated*`` has read of what is evaluated beside it."""

    __slots__ = ("around", "keyword", "named")

    def __init__(self, keyword: str, around: dict[str, Any]) -> None:
        #: The ``unevaluated*`` keyword, and the schema object it stands in.
        self.keyword, self.around = keyword, around
        #: What each schema a reference names applies, None while it is being read.
        self.named: dict[_Key, _Applied | None] = {}


def _hold_the_bound(count: int) -> None:
    """Refuse more than `_EVALUATION_CASES` cases."""
    if count > _EVALUATION_CASES:
        msg = f"unevaluated* reads more than {_EVALUATION_CASES} cases"
        raise Unsupported(msg)


def _product(cases: list[Case], others: list[Case]) -> list[Case]:
    """Return every case of one list met with every case of the other, counted before one is built.

    The case of no condition, `_NOTHING`, alone is the product's identity, and most of a
    schema's keywords give it: either list is returned as it stands, no case built anew.
    """
    if others == [_NOTHING]:
        return cases
    if cases == [_NOTHING]:
        return others
    _hold_the_bound(len(cases) * len(others))
    return [(a + b, x | y) for a, x in cases for b, y in others]


def _past_the_least(cases: list[Case]) -> tuple[list[Case], Callable[[Case], bool]]:
    """Return the case that stands for the ``cases`` evaluating least, and the test of the others.

    One of ``cases`` holds wherever they are read. Where one evaluates what every other does
    and no more, that is evaluated whichever holds, so it is a case of no condition and stands
    for each that evaluates as little (Attouche et al. 2026, Def. 13): branches
    that all evaluate the same are one case. Where none does, every case is among the others.
    """
    least = cases[0][1]
    for _, done in cases:
        if done.within(least):
            least = done
    if all(least.within(done) for _, done in cases):
        return [([], least)], lambda case: not case[1].within(least)
    return [], lambda _case: True


def _one_of_cases(cases: list[Case]) -> list[Case]:
    """Return ``cases``, one of which holds wherever they are read, the least ones as one."""
    read, others = _past_the_least(cases)
    read += filter(others, cases)
    _hold_the_bound(len(read))
    return read


def _some_of(branches: list[list[Case]]) -> list[Case]:
    """Return the cases of an ``anyOf``, by those of each branch: two are met where both tell more.

    Two cases that hold at once are covered by their meet, or by either of them where it
    evaluates what the other does (Attouche et al. 2026, Def. 12, §6.4).
    """
    read, others = _past_the_least([*itertools.chain(*branches)])
    for branch in branches:
        more = [*filter(others, branch)]
        both = (
            (conds + theirs, done | other)
            for conds, done in read
            for theirs, other in more
            if not (done.within(other) or other.within(done))
        )
        read += [*more, *itertools.islice(both, _EVALUATION_CASES)]
        _hold_the_bound(len(read))
    return read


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
        if key in _ONE:
            yield value
        elif key in _LISTS and isinstance(value, list):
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
                    copy = here.copy()
                    copies[id(here)] = here, copy
                    stack.append(copy)
                    if isinstance(copy, _Rewritten):
                        stack.append(copy.written)
                held[at] = copies[id(here)][1]
    return whole[0]


def _references(node: object, base: str) -> dict[tuple[str, str, str], None]:
    """Return every reference in ``node``'s subtree once, with the base URI it resolves against.

    Each is told by the keyword that makes it, ``$ref`` or ``$dynamicRef``. The walk holds one
    base for a whole resource, and begins again at each schema object whose ``$id`` starts one.
    """
    found: dict[tuple[str, str, str], None] = {}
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
                        found.setdefault((keyword, here[keyword], inside))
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


def _enum(c: Compiler, s: dict[str, Any]) -> Validator[Any]:
    listed = s["enum"]
    _within_budget(listed, union=len(listed) > 1, what=f"its enum of {len(listed)} values")
    return _one_among(listed, c.patterns)


def _one_among(listed: Sequence[object], written: Written | None = None) -> Validator[Any]:
    """Return the JSON values equal to one of ``listed``, its strings one set (`_strings_set`)."""
    strings = tuple(v for v in listed if isinstance(v, str))
    if not strings:
        # valgebra's union of none is `nothing`.
        return union(*(_constant(v, written) for v in listed))
    held = _strings_set(strings, written)
    if len(strings) == len(listed):
        return held
    return union(held, *(_constant(v, written) for v in listed if not isinstance(v, str)))


def _strings_set(values: tuple[str, ...], written: Written | None = None) -> Validator[Any]:
    """Return the strings of the text of one of ``values``, recorded in ``written`` by their text.

    A string constant is the pattern that matches its text alone (Baazizi et al. 2023, Fig. 3)
    and an ``enum`` of strings one pattern of them (Habib et al. 2021, §3.2). So an instance of a
    subclass of `str` is read by the text it holds, as ``type`` and ``pattern`` read it, where a
    `Literal` holds the exact `str` alone and refuses what a ``pattern`` of the same text admits.
    """
    if any(type(v) is not str for v in values):
        # The text a subclass's instance holds, whatever its own methods answer.
        values = tuple(map(_as_json, values))
    text, held = _of_words(values)
    if written is not None and text is not None:
        written.setdefault(text, set()).add(tuple(dict.fromkeys(values)))
    return held


@functools.lru_cache(maxsize=4096)
def _of_words(values: tuple[str, ...]) -> tuple[str | None, Validator[Any]]:
    """Return the pattern of ``values`` and the set of the strings, kept as `_literal_set`.

    No pattern matches a lone surrogate, so a value holding one, which is no Unicode text, is the
    `Literal` of it. The pattern is None where every value is one.
    """
    if all(map(_is_unicode, values)):
        text = words(values)
        return text, Validator(Annotated[str, Regex(text)])
    alone = [_literal_set(v) for v in values if not _is_unicode(v)]
    if len(alone) == len(values):
        return None, union(*alone)
    text, held = _of_words(tuple(filter(_is_unicode, values)))
    return text, union(held, *alone)


#: At most this many strings are named of a list that refused a value, as valgebra names at most
#: this many members of a union.
_NAMED = 64


def _literals(listed: Sequence[str]) -> str:
    """Return the strings ``listed`` as valgebra names constants."""
    named = [f"the literal {value!r}" for value in listed[:_NAMED]]
    return ", ".join(named if len(listed) <= _NAMED else [*named, "..."])


def _const(c: Compiler, s: dict[str, Any]) -> Validator[Any]:
    _within_budget([s["const"]], union=False, what="its const")
    return _constant(s["const"], c.patterns)


#: The nodes a pattern spans: the refined `str`, the kind it refines and the pattern.
_PATTERN_NODES = 3


def _within_budget(values: Sequence[object], *, union: bool, what: str) -> None:
    """Raise `Unsupported` for listed values valgebra would refuse to hold, before building them.

    valgebra builds no validator past `MAX_SCHEMA_NODES` nodes, and refuses one only once it is
    built: 50,000 listed integers take seconds to refuse. A string is a pattern, one for all the
    strings among ``values`` and one for each inside a container; any other scalar spells as many
    nodes as it has spellings, an integer two (`spellings`), and a union of several values one
    more. A container's own nodes are not counted, so the count is at most valgebra's, and a value
    it passes is built and asked of valgebra as before.
    """
    if _bounded(values, union=union):
        return
    pending = [value for value in values if not isinstance(value, str)]
    nodes = int(union) + _PATTERN_NODES * (len(pending) < len(values))
    while pending and nodes <= MAX_SCHEMA_NODES:
        value = pending.pop()
        if isinstance(value, list):
            pending += value
        elif isinstance(value, dict):
            pending += value.values()
        elif isinstance(value, str) and _is_unicode(value):
            nodes += _PATTERN_NODES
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
    """Return whether ``values`` fit the budget with every scalar counted at a pattern's nodes.

    No scalar spans more, so where that bound fits, `_within_budget`'s count does,
    and no number is asked for its spellings. Values holding no container are bounded by
    their number alone.
    """
    for value in values:
        if isinstance(value, (list, dict)):
            break
    else:
        return int(union) + _PATTERN_NODES * len(values) <= MAX_SCHEMA_NODES
    bound, pending = int(union), list(values)
    while pending and bound <= MAX_SCHEMA_NODES:
        value = pending.pop()
        if isinstance(value, list):
            pending += value
        elif isinstance(value, dict):
            pending += value.values()
        else:
            bound += _PATTERN_NODES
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
        return opaque(int | float, multiple, "multipleOf"), _constant(1)
    integral = _number(_IntegralStep(step))
    if exact.denominator == _HALF:
        return union(integral, Annotated[float, MultipleOf(float(exact))]), nothing
    fractions = intersection(
        opaque(float, multiple, "multipleOf"), complement(Annotated[float, MultipleOf(1)])
    )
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
def _asked(name: str) -> Validator[Any]:
    """Return the strings of a format a function reads, built once a process.

    A function is held between two sets, as a guard no type states is held between the values it
    surely accepts and the ones it possibly does (Castagna and Duboc 2024, §3.1): each string
    `INSIDE` matches is of the format and `AROUND` matches each string of the format, so a
    relation either pattern settles is decided, and the function is asked of the strings between
    them alone. The set is still the function's, so no answer about a value turns on a pattern.

    A set is a value: every schema asserting one format holds one set, and the guard around it
    costs a microsecond.
    """
    return intersection(Annotated[str, Regex(AROUND[name])], _alternatives(name))


@functools.cache
def _alternatives(name: str) -> Validator[Any]:
    """Return what `_asked` holds inside the pattern around a format: a match, or the function's.

    A string of the format is one of each wider format, so its function is met with theirs and
    a relation finds the wider one's among them. A string its own refuses is asked of no other.
    """
    functions = [
        opaque(str, PREDICATES[one], f"format {one!r}") for one in (name, *WIDER.get(name, ()))
    ]
    return union(Annotated[str, Regex(INSIDE[name])], intersection(*functions))


@functools.cache
def _asked_worded() -> tuple[tuple[str, str], ...]:
    """Return each text valgebra gives a format a function reads, by what the schema says.

    A failure names the set whole where it is a branch or a field, its alternatives where the
    pattern around it matched, and that pattern where it did not. Each text is read off a
    failure of valgebra's, whose order the parts stand in.
    """
    told = []
    for name in PREDICATES:
        said = f"a string of format {name!r}"
        whole = _expected_of(union(None, _asked(name))).removeprefix("one of: None, ")
        told += [
            (f"str and {whole}", f"str and (str and {said})"),
            (whole, f"str and {said}"),
            (_expected_of(_alternatives(name)), said),
            (_matching(AROUND[name]), said),
        ]
    # The longest first, since a text may stand in another.
    return tuple(sorted(told, key=lambda pair: -len(pair[0])))


def _expected_of(admitted: Validator[Any]) -> str:
    """Return the text a failure of ``admitted``, a set of strings and ``null``, names it by."""
    return str(_refusal(admitted, 0)[0]["expected"])


@functools.lru_cache(maxsize=4096)
def _formats_worded(expected: str) -> str:
    """Return the set a failure names, each format over strings in it by its name.

    valgebra names a pattern by its text and a function by its name, which no keyword of a
    caller's prints: each format is read off the failure's text alone.
    """
    for name, pattern in LANGUAGES.items():
        expected = expected.replace(_matching(pattern), f"a string of format {name!r}")
    for given, said in _asked_worded():
        expected = expected.replace(given, said)
    return expected


#: The formats over strings.
_OVER_STRINGS = READ - INTEGER_FORMATS.keys()


@functools.cache
def _apart(one: str, other: str) -> bool:
    """Return whether no string is of two formats, asked once a process, their names in order.

    Their patterns alone are asked of, which hold every string of each: valgebra proves ``email``
    and ``hostname`` apart so, and not with the length of each beside its pattern.
    """
    return intersection(written(one), written(other)).is_empty()


@functools.lru_cache(maxsize=4096)
def _matching(pattern: str) -> str:
    """Return how valgebra's failure names a pattern, whose every character is read to quote it."""
    return f"a string matching {pattern!r}"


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


def _of_length(kind: Any, s: dict[str, Any], least: str, most: str) -> object:
    """Return the values of ``kind`` no shorter than the keyword ``least``, no longer than ``most``.

    Every length keyword of a schema object is a marker of the one refinement, so a value's
    type is read once and its length once for the two, as one instruction of a validator reads
    a string's type and both its lengths (Viotti and Mior 2025, §2.5).
    """
    markers: list[object] = []
    if least in s:
        markers.append(MinLen(_count(s, least)))
    if most in s:
        markers.append(MaxLen(_count(s, most)))
    return Annotated[kind, *markers] if markers else kind


def _texts(c: Compiler, s: dict[str, Any]) -> object:
    """Return the strings the ``pattern`` and the lengths of a schema object admit."""
    matched = search(s["pattern"], c.patterns) if "pattern" in s else str
    return _of_length(matched, s, "minLength", "maxLength")


def _string(c: Compiler, s: dict[str, Any]) -> Validator[Any]:
    return c.guard("string", _texts(c, s))


def _item_count(c: Compiler, s: dict[str, Any]) -> Validator[Any]:
    return c.guard("array", _of_length(list[Any], s, "minItems", "maxItems"))


def _shorter(s: dict[str, Any], prefix: list[Validator[Any]]) -> list[object]:
    """Return the arrays shorter than ``prefix``, none where ``minItems`` refuses each of them.

    Where it leaves one, all are written: valgebra refuses an array shorter than every member of
    a union as ``expected one of: list, list``, and one that only the length refuses by it.
    """
    if "minItems" in s and _count(s, "minItems") >= len(prefix):
        return []
    return [fixed(prefix[:n]) for n in range(len(prefix))]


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
    shapes = _shorter(s, prefix)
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
        return opaque(list[Any], c.shared(_counted, [s["contains"]], count), "contains")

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
    kept: list[tuple[_Side, Callable[[object], bool]]] = []

    def counted(items: list[Any]) -> bool:
        if not kept:
            (inner,) = parts()
            kept.append((_Side(inner), each(complement(inner)).is_valid))
        side, all_outside = kept[0]
        refused = list(itertools.filterfalse(side.inside, items))
        if len(items) - len(refused) >= count:
            return True
        # One walk reads them all, and where it refuses them each is asked alone: the ones that
        # stop leave the count short or not.
        if all_outside(refused) or len(items) - sum(map(side.outside, refused)) < count:
            return False
        raise _StoppedError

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


#: How many patterns one object group splits its keys by where two may match one key: the cells
#: number two to this. Where no two may, they number one more than the patterns.
_CELLS_FROM = 4
#: A pattern that opens with the anchor and a run of characters meaning themselves, some behind
#: a backslash, and ends with the anchor right after it, or goes on with no bar but inside one
#: last group: the run opens every string it matches, less its last character under a quantifier.
_OPENING = (
    r"""\^((?:[\w @:/\#%&=~,;'"<>!-]|\\[./$-])+)"""
    r"""(?:(\$)|(?=([?*{]?))(?:[^|]*|\([^()\[\]\\]*\)\$?))"""
)


@functools.lru_cache(maxsize=4096)
def _opening(pattern: str) -> str:
    """Return a text opening every string ``pattern`` matches, as its own text shows it.

    It is empty where the text shows none, and ends in a line feed where the pattern matches
    that one string alone: no run `_OPENING` reads holds one, so it ends the string.
    """
    if (read := expression(_OPENING).fullmatch(pattern)) is None:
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


def _opens_with(told: _Outline) -> str:
    """Return a text each string of ``told`` opens with, as a ``pattern`` shows, or an empty one.

    Texts that open one string open each other, and the last of them in order is the longest.
    """
    patterns = [schema["pattern"] for schema, _ in told.met if "pattern" in schema]
    return max(["", *map(_opening, patterns)])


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
            regexes = [search(pattern, c.patterns) for pattern in named]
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
        tuple(search(p, c.patterns) for p in patterns),
    )
    keys = (has(_field(key)) for key in s.get("required", []))
    return c.guard(
        "object", intersection(*keys, opaque(dict[str, Any], admits, "patternProperties"))
    )


def _by_pattern(
    parts: _Sets, names: tuple[str, ...], patterns: tuple[Validator[Any], ...]
) -> Callable[[dict[str, Any]], bool]:
    """Return the test of an object each of whose values is in the sets its key takes.

    The sets are the one for a key neither named nor matched, one a name, and one a pattern.
    """

    def read(
        sets: Sequence[Validator[Any]],
    ) -> tuple[_Side, dict[str, _Side], list[tuple[Callable[[object], bool], _Side]]]:
        extra, *subs = map(_Side, sets)
        named = {name: subs[at] for at, name in enumerate(names)}
        return (
            extra,
            named,
            [(regex.is_valid, subs[at]) for at, regex in enumerate(patterns, len(names))],
        )

    sides = _read_once(parts, read)

    def admits(obj: dict[str, Any]) -> bool:
        extra, named, matching = sides()
        stopped = False
        for key, value in obj.items():
            matched = [side for matches, side in matching if matches(key)]
            if key in named:
                matched.append(named[key])
            for side in matched or [extra]:
                if not side.inside(value):
                    if side.outside(value):
                        return False
                    stopped = True
        if stopped:
            raise _StoppedError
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
        try:
            keyed = _words(c, schema) if schema.get("type") in (None, "string") else None
        except Unsupported as refused:
            c.place(refused, schema)
            raise
    if keyed is not None and not _asserts_a_format(c, schema) and c.by_clauses:
        return c.guard("object", Validator(keyed))
    c.opaque.add("propertyNames")
    admits = c.shared(_named, [s["propertyNames"]])
    unkeyed = Annotated[dict[str, Any], MaxLen(0)]
    return c.guard("object", union(unkeyed, opaque(dict[str, Any], admits, "propertyNames")))


def _listed(names: list[Any]) -> dict[object, object]:
    """Return the closed record of the strings among ``names``, each key optional."""
    keys = sorted({name for name in names if isinstance(name, str)})
    return {f"{_field(key)}?": JSON for key in keys}


def _words(c: Compiler, schema: dict[str, Any]) -> dict[object, object]:
    """Return the map keyed by the strings a ``pattern`` and the two lengths admit."""
    return {_texts(c, schema): JSON}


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
    side = _read_once(parts, lambda sets: _Side(sets[0]))
    return lambda obj: side().holds_all(obj)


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
    A member of an `IntEnum` or a `StrEnum` is listed as the number or the text it holds.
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
        found: list[Any] | None = [_as_json(listed)]
    elif not isinstance(listed, list):
        return None
    elif key == "enum":
        found = [_as_json(value) for value in listed]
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


def _as_json(value: Any) -> Any:
    """Return the JSON value ``value`` holds, an instance of a subclass as its base holds it."""
    if isinstance(value, str):
        return str.__str__(value)
    if isinstance(value, int):
        return value if isinstance(value, bool) else int.__int__(value)
    if isinstance(value, float):
        return float.__float__(value)
    if isinstance(value, list):
        return [_as_json(v) for v in value]
    if isinstance(value, dict):
        return {key: _as_json(v) for key, v in value.items()}
    return value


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


#: The sets valgebra names where a list repeats an item: the parts of a union, or a list left out.
_REPEATING_NONE = frozenset({"not list", "list and length <= 1", "list and a passing uniqueItems"})


def _repeat_told(failure: dict[str, object], items: Any) -> None:
    """Tell a failure of ``uniqueItems`` by the first of ``items`` equal to one before it.

    Where a union around the list holds other sets too, what valgebra expected stays, and the
    places are told beside it. A value whose class refuses to be hashed has no key to tell.
    """
    firsts: dict[object, int] = {}
    with contextlib.suppress(Exception):
        keys = enumerate(map(json_key, items))
        failure["repeated"] = first, at = next(
            (first, at) for at, key in keys if (first := firsts.setdefault(key, at)) != at
        )
        expected, code = str(failure["expected"]), failure["code"]
        parts = expected.removeprefix("one of: ").split(", ")
        if code == "unexpected_match" or _REPEATING_NONE.issuperset(parts):
            _expecting(failure, "a list that repeats no item")
            message = str(failure["message"]).removesuffix(f" [{code}]")
            failure["code"] = "predicate_failed"
            failure["message"] = (
                f"{message}, whose items {first} and {at} are equal [predicate_failed]"
            )


def _expecting(failure: dict[str, Any], named: str) -> None:
    """Name the set a failure expected ``named``, in its message too.

    valgebra ends a message with the set, the value and the code the failure holds, so their
    lengths tell where the set stands.
    """
    expected = failure["expected"]
    try:
        message = failure["message"]
        end = len(message) - len(failure["value"]) - len(failure["code"]) - _AROUND
        at = end - len(expected)
        if at >= _SAID and message.startswith(expected, at):
            failure["message"] = f"{message[:at]}{named}{message[end:]}"
    except (AttributeError, KeyError, TypeError):
        # A caller's own failure, which holds no message of valgebra's.
        pass
    failure["expected"] = named


#: What stands before the set a message names, and around the value and the code after it.
_SAID, _AROUND = len("expected "), len(", got  []")


#: How often `_first_number` halves its unit: a range narrower than the last holds none it reads.
_HALVED = 64
#: The most values an array or an object `Compiler.first` returns holds, through each inside it.
#: Each is written out in the set of the repeats, a node or more of valgebra's bound apiece, and
#: an array of ``n`` arrays of ``n`` items is ``n * n`` of them.
_VALUES = 256
#: The key (`json_key`) of the value of each kind that `_rank` puts first: null, `false`, 0, the
#: empty string, `[]` and `{}`.
_OF_A_KIND: Mapping[str, object] = {
    "null": None,
    "boolean": ("boolean", False),
    "number": 0,
    "string": "",
    "array": ("array", ()),
    "object": ("object", frozenset()),
}
#: The keys of `_OF_A_KIND`: the values repeated where an item may be any.
_FIRST_OF_EACH = frozenset(_OF_A_KIND.values())


def _unique_items(c: Compiler, s: dict[str, Any]) -> Validator[Any]:
    if not s["uniqueItems"]:
        return JSON
    c.opaque.add("uniqueItems")
    repeating = _repeating(c, s)
    # As large as a schema object or two, so it leads a `type` alone (`Compiler._keywords`).
    c.compiled += 1
    return c.guard("array", *_distinct_but(repeating))


@functools.lru_cache(maxsize=4096)
def _distinct_but(repeating: Validator[Any]) -> tuple[Validator[Any], Validator[Any]]:
    """Return the lists repeating no item, less ``repeating``, and with any value but a list.

    The two are kept by ``repeating``, which is one set for each combination of kinds and one
    for each set of values listed, so a compile after the first builds no set for the keyword.
    A list of one item or none is read with no callback.
    """
    distinct = union(Annotated[list[Any], MaxLen(1)], opaque(list[Any], _unique, "uniqueItems"))
    outside = complement(repeating)
    guarded = intersection(implies(FAMILIES["array"][1], distinct), outside)
    return intersection(distinct, outside), guarded


def _repeating(c: Compiler, s: dict[str, Any]) -> Validator[Any]:
    """Return lists known to hold one value twice, of the values the items beside them may be.

    A set of lists is refuted to lie inside ``uniqueItems`` by a list it holds that repeats an
    item, and the predicate names none: leaving these out of the set is what names them, and
    changes no member. One value of each kind an item may be of is repeated, the first the text
    says one may be (`Compiler.first`). A list of a kind they refuse is outside the schema without
    this, and each one left out is a part of the set that every relation reads, and every
    ``oneOf`` around it.

    The lists are read off the values `Compiler.outline` tells of and not off their spelling.
    Unique items drawn from one schema lie inside those drawn from a larger one (Habib et al.
    2021, Fig. 4), and a relation reads that where each list the larger leaves out is one the
    smaller leaves out or refuses for an item. A value first among more is first among fewer, so
    the two repeat one value or the smaller refuses the larger's.
    """
    told = c.outline(s.get("items", True), c.base)
    if told is _HOLDS_ALL:
        # Whatever a prefix holds, an item past it may be any value.
        return _repeats(_FIRST_OF_EACH, None)
    if "prefixItems" in s:
        items = [told, *(c.outline(placed, c.base) for placed in s["prefixItems"])]
        told = _Outline(frozenset().union(*(item.kinds for item in items)), either=[items])
    firsts = frozenset([c.first(told, kind) for kind in told.kinds or _EVERY_KIND])
    listed = told.drawn_from()
    if listed and (len(listed) > _COUNTED or not _SCALARS.issuperset(map(_kind_of, listed))):
        listed = None
    return _repeats(firsts - {_NO_VALUE}, listed)


def _few(keys: Iterable[Any]) -> bool:
    """Return whether ``keys`` are of `_VALUES` values or fewer, counted through each container."""
    pending = list(keys)
    held = len(pending)
    while pending and held <= _VALUES:
        match pending.pop():
            case ("array", items):
                inside = items
            case ("object", fields):
                inside = [value for _, value in fields]
            case _:
                continue
        held += len(inside)
        pending += inside
    return held <= _VALUES


def _first_among(keys: Iterable[Any]) -> Any:
    """Return the key of ``keys`` first in order, `_NO_VALUE` where each is that."""
    held = [key for key in keys if key is not _NO_VALUE]
    return min(held, key=_rank, default=_NO_VALUE)


def _first_number(schemas: Sequence[dict[str, Any]]) -> Any:
    """Return the number `_rank` puts first in the bounds of ``schemas``, `_NO_VALUE` for none.

    It is of the least denominator a number there has, a power of two as every float's is, and
    nearest to 0 of those. An integral `multipleOf` is read, and any other leaves the number one
    it may refuse.
    """
    least, most = (-math.inf, False), (math.inf, True)
    for schema in schemas:
        for keyword, beyond in (("minimum", False), ("exclusiveMinimum", True)):
            if keyword in schema:
                least = max(least, (schema[keyword], beyond))
        for keyword, reached in (("maximum", True), ("exclusiveMaximum", False)):
            if keyword in schema:
                most = min(most, (schema[keyword], reached))
    (low, beyond), (high, reached) = least, most
    if low > high or (low == high and (beyond or not reached)):
        return _NO_VALUE
    if low < 0 < high:
        return 0
    sign = 1
    if low < 0:
        # Read the opposites of the numbers, each of them 0 or above.
        sign, low, beyond, high, reached = -1, -high, not reached, -low, not beyond
    if low == math.inf:
        return 0
    steps = [schema["multipleOf"] for schema in schemas if "multipleOf" in schema]
    whole = [int(step) for step in steps if math.isfinite(step) and step == int(step)]
    step = math.lcm(*whole)
    near = Fraction(low)
    for scale in (1 << halved for halved in range(1 if whole else _HALVED)):
        count = -(-near * scale // step)
        value = (count + (beyond and count * step == near * scale)) * step
        if value < high * scale or (reached and value == high * scale):
            return sign * (value if scale == 1 else value / scale)
    return _NO_VALUE if whole else 0


#: The kinds of a value that holds no other.
_SCALARS = _EVERY_KIND - {"array", "object"}
#: The most values ``items`` lists for the lists drawn from them to be counted, where each is a
#: scalar. Each is written a second time, and few arrays of unique items are drawn from more.
_COUNTED = 64


@functools.lru_cache(maxsize=4096)
def _repeats(firsts: frozenset[object], listed: frozenset[object] | None) -> Validator[Any]:
    """Return the lists that repeat one of ``firsts``, and those longer than ``listed`` is.

    Each value is given by its key (`json_key`). The first are the lists of two items or more,
    each the one value. The second are those of more than ``k`` items, each one of the ``k``
    scalars listed, which hold one twice by the pigeonhole principle: no array of three unique
    items is drawn from two strings, and a relation reads it. A list of more than ``k`` of fewer
    than ``k`` is longer than they are many.
    """
    values = [_of_key(key) for key in firsts]
    if len(values) == 1:
        twice = each(_constant(values[0]), 2)
    else:
        # A list opening with none of the values is told by its first item, once for them all.
        any_of = _one_among(values)
        alike = union(*(each(_constant(value)) for value in values))
        twice = intersection(Validator([any_of, any_of, anything, ...]), alike)
    if not listed:
        return twice
    values = [_of_key(key) for key in sorted(listed, key=_rank)]
    return union(twice, each(_one_among(values), len(values) + 1))


def _rank(key: Any) -> tuple[Any, ...]:
    """Return the place of the values ``key`` is of in a total order, one for equal values.

    The values of a kind stand together, zero, the empty and ``false`` before any other. Each
    set of them has a first: a number of a less denominator is before the others and one nearer
    to 0 before those as fine, and an array, an object and a string before a larger one, objects
    of as many keys in the order of their keys and then of their values.
    """
    kind, held = key if type(key) is tuple else (_kind_of(key), key)
    if kind == "number":
        if not math.isfinite(held):
            return (kind, math.inf, held, held)
        count, parts = held.as_integer_ratio()
        return (kind, parts, abs(count), count)
    if kind == "string":
        return (kind, in_order(held))
    if kind == "array":
        return (kind, len(held), [*map(_rank, held)])
    if kind == "object":
        names = sorted(held, key=lambda pair: in_order(pair[0]))
        return (
            kind,
            len(held),
            [in_order(name) for name, _ in names],
            [_rank(v) for _, v in names],
        )
    return (kind, held)


def _of_key(key: Any) -> Any:
    """Return a value `json_key` gives ``key`` for."""
    if type(key) is not tuple:
        return key
    kind, held = key
    if kind == "array":
        return [*map(_of_key, held)]
    return {name: _of_key(value) for name, value in held} if kind == "object" else held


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


def _key_count(c: Compiler, s: dict[str, Any]) -> Validator[Any]:
    return c.guard("object", _of_length(dict[str, Any], s, "minProperties", "maxProperties"))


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
        *(
            implies(has(_field(key)), c.compile(sub, _OBJECT_ALONE))
            for _, key, sub in _dependent_schemas_of(s)
        ),
    ]
    # Each rule reads single keys. The record they are met with is where a relation counts them:
    # the objects holding `b` where they hold `a` have two keys or more where they hold `a`.
    return c.guard("object", intersection(OBJECT, *rules))


def _all_of(c: Compiler, s: dict[str, Any]) -> Validator[Any]:
    built = intersection(*c.all_of(s["allOf"]))
    return nothing if _complementary(c, s["allOf"]) else built


def _any_of(c: Compiler, s: dict[str, Any]) -> Validator[Any]:
    built = _in_any(c, s["anyOf"], [c.applied(sub) for sub in s["anyOf"]])
    return JSON if _complementary(c, s["anyOf"]) else built


def _in_any(c: Compiler, branches: list[object], sets: list[Validator[Any]]) -> Validator[Any]:
    """Return the values in some branch: the union of ``sets``, or one set of strings.

    An ``enum`` is the union of its constants (Baazizi et al. 2023, Fig. 3), so branches of a
    ``const`` each, which is how a schema describes the strings of a choice one by one, are the
    ``enum`` of them all: one pattern, and one that a failure names whole. What a branch's text
    lists is the branch only where nothing beside it asserts, which its set tells.
    """
    strings: list[str] = []
    for branch, held in zip(branches, sets, strict=True):
        listed = _spelled_out(branch) if isinstance(branch, dict) else None
        if not listed or not all(type(value) is str for value in listed):
            return union(*sets)
        if held != _strings_set(tuple(listed)):
            return union(*sets)
        strings += listed
    return _strings_set(tuple(strings), c.patterns)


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
    among = c.confined
    compiled = [c.compile_with_body(sub, among) for sub in branches]
    wholes = [whole for whole, _ in compiled]
    if len(branches) == 1:
        return wholes[0]
    if _plainly_apart(branches):
        return _in_any(c, branches, wholes)
    told = [c.outline(sub, c.base) for sub in branches]
    if among is not None:
        # A value the branches share outside `type` is in none of the set.
        told = [one.beside(_of_types(*among)) for one in told]
    if len(branches) > _FEW and c.apart(told):
        return union(*wholes)
    if c.share_no_key(told):
        # Each branch less every other is each less `{}`, and the branches are written once.
        return intersection(union(*wholes), _SOME_KEY)
    return exactly_one(
        *wholes,
        complemented=[body for _, body in compiled],
        asked=c.asked,
        known=functools.partial(_known_to_meet, c, branches, told, wholes),
    )


def _known_to_meet(
    c: Compiler,
    branches: list[object],
    told: list[_Outline],
    wholes: list[Validator[Any]],
    i: int,
    j: int,
) -> bool | None:
    """Return whether branches ``i`` and ``j`` meet, by their text, or None where it does not say.

    A value one of them lists that both hold says it too. Where the caller registers keywords none
    is tried, since a keyword's test runs on the values the caller checks alone.
    """
    a, b = told[i], told[j]
    if (met := c.meeting(a, b)) is None and not (a.listed is b.listed is None or c.keywords):
        for branch in (branches[i], branches[j]):
            listed = _spelled_out(branch) if isinstance(branch, dict) else None
            for value in (listed or ())[:_TRIED]:
                if wholes[i].is_valid(value) and wholes[j].is_valid(value):
                    return True
    return met


#: How many of the values a branch lists are tried: each costs a walk, and a long list as many.
_TRIED = 8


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
    return intersection(union(*sets), opaque(object, one, "oneOf"))


def _in_one_at_most(parts: _Sets) -> Callable[[Any], bool]:
    """Return the test of a value in no two of the sets given.

    A value outside all of them but one is in no two, whatever that one says of it, so the
    complements are asked first and nothing is asked twice of a value one branch holds.
    """
    sides = _read_once(
        parts, lambda sets: [(complement(part).is_valid, part.is_valid) for part in sets]
    )

    def admits(value: object) -> bool:
        left = [inside for outside, inside in sides() if not outside(value)]
        if len(left) <= 1:
            return True
        if sum(inside(value) for inside in left) > 1:
            return False
        raise _StoppedError

    return admits


def _not(c: Compiler, s: dict[str, Any]) -> Validator[Any]:
    built = complement(c.compile_body(s["not"], c.confined))
    c.escape()
    return built


def _if(c: Compiler, s: dict[str, Any]) -> Validator[Any]:
    """Return ``(if & then) | (~if & else)`` (Attouche et al. 2022, §3.5).

    The three apply to the instance itself, so each is read under the types around it, as a
    branch of ``anyOf`` is, and the universe is met once for all of them (`Compiler.applied`).
    ``then`` and ``else`` with no ``if`` assert nothing.
    """
    if "if" not in s:
        return JSON
    condition = c.compile_body(s["if"], c.confined)
    then, otherwise = c.applied(s.get("then", True)), c.applied(s.get("else", True))
    return implies(condition, then, otherwise)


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
    return c.guard("object", c.unevaluated(s, "unevaluatedProperties", _keys_unevaluated))


def _keys_unevaluated(c: Compiler, s: dict[str, Any]) -> Validator[Any]:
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
        for conds, done in c.evaluations(s, "unevaluatedProperties")
    ]
    return union(*shapes)


def _unevaluated_items(c: Compiler, s: dict[str, Any]) -> Validator[Any]:
    """Return the arrays whose items no keyword or holding subschema evaluates are in a set.

    On each case, those are the items past the evaluated prefix that are in no ``contains``
    set evaluated there, so each item past it is in the set or in one of those, the keyword
    pushed into the case (Attouche et al. 2026, §6.6). An older draft's ``contains`` evaluates
    none (`_evaluated_beside`).
    """
    return c.guard("array", c.unevaluated(s, "unevaluatedItems", _items_unevaluated))


def _items_unevaluated(c: Compiler, s: dict[str, Any]) -> Validator[Any]:
    rest = c.compile(s["unevaluatedItems"])
    shapes: list[Validator[Any]] = []
    for conds, done in c.evaluations(s, "unevaluatedItems"):
        if done.every_item:
            shapes.append(intersection(*conds))
            continue
        prefix = [JSON] * done.prefix
        tail = union(rest, *done.contained)
        lists = _shorter(s, prefix)
        lists.append(Validator([*prefix, tail, ...]))
        shapes.append(intersection(*conds, union(*lists)))
    return union(*shapes)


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


class _Older(str):
    """A word `upgrade` writes that means in an older draft what no word of 2020-12 does.

    A name an ``$anchor`` may spell in one draft of the two alone, the empty name of draft
    2019-09's ``$recursiveAnchor``, and a flag draft-04 does not write as one. As a keyword:
    ``contains``, whose items draft 2020-12 evaluates (section 11.2) and draft 2019-09's
    ``unevaluatedItems`` does not read (section 9.3.1.3); and a recursion keyword of 2019-09's
    this package does not read. It equals the word as a `str`, and no JSON text parses to it.
    """

    __slots__ = ()


class _Rewritten(dict[str, Any]):
    """A schema object as `upgrade` writes it, with what the one it was read from says beside it.

    ``written`` is what a JSON Pointer of the document, which names a place in its author's text
    (RFC 6901), finds by each keyword left out here, or written under another name, that holds a
    schema: draft 2020-12 leaves open what a reference means there (section 9.4.2), and it is
    read in ``draft``, the draft of the object, as python-jsonschema and jsonschema-rs read it.
    So is a schema a reference names in a value no keyword reads (`Compiler._in_a_value`), which
    asks the draft of the root of a resource too: its ``$schema`` tells it (`_FROM`), or it is one
    of these. A `dict` to every other reader, and dearer to look in than a plain one, which any
    object that leaves nothing out stays.
    """

    __slots__ = ("draft", "written")

    def __init__(self, held: dict[str, Any], written: dict[str, Any], draft: int | None) -> None:
        super().__init__(held)
        self.written = written
        self.draft = draft

    def copy(self) -> _Rewritten:
        return _Rewritten(self, self.written.copy(), self.draft)


def _written_from(schema: object) -> tuple[int | None] | None:
    """Return the draft `upgrade` wrote a schema object from, or None where it does not tell."""
    if isinstance(schema, _Rewritten):
        return (schema.draft,)
    named = id(schema.get("$schema")) if isinstance(schema, dict) else None
    return (_DRAFT_FROM[named],) if named in _DRAFT_FROM else None


def _is_older(schema: dict[str, Any], keyword: str) -> bool:
    """Return whether `upgrade` wrote the ``keyword`` a schema object holds for an older draft."""
    return any(isinstance(key, _Older) and key == keyword for key in schema)


def _is_anchor(value: object) -> bool:
    """Return whether ``value`` is a name its document's draft lets ``$anchor`` spell."""
    if isinstance(value, _Older):
        return expression(_OLDER_ANCHOR).fullmatch(value) is not None
    return isinstance(value, str) and _ANCHOR.fullmatch(value) is not None


#: The keywords holding one subschema that applies to a value, in every draft that knows them.
#: ``contentSchema``, an annotation, applies to none, and an older draft's ``additionalItems``
#: is read beside the ``items`` it qualifies.
_ONE = frozenset(
    {
        *("not", "if", "then", "else", "additionalProperties", "propertyNames", "contains"),
        *("items", "unevaluatedItems", "unevaluatedProperties"),
    }
)
#: The keywords holding one subschema in some draft, applied to a value or not.
_ONE_IN_SOME = _ONE | {"contentSchema", "additionalItems"}
#: The keywords holding a list of subschemas.
_LISTS = frozenset({"allOf", "anyOf", "oneOf", "prefixItems"})
#: The keywords holding a map of subschemas.
_MAP = frozenset(
    {
        *("properties", "patternProperties", "definitions", "$defs", "dependentSchemas"),
        "dependencies",
    }
)
#: What each keyword holding subschemas holds, as `Compiler.at` steps into it: a map of them, a
#: list, or one; a keyword missing holds a value, which no step enters.
_HOLDS: Mapping[str, str] = {
    **dict.fromkeys(_ONE | {"contentSchema"}, "schema"),
    **dict.fromkeys(_LISTS, "list"),
    **dict.fromkeys(_MAP, "map"),
}

#: And in some draft, as `upgrade` writes what a pointer finds by an older one's.
_HOLDS_IN_SOME = {**_HOLDS, "additionalItems": "schema"}

#: What each keyword's value must be for the draft 2020-12 meta-schema to admit it. A count
#: is checked where it is read (`_count`), a subschema where it is compiled.
_SHAPES: Mapping[str, Callable[[object], bool]] = {
    # The document's is read by `_read_root`: this one is of a schema object it does not hold.
    "$schema": lambda v: not isinstance(v, str) or v not in OLDER,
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
    "$dynamicAnchor": lambda v: isinstance(v, _Older) or _is_anchor(v),
    "$anchor": _is_anchor,
    "uniqueItems": lambda v: isinstance(v, bool),
    **dict.fromkeys(_ONE, _is_schema),
    **dict.fromkeys(_LISTS, _are_schemas),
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
#: One as draft 2019-09's writes it, and as drafts 7 and 6 write the fragment of an ``$id``.
_OLDER_ANCHOR = r"[A-Za-z][-A-Za-z0-9.:_]*"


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
            raise Unsupported(_misheld(keyword, value))
        if group is not None and group not in read:
            read.append(group)
    return read


def _misheld(keyword: str, value: Any) -> str:
    """Return the refusal of a ``value`` that no schema holds at ``keyword``."""
    if keyword in _FLAGS and isinstance(value, _Older):
        return f"keyword {keyword!r} holds {value:.60}, as no draft-04 schema may"
    if keyword == "$schema":
        return _through_upgrade(OLDER[value])
    return f"keyword {keyword!r} holds {value!r:.60}, as no schema may"


def shaped(keyword: str, value: Any) -> Any:
    """Return ``value``, or refuse it where no schema holds it at ``keyword``."""
    if not _SHAPES[keyword](value):
        raise Unsupported(_misheld(keyword, value))
    return value


#: The keywords a failure is read through and not named by, whose subschemas the walk enters.
_ENTERED = frozenset({"allOf", "$ref", "if", "then", "else", "dependentSchemas"})

#: The keywords whose subschemas evaluate an object's fields or an array's items, which
#: ``unevaluatedProperties`` and ``unevaluatedItems`` leave out (draft 2020-12, section 11).
_EVALUATING = (
    *("properties", "patternProperties", "additionalProperties", "prefixItems", "items"),
    *("contains", "minContains", "maxContains", "allOf", "anyOf", "oneOf", "$ref"),
    *("$dynamicRef", "if", "then", "else", "dependentSchemas", "dependencies"),
)

#: The keywords that refuse a value for its kind.
_OF_KINDS = frozenset({"type", "const", "enum"})

#: The keywords that make a failure of each code, where the code tells them from the others.
_OF_CODE: Mapping[object, frozenset[str]] = {
    "bool_type": _OF_KINDS,
    "dict_type": _OF_KINDS,
    "list_type": _OF_KINDS,
    "none_type": _OF_KINDS,
    "string_type": _OF_KINDS,
    "unexpected_match": frozenset({"not"}),
    "too_short": frozenset({"minLength", "minItems", "minProperties"}),
    "too_long": frozenset({"maxLength", "maxItems", "maxProperties"}),
    "list_length": frozenset({"const", "enum", "minItems"}),
    "string_pattern_mismatch": frozenset({"pattern", "const", "enum", "format"}),
}

#: The keywords that refuse a value whole for a part of it no keyword of the document reads.
_READING_WHOLE = ("const", "enum", "unevaluatedProperties", "unevaluatedItems")

#: The keywords a keyword depends on, beside which it is compiled to be named.
_BESIDE: Mapping[str, tuple[str, ...]] = {
    "items": ("prefixItems",),
    "minContains": ("contains",),
    "maxContains": ("contains",),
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


def _place(keyword: str) -> int:
    """Return where `Compiler.keywords_failed` names a keyword among those of its object."""
    return _RANK.get(keyword, _ASSERTED)


#: The most branches of a union asked of a value one by one, each compiled already, where one set
#: of them all would be built (`Compiler._told`).
_ASKED_ALONE = 4

#: The failures of a branch read to tell whether a report is of it (`Compiler._making`).
_REPORTED = 64

#: The keywords that refuse no value of their own: the ones walked into, the ones that name a
#: schema, and the annotations. A ``format`` is read as the compiler reads it (draft 2020-12,
#: section 7.2.2): one that asserts refuses as its own keyword, and one that annotates none.
_REFUSING_NONE = _ENTERED | (ANNOTATIONS - {"format"}) | {"$id", "$anchor", "$dynamicAnchor"}

#: The keywords that apply a subschema to the value their own object reads (`_in_place`).
_APPLIED_IN_PLACE = frozenset(
    {"allOf", "$ref", "anyOf", "oneOf", "if", "dependentSchemas", "dependencies"}
)


def _escaped(token: str) -> str:
    """Return a JSON pointer's reference token for ``token`` (RFC 6901, section 3)."""
    return token.replace("~", "~0").replace("/", "~1")


#: Keywords draft 2020-12 couples, and those that refine one kind by one property of it, its
#: order or its length: each group compiles once, from all its members.
_GROUPS: Mapping[str, str] = {
    "maximum": "minimum",
    "exclusiveMinimum": "minimum",
    "exclusiveMaximum": "minimum",
    "maxLength": "minLength",
    "pattern": "minLength",
    "maxItems": "minItems",
    "maxProperties": "minProperties",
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
    "minLength": _string,
    "items": _items,
    "minItems": _item_count,
    "contains": _contains,
    "properties": _object,
    "propertyNames": _property_names,
    "uniqueItems": _unique_items,
    "minProperties": _key_count,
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


#: Whether a count is one no reader refuses: any other is `_count`'s, in the order written.
_is_read_count: Callable[[object], bool] = lambda v: type(v) is int and v in range(2**31)  # noqa: E731
#: The keywords that beside the ``type`` of an array or of an object, and annotations, are one
#: group (`Compiler._contained`), with the two counting its items or keys, the shape of each one's
#: value, the reader of the group, the two and their reader.
_CONTAINING: Mapping[
    str,
    tuple[
        frozenset[str],
        Sequence[tuple[str, Callable[[object], bool]]],
        Callable[[Compiler, dict[str, Any]], Validator[Any]],
        frozenset[str],
        Callable[[Compiler, dict[str, Any]], Validator[Any]],
    ],
] = {
    named: (
        _KIND_AND_FORMAT.union(own, counts),
        [(keyword, _SHAPES.get(keyword, _is_read_count)) for keyword in (*own, *counts)],
        reader,
        frozenset(counts),
        counter,
    )
    for named, own, reader, counts, counter in (
        ("array", ("items",), _items, ("minItems", "maxItems"), _item_count),
        (
            "object",
            ("properties", "required", "additionalProperties"),
            _object,
            ("minProperties", "maxProperties"),
            _key_count,
        ),
    )
}

#: The types of a length and of a bound a reader takes: any other is `_checked`'s to refuse, or
#: `_count`'s to read.
_LENGTHS_READ = frozenset({int, _Absent})
_BOUNDS_READ = frozenset({int, float, _Absent})


def _sized_string(_c: Compiler, s: dict[str, Any]) -> Validator[Any] | None:
    least, most = s.get("minLength", _ABSENT), s.get("maxLength", _ABSENT)
    return _strings_between(least, most) if {type(least), type(most)} <= _LENGTHS_READ else None


@functools.lru_cache(maxsize=4096)
def _strings_between(least: object, most: object) -> Validator[Any]:
    """Return the strings between two lengths, either `_ABSENT`, kept as `_literal_set`."""
    lengths = {"minLength": least, "maxLength": most}
    held = {keyword: length for keyword, length in lengths.items() if length is not _ABSENT}
    return Validator(_of_length(str, held, "minLength", "maxLength"))


def _matched_string(c: Compiler, s: dict[str, Any]) -> Validator[Any] | None:
    lengths = {type(s[keyword]) for keyword in ("minLength", "maxLength") if keyword in s}
    if type(s["pattern"]) is not str or not _LENGTHS_READ.issuperset(lengths):
        return None
    return Validator(_texts(c, s)) if lengths else search(s["pattern"], c.patterns)


def _listed_string(c: Compiler, s: dict[str, Any]) -> Validator[Any] | None:
    listed = s["enum"] if "enum" in s else [s["const"]]
    strings = isinstance(listed, list) and set(map(type, listed)) == {str}
    return _strings_set(tuple(listed), c.patterns) if strings else None


def _bounded_number(_c: Compiler, s: dict[str, Any]) -> Validator[Any] | None:
    held = [s.get(keyword, _ABSENT) for keyword in _BOUNDS]
    return _numbers_between(s["type"], *held) if _BOUNDS_READ.issuperset(map(type, held)) else None


@functools.lru_cache(maxsize=4096)
def _numbers_between(named: str, *held: Any) -> Validator[Any]:
    """Return the numbers of a kind within the bounds of `_BOUNDS`, each `_ABSENT` or a number.

    Two spellings of a bound are one key of the table, and one bound (`_bound`).
    """
    markers = [
        marker(_bound(value))
        for marker, value in zip(_BOUNDS.values(), held, strict=True)
        if value is not _ABSENT
    ]
    return intersection(_number(*markers), KINDS[named])


#: The key of `_REFINING` for a schema object with no ``type``, which none may name.
_UNTYPED = ""
#: What reads a schema object of one ``type``, or of none, and one refinement at once
#: (`Compiler._refined`): a keyword telling the refinement, the keywords an object of it holds,
#: and the reader of their values.
_REFINING: Mapping[
    str,
    Sequence[
        tuple[str, frozenset[str], Callable[[Compiler, dict[str, Any]], Validator[Any] | None]]
    ],
] = {
    named: [
        (keyword, beside.union(readers), reader)
        for readers in refinements
        for keyword, reader in readers.items()
    ]
    for named, beside, refinements in (
        (
            _UNTYPED,
            _KIND_AND_FORMAT - {"type"},
            ({"enum": _listed_string}, {"const": _listed_string}),
        ),
        (
            "string",
            _KIND_AND_FORMAT,
            (
                {"enum": _listed_string},
                # A pattern's reader takes the lengths beside it, and theirs meets none.
                {
                    "pattern": _matched_string,
                    "minLength": _sized_string,
                    "maxLength": _sized_string,
                },
                {"const": _listed_string},
            ),
        ),
        ("integer", _KIND_AND_FORMAT, (dict.fromkeys(_BOUNDS, _bounded_number),)),
        ("number", _KIND_AND_FORMAT, (dict.fromkeys(_BOUNDS, _bounded_number),)),
    )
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
    listed = _candidates(schema, depth)
    if listed is None:
        return None
    spelled = [v for value in listed for v in _spelled(_as_json(value))]
    compiled = Compiler(schema if root is None else root).compile(schema)
    # A Python value is told by its type, and a float by its digits: ``0.0`` and ``-0.0`` are two.
    once = {
        (type(value), value.hex() if isinstance(value, float) else value): value
        for value in spelled
    }
    return [value for value in once.values() if compiled.is_valid(value)]


def _candidates(schema: object, depth: int) -> list[Any] | None:
    """Return the values a keyword of ``schema`` or of an ``allOf`` member lists, else None.

    They hold every value the schema admits, and others the rest of it refuses: a member's are
    not met with the member, since the schema they are filtered by holds it (`finite`).
    """
    if not isinstance(schema, dict):
        return [] if schema is False else None
    # Counted from 0, the object at `MAX_SCHEMA_DEPTH` is the first past the depth
    # `Compiler._compile_object` takes, so no compiled schema holds it.
    if depth >= MAX_SCHEMA_DEPTH:
        return None
    if "enum" in schema:
        listed = schema["enum"]
        if not isinstance(listed, list):
            shaped("enum", listed)
    elif "const" in schema:
        listed = [schema["const"]]
    elif schema.get("type") == "boolean":
        listed = [True, False]
    elif schema.get("type") == "null":
        listed = [None]
    else:
        for member in shaped("allOf", schema["allOf"]) if "allOf" in schema else ():
            if (listed := _candidates(member, depth + 1)) is not None:
                return listed
        return None
    return None if any(isinstance(value, (list, dict)) for value in listed) else listed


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


#: The keywords whose values bound a range or step it.
_RANGE_WORDS = ("minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum", "multipleOf")
#: Every key a range's schema may hold.
_RANGE_KEYS = frozenset({"type", *_RANGE_WORDS}) | ANNOTATIONS


def interval(schema: object) -> Interval | None:
    """Return the range a schema denotes when it is ``type``, bounds and a step alone.

    A fractional ``multipleOf`` is not a step: it is opaque (`_multiple_of`), so a schema
    carrying one is not a range. Nor is one with a non-finite bound, which ``json.loads``
    returns for ``1e400``: no exact rational denotes it. A ``format`` is read as the
    annotation it is unless a compiler is asked to assert it.
    """
    # A tuple, not a set: `type` may be a list, which a set lookup would try to hash.
    if not isinstance(schema, dict) or schema.get("type") not in ("integer", "number"):
        return None
    if not _RANGE_KEYS.issuperset(schema):
        return None
    bounds = [schema[k] for k in _RANGE_WORDS if k in schema]
    if any(isinstance(b, bool) or not isinstance(b, (int, float)) for b in bounds):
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


#: The kinds a length bounds: the two keywords each reads its bounds from, and every key its
#: schema may hold.
_LENGTH_KEYS: Mapping[str, tuple[str, str, frozenset[str]]] = {
    kind: (low, high, frozenset({"type", low, high}) | ANNOTATIONS)
    for kind, low, high in (
        ("string", "minLength", "maxLength"),
        ("array", "minItems", "maxItems"),
        ("object", "minProperties", "maxProperties"),
    )
}


def length(schema: object) -> Length | None:
    """Return the length range a schema denotes when it is ``type`` and its length bounds alone.

    The reader beside `interval`: ``{"type": "string", "minLength": 2, "maxLength": 5}`` is a
    `Length` of strings from two to five code points, and an array's ``minItems`` and
    ``maxItems`` and an object's ``minProperties`` and ``maxProperties`` read alike. A count
    is read as the compiler reads it, ``2.0`` as the integer 2. A schema holding any other
    assertion, a ``type`` list, or a count no non-negative integer is, is no length range. A
    ``format`` is an annotation here, as `interval` reads it.
    """
    if not isinstance(schema, dict) or schema.get("type") not in ("string", "array", "object"):
        return None
    kind = schema["type"]
    low_key, high_key, read = _LENGTH_KEYS[kind]
    if not read.issuperset(schema):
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
    `Compiler.at` gives the object a failing keyword sits in, its references followed. So is a
    union of several objects, which their kind does not tell apart. How the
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
        # A record's own phrase tells it from no other record.
        return None if phrases.count(_KIND_WORDS["object"]) > 1 else phrases
    phrase = _kind_words(schema)
    return None if phrase is None else [phrase]


def _kind_words(schema: object) -> str | None:
    """Return the phrase of a schema of one kind: its kind and its range or length, or None."""
    if not isinstance(schema, dict) or not isinstance(kind := schema.get("type"), str):
        return None
    if kind not in _KIND_WORDS:
        return None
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

    An ``anyOf`` with no other assertion is the union of its branches; one that is itself such
    a union is flattened. A ``type`` list is the union of its kinds, each beside the keywords
    that read a value of it: a keyword admits every value of a kind it does not read (draft
    2020-12, section 7.6.1), so ``{"type": ["array", "null"], "items": s}`` is an array of
    ``s``, or null. A list beside any other keyword is None. A ``format`` may read any kind, so
    it stays beside each, and an ``anyOf`` beside one is None. Each branch compiles, against
    the same root, to a set whose union is the one ``schema`` compiles to, so a question about
    the union can be asked of each branch.
    """
    if not isinstance(schema, dict):
        return None
    keys = set(schema) - ANNOTATIONS
    if "format" in schema:
        keys.add("format")
    if keys == {"anyOf"} and _are_schemas(schema["anyOf"]) and len(schema["anyOf"]) > 1:
        out: list[object] = []
        for sub in schema["anyOf"]:
            out += branches(sub) or [sub]
        return out
    names = schema.get("type")
    if not isinstance(names, list) or not names[1:] or not _is_type(names):
        return None
    if keys - _READING_ONE_KIND.keys():
        return None
    held = [(key, _READING_ONE_KIND[key]) for key in schema if key in keys and key != "type"]
    return [
        {"type": name, **{key: schema[key] for key, kinds in held if name in kinds}}
        for name in names
    ]


#: The keywords that admit every value but a kind's, each beside the names of that kind, and the
#: two that may read any (draft 2020-12, sections 7.6.1 and 10.3, and validation, section 6).
_READING_ONE_KIND: Mapping[str, frozenset[str]] = {
    **dict.fromkeys(("type", "format"), frozenset(KINDS)),
    **dict.fromkeys(_RANGE_WORDS, frozenset({"integer", "number"})),
    **dict.fromkeys(("pattern", "minLength", "maxLength"), frozenset({"string"})),
    **dict.fromkeys(
        (
            *("items", "prefixItems", "contains", "minContains", "maxContains"),
            *("minItems", "maxItems", "uniqueItems"),
        ),
        frozenset({"array"}),
    ),
    **dict.fromkeys(
        (
            *("properties", "patternProperties", "additionalProperties", "propertyNames"),
            *("required", "dependentRequired", "dependentSchemas"),
            *("minProperties", "maxProperties"),
        ),
        frozenset({"object"}),
    ),
}


#: The codes valgebra's walk and parser write for a failure no schema makes (its error model,
#: "The set of codes"): a value nested past the walk's bound, one holding itself, one changed
#: while the walk read it, a document the parser refused. `Compiler.located` names no keyword
#: for one.
_NO_KEYWORD = frozenset(
    {"recursion_limit", "recursion_loop", "mutated_during_validation", "json_invalid"}
)
#: The characters a URI fragment holds as written (RFC 3986, section 3.5): any other is
#: percent-encoded, as a JSON Pointer in a fragment is (RFC 6901, section 6).
_FRAGMENT = "/?:@!$&'()*+,;=-._~"
#: Keywords drafts after 07 added. No older draft knows them, so in an older schema they
#: are annotations, and `upgrade` drops them rather than let draft 2020-12 assert them.
#: ``$defs`` stays: it asserts nothing in either draft, and holds the schemas a reference names.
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
        "contentSchema",
        "additionalItems",
    }
)


#: Draft-04 in a document of a later draft, where ``$id`` identifies each embedded resource
#: (draft 2020-12, section 9.3.1) and an ``id`` names nothing.
_HELD4 = -DRAFT4
#: Draft 2020-12 in a document of an older draft. A dialect not read here is read there in the
#: draft around it, and the keywords this package refuses beside their successors, which draft
#: 2020-12 does not define, are dropped as any other: a draft 2020-12 document's author meant
#: them. False as None is, which is draft 2020-12's own document.
_HELD2020 = 0
#: Draft 2019-09's recursion keywords, which `_rewrite_recursion` writes as
#: draft 2020-12's dynamic ones.
_RECURSION = frozenset({"$recursiveAnchor", "$recursiveRef"})
#: The keywords each older draft does not know, so reads as annotations: `upgrade` drops
#: them rather than let draft 2020-12 assert them. Draft-06 added `const`, `contains` and
#: `propertyNames`, and wrote draft-04's `id` as `$id`; draft-07 added `if`, `then` and `else`.
#: Each knows `additionalItems` beside an `items` array alone, where `_rewrite_items` reads it.
_UNKNOWN: Mapping[int | None, frozenset[str]] = {
    None: frozenset(),
    _HELD2020: _RECURSION | {"additionalItems"},
    # Draft 2019-09 knows all but what 2020-12 added.
    DRAFT2019: frozenset({"prefixItems", "$dynamicRef", "$dynamicAnchor", "additionalItems"}),
    7: _LATER,
    6: _LATER | {"if", "then", "else"},
    DRAFT4: _LATER | {"if", "then", "else", "const", "contains", "propertyNames", "$id"},
    _HELD4: _LATER | {"if", "then", "else", "const", "contains", "propertyNames"},
}


#: The drafts a ``contentSchema`` holds a schema in, and a ``$ref`` leaves its siblings.
_SINCE_2019 = frozenset({None, _HELD2020, DRAFT2019})
#: The keywords `_upgrade` writes anew in each draft: the dialect, every keyword holding
#: subschemas, and the ones an older draft names a schema by. Any other is copied as it stands.
_REWRITTEN: Mapping[int | None, frozenset[str]] = {
    draft: _ONE_IN_SOME | _LISTS | _MAP | named | {"$schema"}
    for draft, named in (
        (None, frozenset()),
        (_HELD2020, frozenset()),
        (DRAFT2019, {"$anchor"}),
        (7, {"$id"}),
        (6, {"$id"}),
        (DRAFT4, {"id"}),
        (_HELD4, {"$id"}),
    )
}
#: Draft-04 in either document, and the keywords it writes as flags.
_FLAGGING = frozenset({DRAFT4, _HELD4})
_FLAGS = frozenset({"exclusiveMinimum", "exclusiveMaximum"})
#: The ``$schema`` `upgrade` writes in a document of each draft: draft 2020-12's URI, in a string
#: object for each, by whose identity the compiler knows the draft. An instance of a subclass of
#: `str` would tell it too, and jsonschema-rs reads none.
_FROM = {draft: DRAFT.encode().decode() for draft in _UNKNOWN}
_DRAFT_FROM = {id(named): draft for draft, named in _FROM.items()}
#: The keywords of each draft that `_upgrade` rewrites or drops.
_CHANGED: Mapping[int | None, frozenset[str]] = {
    draft: _REWRITTEN[draft]
    | unknown
    | (frozenset() if draft in _SINCE_2019 else {"$ref"})
    | (_FLAGS if draft in _FLAGGING else frozenset())
    | (_RECURSION if draft == DRAFT2019 else frozenset())
    for draft, unknown in _UNKNOWN.items()
}


def upgrade(schema: object, draft: int | Literal["declared"] | None = "declared") -> object:
    """Rewrite an older schema into the draft 2020-12 one with the same meaning.

    It is read in the draft its ``$schema`` declares, and in draft 7 where it holds none; a caller
    who knows the draft gives it, `older`'s answer among them.

    The keywords whose meaning changed: an ``items`` array is ``prefixItems``, with
    ``additionalItems`` as ``items``; ``dependencies`` splits into ``dependentRequired``
    and ``dependentSchemas``; and a ``$ref`` overrides its siblings, so they are dropped,
    but for ``definitions`` and ``$defs``, which a pointer may name. ``definitions`` keeps
    its name, so every JSON pointer into the document still resolves. A keyword the draft
    does not know is an annotation there and is dropped (`_UNKNOWN`). Draft-04 also writes
    ``exclusiveMinimum`` and ``exclusiveMaximum`` as flags on ``minimum`` and ``maximum``,
    and ``$id`` as ``id``, beside which an ``$id`` is one more keyword it does not know. An
    ``$id`` fragment that is a plain name names its schema object as draft 2020-12's
    ``$anchor`` does, and is written as one; any other fragment names nothing a reference
    resolves to. Only the keywords that hold subschemas are descended into: a property named
    ``items`` is a name, not a keyword. A keyword holding a value no schema of the draft may is
    written so that the compiler refuses it where it is read. `ignored_keywords` lists what is
    dropped, read from the document given.

    Draft 2019-09 differs less: a ``$ref`` keeps its siblings, ``dependencies`` is left for the
    compiler to read, and the array ``items`` is the one change of meaning, beside its
    recursion and what its ``contains`` evaluates. Its ``$recursiveAnchor: true`` is a
    ``$dynamicAnchor`` whose name is empty, on the root of a resource, and its
    ``$recursiveRef: "#"`` the ``$dynamicRef: "#"`` that reads it, as the draft 2020-12 release
    notes say the two pairs agree. A ``$recursiveAnchor: true`` starting no resource, and a
    ``$recursiveRef`` of any other value, are refused where they are read.

    A schema object inside the document that names another of these drafts by a ``$schema`` is
    rewritten from that draft, and draft 2020-12's is copied, which ``draft=None`` asks for the
    whole document: each embedded resource may declare its dialect (draft 2020-12, section 9.3.2).
    One naming any other dialect is read in the draft around it. A draft 2020-12 document with no
    such schema inside is returned itself, so ``upgrade(document, older(document))`` is the document
    a `Compiler` reads, whatever its draft.

    What an older draft means and draft 2020-12 has no word for is an `_Older`, and what a pointer
    finds by a keyword dropped or renamed is held beside its object (`_Rewritten`). No JSON text
    parses to either, so a document written out as JSON and read back loses both.
    """
    if draft == "declared":
        # One declaring a dialect not read here is left for the compiler to refuse by its name.
        draft = older(schema) if isinstance(schema, dict) and "$schema" in schema else 7
    return _upgrade_root(schema, draft)


def _upgrade_root(schema: object, draft: int | None) -> object:
    """Return `upgrade`'s reading of a document in the draft given."""
    names_older = _check_nesting(schema)
    return _upgrade(schema, draft, root=True) if draft or names_older else schema


def _upgrade(schema: object, draft: int | None, *, root: bool = False) -> object:
    if not isinstance(schema, dict):
        return schema
    if schema.keys().isdisjoint(_CHANGED[draft]):
        # Most schema objects hold no keyword a draft changed, and are the same read as 2020-12.
        return _Rewritten(schema, {}, draft) if root else schema
    if "$schema" in schema and not root:
        draft = _declared(schema, draft)
    if "$ref" in schema and draft and draft != DRAFT2019:
        return _upgrade_ref(schema, draft)
    if draft in _FLAGGING and not schema.keys().isdisjoint(_FLAGS):
        schema = _upgrade_flags(schema)
    out: dict[str, Any] = {}
    written: dict[str, Any] = {}
    unknown, rewritten = _UNKNOWN[draft], _REWRITTEN[draft]
    for key, value in schema.items():
        if key in unknown:
            if isinstance(value, _MAY_BE_NAMED):
                _rewrite(written, schema, key, value, draft)
        elif key not in rewritten:
            # Most keywords hold a value whose meaning no draft changed.
            out[key] = value
        elif renamed := _rewrite(out, schema, key, value, draft):
            written |= renamed
    if draft == DRAFT2019 and ("$recursiveRef" in out or "$recursiveAnchor" in out):
        _rewrite_recursion(out, resource=root or isinstance(schema.get("$id"), str))
    if written or ((root or "$id" in out) and "$schema" not in out):
        return _Rewritten(out, written, draft)
    return out


def _declared(schema: dict[str, Any], around: int | None) -> int | None:
    """Return the draft a schema object holding a ``$schema`` is read in, inside a document.

    Draft 2020-12 lets an embedded resource name a dialect of its own (section 9.3.2), and has a
    ``$schema`` stand on no other schema object (section 8.1.1). Draft 2019-09 leaves both to the
    implementation (section 8.1.1). Each is read in the draft it names, as python-jsonschema and
    jsonschema-rs read it, and one naming none of the drafts here in the draft ``around`` it.
    """
    if _is_this_draft(schema["$schema"]):
        return None if around is None else _HELD2020
    draft = older(schema)
    return _HELD4 if draft == DRAFT4 and around != DRAFT4 else draft or around


#: The types of a value a pointer finds a schema by, itself one or holding one.
_MAY_BE_NAMED = (dict, list, bool)
#: The keyword `_rewrite` writes for a ``contains`` that evaluates no item.
_CONTAINS = _Older("contains")


def _rewrite(
    out: dict[str, Any], schema: dict[str, Any], key: str, value: Any, draft: int | None
) -> dict[str, Any] | None:
    """Write into ``out`` what the keyword ``key`` of a ``schema`` of ``draft`` is in 2020-12.

    Return what a pointer finds by the keywords of the older draft written under other names.
    """
    if key == "items" and isinstance(value, list) and draft:
        return _rewrite_items(out, schema, value, draft)
    if key == "additionalItems" and draft and isinstance(schema.get("items"), list):
        # Written with the `items` it qualifies: once, or a nest of them doubles at each level.
        return None
    if key == "dependencies" and draft and draft != DRAFT2019:
        return _rewrite_dependencies(out, value, draft)
    if key in _ONE_IN_SOME:
        out[_CONTAINS if key == "contains" and draft else key] = _upgrade(value, draft)
    elif key in _MAP and isinstance(value, dict):
        out[key] = {k: _upgrade(v, draft) for k, v in value.items()}
    elif key in _LISTS and isinstance(value, list):
        out[key] = [_upgrade(v, draft) for v in value]
    elif key == "$schema":
        # In a draft 2020-12 document, a dialect not read here stays, for the compiler to refuse.
        out[key] = value if draft is None and value != DRAFT else _FROM[draft]
    elif key in ("$id", "id") and isinstance(value, str):
        out |= _upgrade_id(value)
    elif key == "$anchor" and isinstance(value, str) and (":" in value or value[:1] == "_"):
        # The names one of the two drafts admits and the other does not.
        out[key] = _Older(value)
    else:
        out[key] = value
    return None


def _rewrite_recursion(out: dict[str, Any], *, resource: bool) -> None:
    """Write the recursion keywords of draft 2019-09 in ``out`` as the dynamic ones of 2020-12.

    One this package does not read is marked, for the compiler to refuse (`_no_recursion`).
    """
    for key in ("$recursiveRef", "$recursiveAnchor"):
        if key not in out:
            continue
        value = out.pop(key)
        if key == "$recursiveRef" and value == "#":
            out["$dynamicRef"] = value
        elif key == "$recursiveRef" or (value is True and not resource):
            out[_Older(key)] = value
        elif value is True:
            out["$dynamicAnchor"] = _Older()


def _no_recursion(keyword: str, value: object) -> str:
    """Return why a recursion keyword of draft 2019-09 is refused where it is read."""
    if not isinstance(keyword, _Older):
        return f"keyword {keyword!r} is not supported"
    if keyword == "$recursiveRef":
        # Draft 2019-09 defines the keyword for "#" alone (section 8.2.4.2.1).
        return f"keyword '$recursiveRef' holds {value!r:.60}, not '#'"
    # Draft 2019-09's text reads one anywhere in the scope, by its resource's root, and the
    # 2020-12 release notes hold it to a root: the two part off a root.
    return "keyword '$recursiveAnchor' on a schema object that starts no resource"


def _upgrade_ref(schema: dict[str, Any], draft: int) -> dict[str, Any]:
    """Return a ``$ref`` without the siblings an older draft ignores, but the definitions."""
    if len(schema) == 1:
        return schema
    out: dict[str, Any] = {"$ref": schema["$ref"]}
    written: dict[str, Any] = {}
    rewritten = _REWRITTEN[draft]
    for key, value in schema.items():
        if key not in rewritten and not isinstance(value, _MAY_BE_NAMED):
            continue
        into = out if key in ("definitions", "$defs") and isinstance(value, dict) else written
        if renamed := _rewrite(into, schema, key, value, draft):
            written |= renamed
    return _Rewritten(out, written, draft) if written else out


def _upgrade_flags(schema: dict[str, Any]) -> dict[str, Any]:
    """Return a draft-04 schema object with its exclusive flags as the bounds of 2020-12."""
    out = dict(schema)
    for bound, exclusive in (("minimum", "exclusiveMinimum"), ("maximum", "exclusiveMaximum")):
        if exclusive not in out:
            continue
        flag = out.pop(exclusive)
        if not isinstance(flag, bool):
            # Draft-04's meta-schema makes it a flag; read as draft 2020-12's number, it would
            # assert a bound the schema never wrote, so it is no number for the compiler either.
            out[exclusive] = _Older(repr(flag))
        elif flag and bound in out:
            out[exclusive] = out.pop(bound)
    return out


def _upgrade_id(value: str) -> dict[str, Any]:
    """Return an older ``$id`` as a base URI and the ``$anchor`` its fragment names."""
    base, _, fragment = value.partition("#")
    out: dict[str, Any] = {"$id": base} if base else {}
    if _ANCHOR.fullmatch(fragment):
        out["$anchor"] = fragment
    elif expression(_OLDER_ANCHOR).fullmatch(fragment):
        out["$anchor"] = _Older(fragment)
    return out


def _rewrite_items(
    out: dict[str, Any], schema: dict[str, Any], items: list[Any], draft: int
) -> dict[str, Any]:
    """Write an ``items`` array and its ``additionalItems`` as ``prefixItems`` and ``items``."""
    written: dict[str, Any] = {"items": [_upgrade(v, draft) for v in items]}
    out["prefixItems"] = written["items"]
    if "additionalItems" in schema:
        out["items"] = written["additionalItems"] = _upgrade(schema["additionalItems"], draft)
    return written


def _rewrite_dependencies(out: dict[str, Any], value: object, draft: int) -> dict[str, Any] | None:
    """Split ``dependencies`` into ``dependentRequired`` and ``dependentSchemas``."""
    if not isinstance(value, dict):
        out["dependencies"] = value
        return None
    read = {name: _upgrade(dep, draft) for name, dep in value.items()}
    for keyword, names in (("dependentRequired", True), ("dependentSchemas", False)):
        if held := {name: dep for name, dep in read.items() if isinstance(dep, list) is names}:
            out[keyword] = held
    return {"dependencies": read}


#: The keywords of each draft that have no effect without another beside them, and which it is:
#: ``then`` and ``else`` by draft 2020-12's sections 10.2.2.2 and 10.2.2.3, the two counts by its
#: validation vocabulary's 6.4.4 and 6.4.5, and draft-04's flags, each of which says how the bound
#: beside it is read.
_IDLE_WITHOUT: Mapping[int | None, Mapping[str, str]] = {
    draft: {"exclusiveMinimum": "minimum", "exclusiveMaximum": "maximum"}
    if draft in _FLAGGING
    else {
        name: beside
        for name, beside in (
            ("then", "if"),
            ("else", "if"),
            ("minContains", "contains"),
            ("maxContains", "contains"),
        )
        if name not in unknown
    }
    for draft, unknown in _UNKNOWN.items()
}
#: The other keywords each draft's meta-schema defines, beside `ANNOTATIONS`, by the name `older`
#: gives the draft: None is draft 2020-12's. ``additionalItems`` is read beside an ``items`` array
#: alone.
_READ_BY: Mapping[int | None, frozenset[str]] = {
    draft: (SUPPORTED | REFUSED).difference(unknown, _IDLE_WITHOUT[draft])
    | ANNOTATIONS
    | ({"id"} if draft == DRAFT4 else frozenset())
    for draft, unknown in _UNKNOWN.items()
}
#: The keywords drafts 7, 6 and 4 read in a schema object holding a ``$ref``.
_READ_BESIDE_REF = ANNOTATIONS | {"$ref"}
#: Every keyword that holds a schema in some draft.
_HOLDING = _MAP | _LISTS | _ONE_IN_SOME
#: A place in a document: the place around it and the token that leads from there, ``()`` the root.
_Place: TypeAlias = "tuple[()] | tuple[_Place, str | int]"


@functools.lru_cache(maxsize=64)
def _read_with(draft: int | None, keywords: frozenset[str]) -> frozenset[str]:
    """Return the keywords ``draft`` reads in a document whose caller registers ``keywords``."""
    return _READ_BY[draft] | keywords


def _pointer(place: _Place) -> str:
    """Return the JSON Pointer (RFC 6901) from the root of a document to ``place``."""
    tokens: list[str] = []
    while place:
        place, token = place
        tokens.append(f"/{_escaped(str(token))}")
    return "".join(reversed(tokens))


def ignored_keywords(schema: object, keywords: Collection[str] = ()) -> list[tuple[str, str]]:
    """Return each keyword of a document that its draft ignores, with its location.

    A keyword a draft does not define is read as an annotation (draft 2020-12, section 6.5),
    so a misspelled bound bounds nothing, and the schema without it is the same set. Listed
    are the keywords the draft's meta-schema does not define, a later draft's among them, each
    sibling of a ``$ref`` in drafts 7, 6 and 4, an ``additionalItems`` beside no ``items`` array,
    and a keyword its draft gives no effect without the one it stands beside (`_IDLE_WITHOUT`), as a
    ``then`` beside no ``if``. One of `ANNOTATIONS` asserts nothing by its definition and is not
    listed, and neither is one ``keywords`` names, which the caller registers, but beside such a
    ``$ref``.

    The document is the author's, as written before `upgrade`, and the draft the one its
    ``$schema`` names, or draft 2020-12 where `older` names none. A location is the JSON
    Pointer (RFC 6901) from its root to the keyword, which is its last token, in a pair as
    `Compiler.keywords_failed` returns one. Each schema object a keyword holds is read, one in
    ``$defs`` or ``contentSchema`` that no reference names among them, in the draft it declares
    (`_declared`), and none below a keyword listed: a reference's target in OpenAPI's
    ``components`` is asked by a call of its own, and so is a document supplied beside this one.

    Most documents list no keyword, so a pointer is written for one listed alone, from the places
    around it, and a schema object of known keywords that hold no schema is read by its names.
    """
    _check_nesting(schema)
    registered = frozenset(keywords)
    found: list[tuple[str, str]] = []
    pending: list[tuple[_Place, object, int | None]] = [((), schema, older(schema))]
    while pending:
        place, node, draft = pending.pop()
        if not isinstance(node, dict):
            continue
        if "$schema" in node and place:
            draft = _declared(node, draft)
        idle = _IDLE_WITHOUT[draft]
        known = _read_with(draft, registered)
        if "$ref" in node and draft not in _SINCE_2019:
            # An annotation the caller names asserts, but beside such a `$ref`.
            known, idle = _READ_BESIDE_REF.difference(keywords) | {"$ref"}, {}
        elif draft and isinstance(node.get("items"), list):
            known |= {"additionalItems"}
        if _HOLDING.isdisjoint(node) and known.issuperset(node):
            continue
        inside: list[tuple[_Place, object, int | None]] = []
        for keyword, value in node.items():
            if keyword not in known and idle.get(keyword) not in node:
                found.append((keyword, _pointer((place, keyword))))
            elif keyword not in _HOLDING:
                continue
            elif keyword in _MAP and isinstance(value, dict):
                at = (place, keyword)
                inside += [((at, name), sub, draft) for name, sub in value.items()]
            elif isinstance(value, list) and (keyword in _LISTS or keyword == "items"):
                at = (place, keyword)
                inside += [((at, i), sub, draft) for i, sub in enumerate(value)]
            elif keyword in _ONE_IN_SOME and (keyword != "contentSchema" or draft in _SINCE_2019):
                inside.append(((place, keyword), value, draft))
        # The last pushed is read first: the keywords come in the document's order.
        pending += reversed(inside)
    return found


#: How deep a document may nest arrays and objects: twice the schema depth the compiler
#: takes, since a schema level puts at most two on a path (a keyword's list or map, then
#: the subschema). It keeps every recursive walk of a document, and of a constant inside
#: one, inside Python's recursion limit.
MAX_NESTING = 2 * MAX_SCHEMA_DEPTH


def _check_nesting(document: object) -> bool:
    """Refuse a document that nests arrays and objects past `MAX_NESTING`, without recursing.

    Return whether a schema or a value inside it names an older draft by a ``$schema``, which the
    one walk over the whole document learns too. The walk reads a level at a time and keeps the
    values of the next one that are no scalar: a scalar, most of a document, is held nowhere. What
    is kept is told an array or an object where it is read, one test for each and not two.
    """
    names_older = False
    level: list[Any] = [document]
    depth = 1
    while level:
        if depth > MAX_NESTING and any(isinstance(node, (dict, list)) for node in level):
            msg = f"the document nests past {MAX_NESTING} arrays and objects"
            raise Unsupported(msg)
        below: list[Any] = []
        for node in level:
            held = node
            if isinstance(node, dict):
                if "$schema" in node and depth > 1 and older(node):
                    names_older = True
                held = node.values()
            elif not isinstance(node, list):
                continue
            for child in held:
                if type(child) in _LEAVES:
                    continue
                below.append(child)
        level = below
        depth += 1
    return names_older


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
    if not isinstance(uri, str) or uri in _THIS_DRAFT or uri in OLDER:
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

    A schema inside it that declares one of those drafts is upgraded from that one. A document
    with no ``$schema`` is draft 2020-12, as the Model Context Protocol states, and one naming
    any other dialect raises `UnsupportedDialect`. With ``assert_format``, a ``format`` this
    package reads asserts rather than annotates, and any other raises `Unsupported`; given
    names, such as `INTEGER_FORMATS`, those assert and any other annotates. ``documents``
    maps a URI to the document a reference to it names; one declaring no ``$schema`` is read in
    the dialect of the document compiled. ``keywords`` maps a name to a `Keyword` the caller
    registers, which asserts as a predicate where any other keyword outside the vocabularies is
    an annotation. A ``$schema`` naming a meta-schema among ``documents`` is read as `dialect`
    reads it, ``vocabularies`` mapping a vocabulary's URI to the keywords it defines.
    """
    read = dialect(schema, documents or {}, vocabularies or {})
    if read is not None and isinstance(schema, dict):
        # The dialect is draft 2020-12's vocabularies and the registered ones, read as such.
        schema = {**schema, "$schema": DRAFT}
        keywords = {**read, **(keywords or {})}
    if documents and isinstance(schema, dict) and isinstance(schema.get("$schema"), str):
        documents = in_dialect(documents, schema["$schema"])
    schema = _upgrade_root(schema, older(schema))
    return compile_with_fallbacks(
        schema,
        schema,
        assert_format=assert_format,
        documents=documents,
        keywords=keywords,
        nesting_read=True,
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
    so it is passed over. ``nesting_read`` says the root's nesting is read and its older schemas
    are rewritten, as `compile_schema` has done.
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
    draft = older(document)
    named = document.get("$schema", DRAFT) if isinstance(document, dict) else DRAFT
    if draft is None and not _is_this_draft(named):
        msg = f"$schema {named!r}: this dialect is not supported"
        raise UnsupportedDialect(msg)
    return _upgrade_root(document, draft)
