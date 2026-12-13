"""Name the mutants a change's push sweep examines: a mutmut name pattern for each function.

The push sweep mutates the functions a change touches, whole, as valgebra's push lanes do. A
function holds the edit's nearest effect: a branch added that makes an older one of the same
function unreachable leaves the older branch's mutants alive, and sweeping the function finds
them. An effect that crosses into another function, a caller whose branch an edit made dead, is
the nightly sweep's to find, which reads every function; the push sweep is bounded by the
change, so a one-line edit to a large module costs that function's mutants rather than the
module's.

A line is code unless, stripped, it is empty or a `#` comment. A function is touched where a
line of code is added inside it, read in the change's tree, or removed from it, read in the
base's; an edit outside every function, a constant, a class's own fields, touches none, and its
effect is the nightly's. mutmut mutates a module's functions and its classes' methods, a nested
function as part of the one holding it, and names them `module.x_name` and
`module.xǁClassǁname`. A test module names nothing: mutmut mutates the package alone.

The diff is asked for in one shape whatever git is configured to print. A rename is an added
file, so a module moved into the package is swept whole, where git would print the move and none
of its lines; the paths carry `a/` and `b/`, which `diff.noprefix` and `diff.mnemonicPrefix`
would take away or change; and no external diff driver runs.

Usage:
    python tools/code_changes.py BASE

Exit 0 with a pattern on each line of stdout, one for each function touched, for
`tools/mutation.py --patterns`; exit 2 where git cannot answer or answers in a shape this does
not read.
"""

from __future__ import annotations

import argparse
import ast
import re
import sys
from collections.abc import Iterable
from pathlib import Path

from change_base import EXIT_CANNOT_RUN, EXIT_OK, git_output

ROOT = Path(__file__).resolve().parent.parent
PACKAGE = "valgebra_jsonschema"
_HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


#: The decorators mutmut 3.10.0 mutates a function under, each alone: it leaves a function under
#: any other decorator, or under two, whole.
_MUTATED_UNDER = frozenset({"staticmethod", "classmethod"})


def _mutated(node: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    """Return whether mutmut 3.10.0 mutates ``node`` for its decorators.

    It does under none, and under one alone that `_MUTATED_UNDER` names, written bare.
    """
    match node.decorator_list:
        case []:
            return True
        case [ast.Name(id=name)]:
            return name in _MUTATED_UNDER
    return False


def functions(source: str, module: str) -> dict[str, range]:
    """Return each function and method mutmut mutates in ``source``, by its name, with its lines.

    A decorator is its function's. A function mutmut leaves whole for its decorators is none of
    them: a shard asked only such functions would stop on mutmut's filter matching nothing.
    """
    found: dict[str, range] = {}

    def span(node: ast.FunctionDef | ast.AsyncFunctionDef) -> range:
        first = min([node.lineno, *(decorator.lineno for decorator in node.decorator_list)])
        return range(first, (node.end_lineno or node.lineno) + 1)

    for node in ast.parse(source).body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if _mutated(node):
                found[f"{module}.x_{node.name}"] = span(node)
        elif isinstance(node, ast.ClassDef):
            for inner in node.body:
                if isinstance(inner, (ast.FunctionDef, ast.AsyncFunctionDef)) and _mutated(inner):
                    found[f"{module}.xǁ{node.name}ǁ{inner.name}"] = span(inner)
    return found


def touched(source: str, lines: Iterable[int], module: str) -> set[str]:
    """Return the functions of ``source`` that hold one of ``lines``."""
    wanted = set(lines)
    return {name for name, span in functions(source, module).items() if wanted.intersection(span)}


def _is_code(line: str) -> bool:
    stripped = line.strip()
    return bool(stripped) and not stripped.startswith("#")


def _diff(base: str) -> str | None:
    return git_output(
        "-c",
        "diff.noprefix=false",
        "-c",
        "diff.mnemonicPrefix=false",
        "diff",
        "--no-ext-diff",
        "--no-renames",
        "--no-color",
        "--src-prefix=a/",
        "--dst-prefix=b/",
        "--unified=0",
        base,
        "HEAD",
        "--",
        f"{PACKAGE}/",
        cwd=ROOT,
    )


def changes(diff: str) -> dict[str, tuple[set[int], set[int]]] | None:
    """Return each file's code lines removed, by the base's numbering, and added, by the head's.

    None where the diff holds a line of a shape this does not read.
    """
    found: dict[str, tuple[set[int], set[int]]] = {}
    old_path = new_path = None
    old_line = new_line = 0
    for line in diff.splitlines():
        if line.startswith(("diff --git ", "--- ", "+++ ")):
            paths = _paths(line, (old_path, new_path))
            if paths is None:
                return None
            old_path, new_path = paths
        elif (hunk := _HUNK.match(line)) is not None:
            old_line, new_line = int(hunk[1]), int(hunk[3])
        elif line.startswith("-") and old_path:
            if _is_code(line[1:]):
                found.setdefault(old_path, (set(), set()))[0].add(old_line)
            old_line += 1
        elif line.startswith("+") and new_path:
            if _is_code(line[1:]):
                found.setdefault(new_path, (set(), set()))[1].add(new_line)
            new_line += 1
    return found


def _paths(line: str, paths: tuple[str | None, str | None]) -> tuple[str | None, str | None] | None:
    """Return a file header line's paths, the base's and the head's, or None in another shape."""
    old, new = paths
    if line.startswith("diff --git "):
        return None, None
    if line.startswith("--- "):
        return (None if line == "--- /dev/null" else _strip(line[4:], "a/")), new
    new = None if line == "+++ /dev/null" else _strip(line[4:], "b/")
    return None if "" in (old, new) else (old, new)


def _strip(path: str, prefix: str) -> str:
    """Return a diff's path without its prefix, or "" where it carries none."""
    return path.removeprefix(prefix) if path.startswith(prefix) else ""


def _source(revision: str, path: str) -> str | None:
    if revision == "HEAD":
        file = ROOT / path
        return file.read_text(encoding="utf-8") if file.is_file() else None
    return git_output("show", f"{revision}:{path}", cwd=ROOT)


def patterns(base: str) -> list[str] | None:
    """Return the mutmut name pattern of each function the change from ``base`` touches."""
    diff = _diff(base)
    if diff is None:
        return None
    found = changes(diff)
    if found is None:
        return None
    names: set[str] = set()
    for path, (removed, added) in found.items():
        if not path.endswith(".py"):
            continue
        module = path.removesuffix(".py").replace("/", ".").removesuffix(".__init__")
        head = _source("HEAD", path)
        if head is None:
            continue
        names |= touched(head, added, module)
        # A function a removed line was in is touched where the head still holds it.
        old = _source(base, path)
        if old is not None and removed:
            names |= touched(old, removed, module) & set(functions(head, module))
    return [f"{name}__mutmut_*" for name in sorted(names)]


def main(argv: list[str]) -> int:
    """Print a pattern for each function the change from BASE touches."""
    parser = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
        allow_abbrev=False,
    )
    parser.add_argument("base")
    args = parser.parse_args(argv)
    found = patterns(args.base)
    if found is None:
        print("code_changes: git gave no diff this reads", file=sys.stderr)
        return EXIT_CANNOT_RUN
    for pattern in found:
        print(pattern)
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
