"""Run mutmut over the package's functions, or a change's, one shard of them; write its report.

The sweeps are valgebra's: a push mutates the functions it touches (`tools/code_changes.py`),
the night mutates every function, and each is cut in shards, a shard taking every N-th function
in name order. `tools/mutation_gate.py` reads the reports against the baseline.

    uv run --no-sync python tools/mutation.py --report shard.json --shard 0/8
    uv run --no-sync python tools/mutation.py --report shard.json --patterns touched.txt --shard 0/4

A report names each mutant mutmut ran, its status, and for a survivor the lines its mutation
changes, read in the interpreter that swept: the tester is the mutation group's alone, which the
type check's environment does not hold. A shard holding no function writes a report of none.
`[tool.mutmut]` in `pyproject.toml` names what is swept and how.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from code_changes import PACKAGE, ROOT, functions

FORMAT = 1
#: The release the baseline is read against: another one numbers and writes its mutants apart.
TOOL = "mutmut 3.9.0"
#: What runs mutmut. A call of a mutated function passes through two frames of mutmut's
#: trampoline, its wrapper and its dispatch, above the original's, so a recursion the suite
#: runs within the interpreter's limit takes three times its frames in the sweep, and a test of
#: a depth bound meets `RecursionError` before the bound it tests: the limit is raised three
#: times, here and in every mutant's run, which mutmut forks from this process.
_SWEEP = """
import sys

sys.setrecursionlimit(3 * sys.getrecursionlimit())
from mutmut.__main__ import cli

cli()
"""
#: What reads each mutant's status and a survivor's change, once mutmut has run.
_READ = """
import json, sys
from mutmut.mutation.data import SourceFileMutationData
from mutmut.mutation.diff_apply import get_diff_for_mutant
from mutmut.stats import status_by_exit_code
from mutmut.utils.file_utils import walk_mutatable_files

survived = set(sys.argv[1:])
found = []
for path in walk_mutatable_files():
    data = SourceFileMutationData(path=path)
    data.load()
    for name, code in data.exit_code_by_key.items():
        status = status_by_exit_code[code]
        change = get_diff_for_mutant(name, path=data.path) if status in survived else ""
        found.append({"name": name, "file": str(path), "status": status, "change": change})
json.dump(found, sys.stdout)
"""
#: The statuses whose mutants carry their change: the survivors, which a baseline names.
SURVIVED = ("survived", "no tests")


def every_pattern() -> list[str]:
    """Return a mutmut name pattern for each function and method of the package."""
    found: list[str] = []
    for path in sorted((ROOT / PACKAGE).rglob("*.py")):
        relative = path.relative_to(ROOT).as_posix()
        module = relative.removesuffix(".py").replace("/", ".").removesuffix(".__init__")
        found += [f"{name}__mutmut_*" for name in functions(path.read_text("utf-8"), module)]
    return sorted(found)


def shard(patterns: Sequence[str], part: str) -> list[str]:
    """Return shard ``K/N`` of ``patterns``: every N-th in name order from the K-th."""
    index, _, count = part.partition("/")
    k, n = int(index), int(count)
    if not 0 <= k < n:
        message = f"a shard is K/N with 0 <= K < N, not {part}"
        raise ValueError(message)
    return [pattern for at, pattern in enumerate(sorted(patterns)) if at % n == k]


def report(patterns: Sequence[str], mutants: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Return a sweep's report: the patterns it was asked, and each mutant it ran."""
    return {"format": FORMAT, "tool": TOOL, "patterns": list(patterns), "mutants": list(mutants)}


def run(out: Path, patterns: Sequence[str]) -> int:
    """Run mutmut over the functions ``patterns`` name and write the report to ``out``."""
    if not patterns:
        out.write_text(json.dumps(report([], [])) + "\n", encoding="utf-8")
        print("no function in this shard: no mutant to run")
        return 0
    # mutmut and this interpreter from this environment, on the checkout: no input names either.
    swept = subprocess.run(  # noqa: S603
        [sys.executable, "-c", _SWEEP, "run", *patterns], cwd=ROOT, check=False
    )
    read = subprocess.run(  # noqa: S603
        [sys.executable, "-c", _READ, *SURVIVED],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    if read.returncode:
        print(read.stderr)
        return read.returncode
    asked = [m for m in json.loads(read.stdout) if any(named(m["name"], p) for p in patterns)]
    out.write_text(json.dumps(report(patterns, asked), indent=1) + "\n", encoding="utf-8")
    return swept.returncode


def named(name: str, pattern: str) -> bool:
    """Return whether a mutant's name is one of the function ``pattern`` names."""
    stem = pattern.removesuffix("*")
    return name.startswith(stem) and name[len(stem) :].isdigit()


def main(argv: list[str]) -> int:
    """Run one shard of a sweep and write its report."""
    parser = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
        allow_abbrev=False,
    )
    parser.add_argument("--report", type=Path, required=True, help="where the report is written")
    parser.add_argument("--patterns", type=Path, help="the functions to sweep, one per line")
    parser.add_argument("--shard", default="0/1", help="the shard K/N of them to sweep")
    args = parser.parse_args(argv)
    if args.patterns is None:
        asked = every_pattern()
    else:
        asked = args.patterns.read_text(encoding="utf-8").split()
    return run(args.report, shard(asked, args.shard))


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
