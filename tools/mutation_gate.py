"""Mutation survivor ratchet, as valgebra's `scripts/mutation_gate.py` holds its sweeps.

Compares the survivors of a mutmut sweep, one or more of `tools/mutation.py`'s reports, against
the committed baseline, and fails when a *new* survivor appears: a mutation the tests no longer
catch. It never targets zero survivors: equivalent mutants exist and are undecidable in general,
so the honest gate is "no regression", not "no survivors". The baseline is empty, as valgebra's
are, and a survivor enters it only with the argument for why no test can kill it.

A survivor is named by its file, its function and the lines its mutation changes, never by a
line number, which drifts when unrelated code moves; where one function holds several mutants
changing alike, the two `or` of one condition, each also takes its place among them in mutmut's
order, `#2` for the second.

Usage:
    python tools/mutation_gate.py --report shard-*.json             # gate a whole sweep
    python tools/mutation_gate.py --report shard.json --new-only    # gate a PARTIAL sweep
    python tools/mutation_gate.py --report shard-*.json --update    # re-record the baseline

`--new-only` checks the new-survivor direction alone. It is for a sweep holding a subset of the
mutants the baseline was recorded over, a push's or one shard's, where every accepted survivor
it did not reach is absent by construction and would otherwise read as a baseline gone stale. A
whole sweep must never use it: the expiry direction is what keeps the accepted set honest.

A mutant whose run returned no verdict, a timeout, a crash of its worker or one mutmut left
unchecked, is a **rig fault**, and it stops the run at exit 2 rather than being counted as a
hole in the tests: the two are repaired in opposite directions, and folding them together lets
`--update` write an overloaded runner into the baseline as a permanent excuse.

Three outcomes, three exit codes, so a caller can dispatch on them:

* **0** the ratchet ran and the baseline holds;
* **1** the ratchet ran and it does not: a new survivor, or a stale entry;
* **2** the ratchet **could not run**: no report, no baseline, a report of another release.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any

from change_base import EXIT_CANNOT_RUN, EXIT_OK, git_output
from mutation import FORMAT, TOOL

EXIT_FAIL = 1
ROOT = Path(__file__).resolve().parent.parent
BASELINE = ROOT / "tools" / "mutation_baseline.json"
#: How mutmut names each mutant's outcome. A mutant the suite fails on, or the type check
#: refuses, is caught; one the suite passes on, or that no test reaches, survives; one mutmut
#: skips is no mutant. A timeout, a worker killed by a signal and one left unchecked or
#: interrupted returned no verdict: a rig fault.
CAUGHT = frozenset({"killed", "caught by type check"})
SURVIVED = frozenset({"survived", "no tests"})
SKIPPED = frozenset({"skipped"})
_NUMBERED = re.compile(r"__mutmut_(\d+)$")
_COMMENT = (
    "Mutation survivors accepted as a baseline for the package's sweep. The nightly ratchet fails "
    "when a survivor appears outside this set, and when an entry is no longer a survivor; a push "
    "fails on a survivor of a function it touches outside it. Regenerate with `python "
    "tools/mutation_gate.py --report <the night's reports> --update` after a sweep, and only ever "
    "let this set shrink. Entries are the survivor's file, function and change, without a line, "
    "so they survive unrelated code motion, with its place among the alike mutants of one "
    "function, `#2`, where there are several; each carries its argument under `_accepted`."
)


def _cannot_run(message: str) -> None:
    print(f"mutation_gate: {message}", file=sys.stderr)
    raise SystemExit(EXIT_CANNOT_RUN)


def _change(diff: str) -> str:
    """Return the lines a mutant's diff removes and adds, as `removed -> added`."""
    body = [line for line in diff.splitlines() if not line.startswith(("---", "+++", "@@"))]
    removed = " / ".join(line[1:].strip() for line in body if line.startswith("-"))
    added = " / ".join(line[1:].strip() for line in body if line.startswith("+"))
    return f"{removed} -> {added}"


