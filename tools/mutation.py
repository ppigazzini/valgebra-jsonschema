"""Run mutmut over the package's functions, or a change's, one shard of them; write its report.

The sweeps are valgebra's: a push mutates the functions it touches (`tools/code_changes.py`),
the night mutates every function, and each is cut in shards, a shard taking every N-th function
in name order. `tools/mutation_gate.py` reads the reports against the baseline.

    uv run --no-sync python tools/mutation.py --report shard.json --shard 0/8
    uv run --no-sync python tools/mutation.py --report shard.json --patterns touched.txt --shard 0/4

It runs on GitHub alone, where a push and the night start it, and exits 2 anywhere else: a sweep
holds every core of a machine, and no change waits on one. ``--local`` runs it there, over the
functions a red lane names, to see its repair, or to work on this script.

With `--contexts`, a coverage file recorded with a context for each test (`--cov-context=test`),
mutmut is handed the tests whose run executed a line of a function the shard sweeps, and its
stats, its clean run and every mutant run those alone: a test that runs no line of a function
calls no mutant of it, so no other can catch one, and no shard runs the whole suite.

A report names each mutant mutmut ran, its status, and for a survivor the lines its mutation
changes, read in the interpreter that swept: the tester is the mutation group's alone, which the
type check's environment does not hold. A shard holding no function writes a report of none.
`[tool.mutmut]` in `pyproject.toml` names what is swept and how.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tomllib
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from code_changes import PACKAGE, ROOT, functions

FORMAT = 1
#: The release the baseline is read against: another one numbers and writes its mutants apart.
TOOL = "mutmut 3.10.0"
#: The data, in bytes, a process of the sweep may hold, each mutant's run among them. A mutant
#: that loops while it allocates holds gigabytes by pytest-timeout's minute, and four such runs
#: at once swap a 16 GB runner past mutmut's own bound, which names the mutant a timeout: no
#: verdict. `PLUGIN` fails a test holding 2 GiB, this less its `HEADROOM`, which mutmut counts
#: as killed; four runs at the bound fit the runner.
MEMORY = 5 << 29
#: The pytest plugin every run of the sweep loads, `tools/sweep_plugin.py`: it stops a test short
#: of `MEMORY`, so pytest has data left to read the test's output and report its failure.
PLUGIN = "sweep_plugin"
#: The plugin `[tool.mutmut]` names in its place, which no module is: a bare `mutmut run` stops.
ABSENT = "sweeps_run_on_github__see_tools_mutation_py"
#: What holds the sweep to `MEMORY`, run before mutmut starts. The kernel refuses a process a
#: mapping past its data limit, and a process inherits the limit of the one it forks from, as
#: each mutant's run does mutmut's.
_BOUND = f"""
import resource

resource.setrlimit(resource.RLIMIT_DATA, ({MEMORY}, {MEMORY}))
"""
#: What runs mutmut. A call of a mutated function passes through two frames of mutmut's
#: trampoline, its wrapper and its dispatch, above the original's, so a recursion the suite
#: runs within the interpreter's limit takes three times its frames in the sweep, and a test of
#: a depth bound meets `RecursionError` before the bound it tests: the limit is raised three
#: times, here and in every mutant's run, which mutmut forks from this process. Every pytest run
#: loads `PLUGIN`, found by this directory's absolute path, which holds once mutmut moves into its
#: copy of the tree.
_SWEEP = (
    _BOUND
    + f"""
import os
import sys

sys.setrecursionlimit(3 * sys.getrecursionlimit())
sys.path.insert(0, {str(Path(__file__).resolve().parent)!r})

from mutmut import configuration
from mutmut.__main__ import cli

arguments = configuration.config().pytest_add_cli_args
arguments[arguments.index({ABSENT!r})] = {PLUGIN!r}
"""
    + """
# The tests the shard's functions run, one node id a line, in place of every test.
if os.environ.get("MUTATION_TESTS"):
    with open(os.environ["MUTATION_TESTS"], encoding="utf-8") as listed:
        chosen = [line for line in listed.read().splitlines() if line]
    configuration.config().pytest_add_cli_args_test_selection[:] = chosen
