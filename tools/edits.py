"""Ask whether one-step edits of real schemas are compatible; print, write or check the study.

    uv run python tools/edits.py
    uv run python tools/edits.py --json docs/studies/edits.json
    uv run python tools/edits.py --check docs/studies/edits.json

Every sixth schema of the corpus `tools/corpus.py` fetches is edited as its author would: a
property added, a requirement dropped, a string added to an ``enum``, a ``maxLength`` or a
``maximum`` raised by one, ``uniqueItems`` asked of an array, each at one place drawn among those
the schema has. An edit asks two questions, whether the old schema lies inside the new and the new
inside the old.

Every schema of the corpus holding a format a function reads is asked with its formats asserted:
the same edits, in one row, and that format dropped, which asks what one added does, or changed
into another of them.

Each question goes to `relation_to` and to a second decision procedure, the `jsonschema-rs`
package at the release the lock pins. Two decided answers that differ are a contradiction, and
one of the two is wrong; a question only the second decides is one this package should.
"""

from __future__ import annotations

import argparse
import copy
import importlib.metadata
import json
import os
import random
import sys
from collections import Counter
from collections.abc import Iterator
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Any

import jsonschema_rs
from corpus import CACHE, COMMIT, CORPUS_NAME, METASCHEMAS, fetch
from jsonschema_rs import canonical

from valgebra_jsonschema.errors import Unsupported
from valgebra_jsonschema.formats import PREDICATES, READ
from valgebra_jsonschema.schema import compile_schema, older, upgrade
from valgebra_jsonschema.study import EditsRow, EditsStudy, dumps, load_edits

SECOND = "jsonschema-rs"
#: One schema in this many is edited: about 7,400 questions, and seconds to ask them.
EVERY = 6
#: Schemas the second is not asked about: its release takes over three minutes on this one's
#: edits, in native code no alarm interrupts, where all the others take it seconds.
UNASKED = frozenset({"o13934.json"})
#: The edits, by the name a row gives each, in the order of the table.
EDITS: tuple[str, ...] = (
    "property added",
    "requirement dropped",
    "enum widened",
    "maxLength raised",
    "maximum raised",
    "uniqueItems added",
)
#: What a row counts of each edit above on a schema whose formats assert, and the edits of one.
ASSERTED = "one of these, formats asserted"
FORMAT_EDITS: tuple[str, ...] = ("format dropped", "format changed")
_DECIDED = {canonical.Containment.YES: "subset", canonical.Containment.NO: "not_subset"}


def places(schema: object, at: tuple[str, ...] = ()) -> Iterator[tuple[str, tuple[str, ...]]]:
    """Yield each edit ``schema`` can take, and the path of the subschema it changes."""
    if not isinstance(schema, dict):
        return
    fields = schema.get("properties")
    if schema.get("type") == "object" and isinstance(fields, dict) and fields:
        yield "property added", at
        if schema.get("required"):
            yield "requirement dropped", at
        for name, field in fields.items():
            yield from places(field, (*at, "properties", name))
    listed = schema.get("enum")
    if isinstance(listed, list) and listed and all(isinstance(value, str) for value in listed):
        yield "enum widened", at
    if schema.get("format") in PREDICATES:
        yield from ((edit, at) for edit in FORMAT_EDITS)
    for keyword in ("maxLength", "maximum"):
        if type(schema.get(keyword)) is int:
            yield f"{keyword} raised", at
    if schema.get("type") == "array" and not schema.get("uniqueItems"):
        yield "uniqueItems added", at
    yield from places(schema.get("items"), (*at, "items"))


def edited(schema: dict[str, Any], edit: str, at: tuple[str, ...], rng: random.Random) -> object:
    """Return a copy of ``schema`` with the subschema at ``at`` changed by ``edit``."""
    new = copy.deepcopy(schema)
    place: dict[str, Any] = new
    for step in at:
        place = place[step]
    if edit == "property added":
        place["properties"]["a-new-property"] = {"type": "string"}
    elif edit == "requirement dropped":
        place["required"].pop(rng.randrange(len(place["required"])))
    elif edit == "enum widened":
        place["enum"].append("a-new-value")
    elif edit == "uniqueItems added":
        place["uniqueItems"] = True
    elif edit == "format dropped":
        del place["format"]
    elif edit == "format changed":
        place["format"] = rng.choice(sorted(PREDICATES.keys() - {place["format"]}))
    else:
        place[edit.removesuffix(" raised")] += 1
    return new


def second(inner: Any, outer: Any, *, formats: bool) -> str:
    """Return the second procedure's relation of ``inner`` to ``outer``."""
    try:
        inside, around = (
            jsonschema_rs.canonicalize(schema, offline=True, validate_formats=formats)
            for schema in (inner, outer)
        )
        return _DECIDED.get(around.covers(inside), "undecided")
    except ValueError:
        return "refused"


