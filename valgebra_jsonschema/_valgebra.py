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

from collections.abc import Sequence
from itertools import combinations
from typing import Annotated, Any, Final, TypedDict

from annotated_types import Len, Predicate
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
    "guard",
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


def implies(
    condition: object,
    then: object,
    otherwise: object = anything,
    *,
    complemented: object | None = None,
) -> Validator[Any]:
    """Return ``(condition & then) | (~condition & otherwise)``: the conditional recipe.

    ``complemented``, where given, is the set ``condition`` is complemented as: one that
    agrees with it on every value ``otherwise`` holds, so the complement can leave out a meet
    ``otherwise`` already carries.
    """
    negated = complement(condition if complemented is None else complemented)
    return union(intersection(condition, then), intersection(negated, otherwise))


def guard(kind: object, refined: object) -> Validator[Any]:
    """Return the values outside ``kind``, or the ``refined`` ones: a keyword's scope.

    It is `implies` with nothing to say outside the kind, written as the union it reduces
    to, which keeps the normal form one level shallower.
    """
    return union(complement(kind), refined)


#: The class name of the record `has` builds through a ``TypedDict``, which no set, repr or error
#: of the opened record reads.
_HAS = "Has"


def has(key: str) -> Validator[Any]:
    """Return the mappings that carry ``key``: an open record requiring it.

    A key ending in ``?`` is named through a ``TypedDict``, which takes a key whole, where
    the dict literal reads that suffix as "optional"; opened, the two records are one set.
    """
    if key.endswith("?"):
        return Validator(TypedDict(_HAS, {key: Any})).open()  # ty: ignore[invalid-argument-type]
    return Validator({key: anything}).open()


#: Whether valgebra leaves the meet of two sets possibly nonempty, by the two sets in the order
#: asked: a validator hashes and compares by its normal form, so two equal ones built apart are
#: one key.
Asked = dict[tuple[Validator[Any], Validator[Any]], bool]

#: Values a branch naming no required key admits: between them they lie in nearly every pair of
#: branches of real schemas that some small value shows meeting.
SAMPLES: Final[tuple[object, ...]] = ({}, [{}])


def exactly_one(
    *branches: Validator[Any],
    complemented: Sequence[Validator[Any]],
    asked: Asked,
    sampled: Sequence[bool],
) -> Validator[Any]:
    """Return the values in exactly one branch: each branch minus every other it may meet.

    ``oneOf`` is the union, over the branches, of each met with the complements of the others
    (Attouche et al. 2022, §3.5).

    A branch valgebra proves disjoint from another holds none of its values, so ``b & ~o``
    is ``b`` and the complement is left out. Spelled whole, each of ``n`` branches appears
    ``n`` times, and a ``oneOf`` nested in its own branches multiplies a branch by ``n`` at
    every level, past valgebra's node bound. A pair not proved disjoint keeps the
    complement, and a placeholder of a fixpoint still being built is never proved empty,
    so the set is the same either way.

    ``complemented`` holds the set each branch is complemented as: one that agrees with it on
    every value a branch holds. ``asked`` holds the pairs asked before and takes the ones
    asked here: a pair of two equal sets, asked in the same order, is the same question
    (`_meets`), whether the two were built once or at each use. ``sampled`` says of each
    branch whether one of `SAMPLES` may lie in it: two that are so are tried on them first.
    """
    meet = {
        (i, j): _meets(
            branches[i], branches[j], asked, SAMPLES if sampled[i] and sampled[j] else ()
        )
        for i, j in combinations(range(len(branches)), 2)
    }
    return union(
        *(
            intersection(
                b,
                *(
                    complement(o)
                    for j, o in enumerate(complemented)
                    if j != i and meet[min(i, j), max(i, j)]
                ),
            )
            for i, b in enumerate(branches)
        )
    )


def _meets(
    a: Validator[Any], b: Validator[Any], asked: Asked, samples: Sequence[object] = ()
) -> bool:
    """Return whether valgebra leaves ``a & b`` possibly nonempty, asking once a pair of sets.

    A value of ``samples`` both hold shows that they meet, and valgebra is not asked: a pair
    that meets is the one it may spend longest on, reading the sets of both. Where a set holds
    a placeholder of a fixpoint still being built, a value may seem to lie in a set it does
    not, and the pair keeps a complement, which leaves the set as it is.

    Two validators are equal where their normal forms are, and equal ones denote one set
    (valgebra's ``Validator.__eq__``), so a meet proved empty for one pair is empty for an
    equal pair, and a pair kept as meeting keeps a complement, which leaves the set as it is.
    A schema compiling one ``oneOf`` again around each fixpoint asks a pair once: the
    corpus study's ``cityjson.min.schema.json`` asks 58,656 pairs, 728 of them distinct.
    """
    key = (a, b)
    if key not in asked:
        asked[key] = (
            any(a.is_valid(value) and b.is_valid(value) for value in samples)
            or not intersection(a, b).is_empty()
        )
    return asked[key]


def each(schema: object) -> Validator[Any]:
    """Return the lists whose every element lies in ``schema``."""
    return Validator(list[schema])  # ty: ignore[invalid-type-form]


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


def opaque(base: object, test: Any) -> Validator[Any]:
    """Return the members of ``base`` that ``test`` admits: valgebra's callback path.

    Membership is exact; every relation that has to look inside ``test`` answers
    "undecided". It is the last resort, kept as small as the part of a meaning the
    algebra cannot carry.
    """
    return Validator(Annotated[base, Predicate(test)])  # ty: ignore[invalid-type-form]