cli()
"""
)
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


def selected(patterns: Sequence[str], contexts: Path) -> list[str]:
    """Return the tests whose run executed a line of a function ``patterns`` name.

    ``contexts`` is a coverage file holding a context for each test, as pytest-cov's
    ``--cov-context=test`` names one, its node id and the phase. A line run outside every test,
    a module read at collection, is in no context. A test file `[tool.mutmut]` leaves out of
    every mutant's copy is left out here.
    """
    from coverage import CoverageData  # noqa: PLC0415 - the sweep's environment alone holds it

    data = CoverageData(str(contexts))
    data.read()
    if not any(data.measured_contexts() - {""}):
        message = f"{contexts} holds no test's context; record it with --cov-context=test"
        raise ValueError(message)
    wanted = {pattern.removesuffix("__mutmut_*") for pattern in patterns}
    spans: dict[str, list[range]] = {}
    for path in sorted((ROOT / PACKAGE).rglob("*.py")):
        relative = path.relative_to(ROOT).as_posix()
        module = relative.removesuffix(".py").replace("/", ".").removesuffix(".__init__")
        for name, span in functions(path.read_text("utf-8"), module).items():
            if name in wanted:
                spans.setdefault(relative, []).append(span)
    left_out = _left_out()
    tests: set[str] = set()
    for measured in data.measured_files():
        # Coverage writes a file by the platform's own separator, `\\` on Windows.
        written = measured.replace("\\", "/")
        relative = next((r for r in spans if written.endswith("/" + r)), None)
        if relative is None:
            continue
        for line, names in data.contexts_by_lineno(measured).items():
            if any(line in span for span in spans[relative]):
                tests |= {name.rpartition("|")[0] or name for name in names if name}
    return sorted(test for test in tests if test.partition("::")[0] not in left_out)


def _left_out() -> set[str]:
    """Return the test files `[tool.mutmut]` leaves out of every mutant's run."""
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    arguments = project["tool"]["mutmut"].get("pytest_add_cli_args", [])
    return {a.removeprefix("--ignore=") for a in arguments if a.startswith("--ignore=")}


def run(out: Path, patterns: Sequence[str], tests: Sequence[str] = ()) -> int:
    """Run mutmut over the functions ``patterns`` name and write the report to ``out``.

    ``tests``, where given, are the only tests mutmut runs, its stats among them.
    """
    if not patterns:
        out.write_text(json.dumps(report([], [])) + "\n", encoding="utf-8")
        print("no function in this shard: no mutant to run")
        return 0
    # mutmut and this interpreter from this environment, on the checkout: no input names either.
    environment = dict(os.environ)
    if tests:
        chosen = out.with_name(out.name + ".tests")
        chosen.write_text("".join(f"{test}\n" for test in tests), encoding="utf-8")
        environment["MUTATION_TESTS"] = str(chosen.resolve())
    # Under `-X warn_default_encoding`, as the suite runs on CI, a text read in the locale's
    # encoding warns and the suite's filter fails the test, so a mutant dropping an encoding is
    # caught where the locale is UTF-8 as well.
    swept = subprocess.run(  # noqa: S603
        [sys.executable, "-X", "warn_default_encoding", "-c", _SWEEP, "run", *patterns],
        cwd=ROOT,
        env=environment,
        check=False,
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
    parser.add_argument("--contexts", type=Path, help="a coverage file with each test's context")
    parser.add_argument("--local", action="store_true", help="run off GitHub, to repair a red lane")
    args = parser.parse_args(argv)
    if not args.local and not os.environ.get("GITHUB_ACTIONS"):
        print(
            "mutation: it runs on GitHub alone, where ci.yml sweeps each push and the night; "
            "--local runs it here, over the functions a red lane names or to work on this script",
            file=sys.stderr,
        )
        return 2
    if args.patterns is None:
        asked = every_pattern()
    else:
        asked = args.patterns.read_text(encoding="utf-8").split()
    swept = shard(asked, args.shard)
    tests = selected(swept, args.contexts) if args.contexts is not None and swept else ()
    if tests:
        print(f"{len(tests)} tests run a line of the shard's {len(swept)} functions")
    return run(args.report, swept, tests)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