def identities(mutants: Iterable[Mapping[str, Any]]) -> set[str]:
    """Name each survivor of ``mutants`` as a baseline records it.

    A survivor is its file, its function and its change, and where one function holds several of
    one change, each also takes its place among them in mutmut's numbering, `#1` first.
    """
    siblings: dict[str, list[int]] = {}
    for mutant in mutants:
        if mutant.get("status") not in SURVIVED:
            continue
        name = str(mutant.get("name", ""))
        number = _NUMBERED.search(name)
        function = _NUMBERED.sub("", name)
        key = f"{mutant.get('file')}: {function}: {_change(str(mutant.get('change', '')))}"
        siblings.setdefault(key, []).append(int(number[1]) if number else 0)
    names: set[str] = set()
    for key, numbers in siblings.items():
        ordered = sorted(numbers)
        names |= {
            key if len(ordered) == 1 else f"{key} #{rank}" for rank in range(1, len(ordered) + 1)
        }
    return names


def _reports(paths: Sequence[Path]) -> list[Mapping[str, Any]]:
    """Read every report, refusing one that is absent or another release's."""
    found = []
    for path in paths:
        try:
            report = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            _cannot_run(f"{path} is absent or no JSON; the sweep did not run")
        if not isinstance(report, dict) or report.get("format") != FORMAT:
            _cannot_run(f"{path} is no report this gate reads")
        if report.get("tool") != TOOL:
            _cannot_run(f"{path} was written with {report.get('tool')}, and the sweep runs {TOOL}")
        found.append(report)
    if not found:
        _cannot_run("no report was named; run tools/mutation.py first")
    return found


def _refuse_a_rig_fault(mutants: Sequence[Mapping[str, Any]]) -> None:
    """Stop where a mutant returned no verdict, before any ratchet is read.

    Before, because every direction below is a comparison against the measured set, and a set
    missing the mutants nobody judged is not the sweep's answer.
    """
    known = CAUGHT | SURVIVED | SKIPPED
    unjudged = [m for m in mutants if m.get("status") not in known]
    if not unjudged:
        return
    for mutant in unjudged:
        print(f"RIG FAULT: {mutant.get('name')}: {mutant.get('status')}", file=sys.stderr)
    _cannot_run(
        f"{len(unjudged)} mutant(s) returned no verdict: a rig fault rather than a result. Raise "
        "the timeout, bound what the tests do, or give the sweep a machine that finishes them, "
        "and read the ratchet again once they are judged."
    )


def _stale_entries(recorded: Mapping[str, Any], baseline: set[str]) -> bool:
    """Report every way an entry can stand without what it records."""
    absent = _keys_for_absent_files(baseline)
    orphans = _orphan_notes(recorded, baseline)
    unargued = _survivors_without_a_note(recorded, baseline)
    return absent or orphans or unargued


def _survivors_without_a_note(recorded: Mapping[str, Any], baseline: set[str]) -> bool:
    """Report accepted survivors no note argues for: a survivor accepted on nothing."""
    notes = recorded.get("_accepted", {})
    unargued = sorted(survivor for survivor in baseline if survivor not in notes)
    for survivor in unargued:
        print(f"SURVIVOR WITHOUT A NOTE: {survivor}")
    if unargued:
        print(
            f"\nmutation_gate: {len(unargued)} accepted survivor(s) carry no note. Kill each with "
            "a test, or write under `_accepted` the argument for why no test can."
        )
    return bool(unargued)


def _keys_for_absent_files(baseline: set[str]) -> bool:
    """Report accepted survivors whose file this tree does not track."""
    listed = git_output("ls-files", "-z", cwd=ROOT) or ""
    tracked = {name for name in listed.split("\0") if name}
    if not tracked:
        return False
    absent = sorted({key.split(":", 1)[0] for key in baseline} - tracked)
    for path in absent:
        print(f"ACCEPTED FOR A FILE THAT IS NOT HERE: {path}")
    if absent:
        print(
            f"\nmutation_gate: {len(absent)} accepted survivor(s) name a file this tree does not "
            "track: re-key each to the path the code has now, keeping its argument."
        )
    return bool(absent)