def asked(old: Any, new: Any, *, formats: bool, unasked: bool) -> Counter[str]:
    """Ask both procedures the two questions of an edit, and count the answers."""
    before, after = (
        compile_schema(schema, documents=METASCHEMAS, assert_format=READ if formats else False)
        for schema in (old, new)
    )
    counts: Counter[str] = Counter()
    for ours, pair in (
        (before.relation_to(after), (old, new)),
        (after.relation_to(before), (new, old)),
    ):
        theirs = "unasked" if unasked else second(*pair, formats=formats)
        decided = theirs in _DECIDED.values()
        counts["questions"] += 1
        counts[ours] += 1
        counts["second_decided"] += decided
        counts["second_alone"] += decided and ours == "undecided"
        counts["contradicted"] += decided and ours not in {"undecided", theirs}
    return counts


def one(path: Path, *, sampled: bool) -> list[tuple[str, Counter[str]]]:
    """Ask the questions of each edit of one schema.

    Its formats annotate where the schema is ``sampled``, and are asked of again as assertions
    where it holds one a function reads.
    """
    schema = json.loads(path.read_text(encoding="utf-8"))
    try:
        old = copy.deepcopy(upgrade(schema, older(schema)))
        compile_schema(old, documents=METASCHEMAS)
    except Unsupported:
        return []
    if not isinstance(old, dict):
        return []
    # The upgraded document is draft 2020-12's, which the second reads where none is declared.
    old.pop("$schema", None)
    by_edit: dict[str, list[tuple[str, ...]]] = {}
    for edit, at in places(old):
        by_edit.setdefault(edit, []).append(at)
    unasked = path.name in UNASKED
    rows = []
    readings = [(False, EDITS)] if sampled else []
    if by_edit.keys() & set(FORMAT_EDITS):
        readings.append((True, EDITS + FORMAT_EDITS))
    for formats, edits in readings:
        rng = random.Random(path.name)
        for edit in edits:
            if edit in by_edit:
                new = edited(old, edit, rng.choice(by_edit[edit]), rng)
                row = ASSERTED if formats and edit in EDITS else edit
                rows.append((row, asked(old, new, formats=formats, unasked=unasked)))
    return rows


def _one(asked_of: tuple[Path, bool]) -> list[tuple[str, Counter[str]]]:
    """Return `one`'s rows of a schema, by the pair a pool maps."""
    path, sampled = asked_of
    return one(path, sampled=sampled)


def measure(cache: Path, jobs: int) -> EditsStudy:
    """Ask every question, ``jobs`` schemas at a time."""
    counts = {edit: Counter[str]() for edit in (*EDITS, ASSERTED, *FORMAT_EDITS)}
    files = sorted(cache.glob("*/*.json"))
    sampled = {path: place % EVERY == 0 for place, path in enumerate(files)}
    with ProcessPoolExecutor(max_workers=jobs) as pool:
        for rows in pool.map(_one, sampled.items(), chunksize=8):
            for edit, count in rows:
                counts[edit].update(count)
    return EditsStudy(
        format=1,
        corpus=CORPUS_NAME,
        commit=COMMIT,
        second=f"{SECOND} {importlib.metadata.version(SECOND)}",
        rows=[
            EditsRow(
                edit=edit,
                questions=c["questions"],
                proven=c["subset"],
                refuted=c["not_subset"],
                undecided=c["undecided"],
                second_decided=c["second_decided"],
                second_alone=c["second_alone"],
                contradicted=c["contradicted"],
            )
            for edit, c in counts.items()
        ],
    )


def table(study: EditsStudy) -> str:
    """Render one row per edit, and the totals."""
    keys = ("questions", "proven", "refuted", "undecided")
    keys += ("second_decided", "second_alone", "contradicted")
    rows: list[Any] = study["rows"]
    rows = [*rows, {"edit": "all", **{k: sum(r[k] for r in rows) for k in keys}}]
    lines = [
        f"{study['corpus']} at {study['commit'][:12]}, against {study['second']}",
        "",
        "| edit | " + " | ".join(k.replace("_", " ") for k in keys) + " |",
        "|---|" + "---:|" * len(keys),
    ]
    lines += [f"| {r['edit']} | " + " | ".join(str(r[k]) for k in keys) + " |" for r in rows]
    return "\n".join(lines)


def main(argv: list[str]) -> int:
    """Fetch if needed, measure, then print, write or check."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    out = parser.add_mutually_exclusive_group()
    out.add_argument("--json", type=Path)
    out.add_argument("--check", type=Path)
    parser.add_argument("--jobs", type=int, default=os.cpu_count() or 1, help="worker processes")
    args = parser.parse_args(argv)
    if not any(CACHE.glob("*/*.json")):
        fetch(CACHE)
    study = measure(CACHE, args.jobs)
    print(table(study))
    if args.json:
        args.json.write_text(dumps(study, load_edits), encoding="utf-8")
    if args.check:
        expected = load_edits(args.check.read_text(encoding="utf-8"))
        if expected != study:
            print(f"\nthe counts differ from {args.check}", file=sys.stderr)
            return 1
        print(f"\nno difference against {args.check}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
