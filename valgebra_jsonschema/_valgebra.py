"""Every valgebra name the package uses, and the recipes it composes from them.

Nothing else in the package imports valgebra: a valgebra release that renames or moves
a name is one file's edit here, and a test holds the boundary. The names come from the
``valgebra`` package, whose ``__all__`` is the supported surface, never from the
extension module underneath it.

valgebra ships the minimal Boolean algebra and leaves the derived forms to be composed;
the ones this package needs are written once, below, as the recipes of valgebra's own
documentation (`docs/guides/algebra.md`, "Composition recipes"). A bound reaches valgebra
as an ``annotated_types`` marker, the one constraint vocabulary it reads.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from itertools import combinations
from typing import Annotated, Any, TypedDict

from annotated_types import Len, MinLen, Predicate
from valgebra import (
    MAX_SCHEMA_DEPTH,
    MAX_SCHEMA_NODES,
    Regex,
    ValidationError,
    Validator,
    anything,
    complement,
    intersection,
    nothing,
    recursive,
    union,
)

__all__ = [
    "MAX_SCHEMA_DEPTH",
    "MAX_SCHEMA_NODES",
    "NOT_BOOL",
    "Asked",
    "Regex",
    "ValidationError",
    "Validator",
    "anything",
    "complement",
    "each",
    "exactly_one",
    "fixed",
    "has",
    "implies",
    "intersection",
    "nothing",
    "opaque",
    "recursive",
    "union",
]

#: Every value but a `bool`, which subclasses `int` and so lies inside a bare `int`.
NOT_BOOL = complement(bool)


def implies(condition: object, then: object, otherwise: object = anything) -> Validator[Any]:
    """Return ``(condition & then) | (~condition & otherwise)``: the conditional recipe.

    Where a side is `anything` the other is not told which side it is: ``C | (~C & B)`` is
    ``C | B``, in every Boolean algebra. The set is the same, with no complement of a set
    beside the set. A keyword's scope is such a conditional: the values outside its kind, or
    the refined ones.
    """
    outside = complement(condition)
    if otherwise is anything:
        return union(outside, then)
    if then is anything:
        return union(condition, otherwise)
    return union(intersection(condition, then), intersection(outside, otherwise))


#: The class name of the record `has` builds through a ``TypedDict``, which no set, repr or error
#: of the record reads.
_HAS = "Has"


def has(key: str) -> Validator[Any]:
    """Return the objects that carry ``key``: a record requiring it and open to every other key.

    A key ending in ``?`` is named through a ``TypedDict``, which takes a key whole, where
    the dict literal reads that suffix as "optional". Its record is open to every string, and
    an object's keys are strings, so the two spellings read an object alike.
    """
    if key.endswith("?"):
        return Validator(TypedDict(_HAS, {key: Any}))  # ty: ignore[invalid-argument-type]
    # Open to every key, not to `str`: a walk reads no key a clause over all of them holds.
    return Validator({key: anything, anything: anything})


class Asked(dict[tuple[Validator[Any], Validator[Any]], bool]):
    """Whether the meet of two sets may hold a value, by the two sets in the order asked.

    A validator hashes and compares by its normal form, so two equal ones built apart are one key.
    """

    #: How many of them valgebra left undecided.
    undecided = 0


#: How many undecided questions one compiler asks: an undecided one takes the longest, up to a
#: second, and no document of JSONSchemaBench asks more than two.
_UNDECIDED = 4


def exactly_one(
    *branches: Validator[Any],
    complemented: Sequence[Validator[Any]],
    asked: Asked,
    known: Callable[[int, int], bool | None],
) -> Validator[Any]:
    """Return the values in exactly one branch: each branch minus every other it may meet.

    ``oneOf`` is the union, over the branches, of each met with the complements of the others
    (Attouche et al. 2022, §3.5).

    A branch proved disjoint from another holds none of its values, so ``b & ~o`` is ``b``
    and the complement is left out. Spelled whole, each of ``n`` branches appears ``n`` times,
    and a ``oneOf`` nested in its own branches multiplies a branch by ``n`` at every level,
    past valgebra's node bound. A pair not proved disjoint keeps the complement, and a
    placeholder of a fixpoint still being built is never proved empty, so the set is the same
    either way.

    ``complemented`` holds the set each branch is complemented as: one that agrees with it on
    every value a branch holds, so a pair is asked of it too, where the universe it leaves out
    is one more part to read. ``known`` says of two branches, by their places,
    whether they meet, or None where valgebra is to be asked. ``asked`` holds the pairs asked
    before and takes the ones asked here: a pair of two equal sets, asked in the same order, is
    the same question (`_meets`), whether the two were built once or at each use.
    """
    places = range(len(branches))
    meeting = {
        pair
        for i, j in combinations(places, 2)
        if (_meets(branches[i], complemented[j], asked) if (told := known(i, j)) is None else told)
        for pair in ((i, j), (j, i))
    }
    if not meeting:
        return union(*branches)
    outside = {i: complement(complemented[i]) for i in {i for i, _ in meeting}}
    # Each branch stays at its place in every term: valgebra numbers the constants of a set's
    # parts in one table, and reads a term whose table is the one before it as it is written.
    return union(
        *(
            intersection(
                *(b if i == j else outside[j] for j in places if i == j or (i, j) in meeting)
            )
            if i in outside
            else b
            for i, b in enumerate(branches)
        )
    )


def _meets(a: Validator[Any], b: Validator[Any], asked: Asked) -> bool:
    """Return whether ``a & b`` may hold a value, asking valgebra once a pair of sets.

    Two validators are equal where their normal forms are, and equal ones denote one set
    (valgebra's ``Validator.__eq__``), so a meet proved empty for one pair is empty for an
    equal pair, and a pair kept as meeting keeps a complement, which leaves the set as it is.
    A schema compiling one ``oneOf`` again around each fixpoint asks a pair once.

    Past `_UNDECIDED` undecided questions a pair is taken to meet, so a document has no more of
    them asked, however many pairs it writes.
    """
    key = (a, b)
    if key not in asked:
        if asked.undecided >= _UNDECIDED:
            return True
        relation = intersection(a, b).relation_to(nothing)
        if relation == "undecided":
            asked.undecided += 1
        asked[key] = relation != "subset"
    return asked[key]


def each(schema: object, least: int = 0) -> Validator[Any]:
    """Return the lists of ``least`` elements or more whose every element lies in ``schema``.

    The bound stands on the list itself: valgebra reads the length of a list before its elements
    there, and the elements first in a meet of the two.
    """
    lists = list[schema]  # ty: ignore[invalid-type-form]
    return Validator(Annotated[lists, MinLen(least)] if least else lists)


def fixed(parts: list[Validator[Any]]) -> Validator[Any]:
    """Return the lists of exactly these elements, position by position.

    A one-element list literal is valgebra's homogeneous list, so a fixed length of one
    is a homogeneous list pinned to length one.
    """
    if not parts:
        return Validator([])
    if len(parts) == 1:
        return intersection(Annotated[list[Any], Len(1, 1)], each(parts[0]))
    return Validator(parts)


def opaque(base: object, test: Any, keyword: str) -> Validator[Any]:
    """Return the members of ``base`` that ``test`` admits: valgebra's callback path.

    valgebra's failure names a function by its qualified name, so the function takes the name of
    the ``keyword`` it reads: ``a passing uniqueItems``.

    Membership is exact; every relation that has to look inside ``test`` answers
    "undecided". It is the last resort, kept as small as the part of a meaning the
    algebra cannot carry.
    """
    test.__qualname__ = keyword
    return Validator(Annotated[base, Predicate(test)])  # ty: ignore[invalid-type-form]