def _orphan_notes(recorded: Mapping[str, Any], baseline: set[str]) -> bool:
    """Report accepted notes naming no survivor: an excuse outliving what it excused."""
    orphans = sorted(key for key in recorded.get("_accepted", {}) if key not in baseline)
    for key in orphans:
        print(f"ACCEPTED WITHOUT A SURVIVOR: {key}")
    if orphans:
        print(
            f"\nmutation_gate: {len(orphans)} accepted note(s) name no survivor in this baseline. "
            "Delete each whose mutant a test kills."
        )
    return bool(orphans)


def main(argv: Sequence[str] = ()) -> int:
    """Ratchet the reports' survivors against the baseline, or re-record it."""
    parser = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
        allow_abbrev=False,
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--update", action="store_true", help="re-record the baseline")
    mode.add_argument(
        "--new-only", action="store_true", help="gate a partial sweep's new survivors"
    )
    parser.add_argument("--report", type=Path, nargs="+", required=True, help="the sweep's reports")
    parser.add_argument("--baseline", type=Path, default=BASELINE)
    args = parser.parse_args(argv)
    mutants = [m for report in _reports(args.report) for m in report.get("mutants", [])]
    _refuse_a_rig_fault(mutants)
    measured = identities(mutants)
    caught = sum(m.get("status") in CAUGHT for m in mutants)
    print(f"mutation_gate: {caught} caught, {len(measured)} survived")
    if args.update:
        return _update(args.baseline, measured)
    return _ratchet(args.baseline, measured, new_only=args.new_only)


def _update(path: Path, measured: set[str]) -> int:
    """Re-record the baseline as ``measured``, carrying every hand-written note forward."""
    notes: dict[str, Any] = {}
    if path.exists():
        existing = json.loads(path.read_text(encoding="utf-8"))
        notes = {k: v for k, v in existing.items() if k.startswith("_") and k != "_comment"}
    written = {"_comment": _COMMENT, **notes, "format": FORMAT, "tool": TOOL}
    written["survivors"] = sorted(measured)
    path.write_text(json.dumps(written, indent=2) + "\n", encoding="utf-8")
    print(f"mutation_gate: baseline updated to {len(measured)} survivor(s)")
    return EXIT_OK


def _ratchet(path: Path, measured: set[str], *, new_only: bool) -> int:
    """Hold ``measured`` to the baseline: no survivor new, and, for a whole sweep, none stale."""
    if not path.exists():
        _cannot_run(f"no baseline at {path}; create one with --update")
    recorded = json.loads(path.read_text(encoding="utf-8"))
    if recorded.get("tool") != TOOL:
        _cannot_run(f"the baseline was recorded with {recorded.get('tool')}; the sweep runs {TOOL}")
    baseline = set(recorded["survivors"])
    if _stale_entries(recorded, baseline):
        return EXIT_FAIL
    if new := sorted(measured - baseline):
        for survivor in new:
            print(f"NEW SURVIVOR: {survivor}")
        print(
            f"\nmutation_gate: {len(new)} mutation(s) survive that the baseline does not accept. "
            "Add a test that kills each, or, if it is an equivalent mutant, justify it under "
            "`_accepted` and re-baseline with --update."
        )
        return EXIT_FAIL
    if new_only:
        return EXIT_OK
    if killed := sorted(baseline - measured):
        for survivor in killed:
            print(f"NO LONGER A SURVIVOR: {survivor}")
        print(
            f"\nmutation_gate: {len(killed)} accepted survivor(s) are caught now or no longer "
            "generated: shrink the baseline with --update."
        )
        return EXIT_FAIL
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
