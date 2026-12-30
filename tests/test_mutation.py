"""The mutation lanes' tools, as valgebra holds its own: the base, the diff, a shard, the gate."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tomllib
from pathlib import Path
from typing import Any

import pytest
from coverage import CoverageData

sys.path.insert(0, str(Path(__file__).parent.parent / "tools"))
import change_base
import code_changes
import mutation
import mutation_gate

FILE = "valgebra_jsonschema/schema.py"
STUB = "valgebra_jsonschema.schema.x_stub"


def _mutant(number: int, status: str, removed: str = "", added: str = "") -> dict[str, Any]:
    change = f"--- {FILE}\n+++ {FILE}\n@@ -3,1 +3,1 @@\n-    {removed}\n+    {added}"
    return {"name": f"{STUB}__mutmut_{number}", "file": FILE, "status": status, "change": change}


SWEPT = [
    _mutant(3, "survived", "a or b", "a and b"),
    _mutant(1, "killed"),
    _mutant(2, "survived", "a or b", "a and b"),
    _mutant(9, "no tests", 'x = " = ..."', 'x = "XX = ...XX"'),
]
ALIKE = f"{FILE}: {STUB}: a or b -> a and b"
TEXT = f'{FILE}: {STUB}: x = " = ..." -> x = "XX = ...XX"'


def _write(path: Path, mutants: list[dict[str, Any]]) -> Path:
    path.write_text(json.dumps(mutation.report([], mutants)), encoding="utf-8")
    return path


def _baseline(path: Path, survivors: list[str], notes: dict[str, str] | None = None) -> Path:
    recorded: dict[str, Any] = {"format": mutation.FORMAT, "tool": mutation.TOOL}
    recorded |= {"_accepted": notes or {}, "survivors": survivors}
    path.write_text(json.dumps(recorded), encoding="utf-8")
    return path


def test_a_survivor_is_named_by_its_function_its_change_and_its_place_among_alike() -> None:
    # Two mutants of `stub` change one condition alike: mutmut's numbering ranks them, and a lone
    # change carries no rank; no name holds a line, which code around it moves.
    assert mutation_gate.identities(SWEPT) == {f"{ALIKE} #1", f"{ALIKE} #2", TEXT}
    moved = json.loads(json.dumps(SWEPT).replace("@@ -3,1 +3,1 @@", "@@ -40,1 +40,1 @@"))
    assert mutation_gate.identities(moved) == mutation_gate.identities(SWEPT)


def _gate(tmp_path: Path, mutants: list[dict[str, Any]], baseline: Path, *flags: str) -> int:
    report = _write(tmp_path / "report.json", mutants)
    argv = ["--report", str(report), "--baseline", str(baseline), *flags]
    try:
        return mutation_gate.main(argv)
    except SystemExit as stopped:
        return int(stopped.code or 0)


def test_the_empty_baseline_fails_on_every_survivor_and_a_whole_sweep_on_a_stale_entry(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    empty = _baseline(tmp_path / "empty.json", [])
    assert _gate(tmp_path, SWEPT, empty) == 1
    assert f"NEW SURVIVOR: {TEXT}" in capsys.readouterr().out
    caught = [m | {"status": "killed"} for m in SWEPT]
    assert _gate(tmp_path, caught, empty) == 0
    # An accepted survivor the tests catch now is stale in a whole sweep, never in a partial one.
    stale = _baseline(tmp_path / "stale.json", [TEXT], {TEXT: "equivalent: the text is shown"})
    assert _gate(tmp_path, caught, stale) == 1
    assert f"NO LONGER A SURVIVOR: {TEXT}" in capsys.readouterr().out
    assert _gate(tmp_path, caught, stale, "--new-only") == 0


def test_an_accepted_survivor_needs_its_argument_and_an_argument_its_survivor(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    every = sorted(mutation_gate.identities(SWEPT))
    unargued = _baseline(tmp_path / "unargued.json", every)
    assert _gate(tmp_path, SWEPT, unargued) == 1
    assert "SURVIVOR WITHOUT A NOTE" in capsys.readouterr().out
    argued = dict.fromkeys(every, "equivalent")
    assert _gate(tmp_path, SWEPT, _baseline(tmp_path / "argued.json", every, argued)) == 0
    orphan = _baseline(tmp_path / "orphan.json", every, argued | {"x: y: z": "gone"})
    assert _gate(tmp_path, SWEPT, orphan) == 1
    assert "ACCEPTED WITHOUT A SURVIVOR: x: y: z" in capsys.readouterr().out


def test_an_accepted_survivor_of_a_file_this_tree_does_not_track_is_stale(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    elsewhere = "valgebra_jsonschema/moved.py: valgebra_jsonschema.moved.x_f: a -> b"
    baseline = _baseline(tmp_path / "b.json", [elsewhere], {elsewhere: "equivalent"})
    assert _gate(tmp_path, [], baseline, "--new-only") == 1
    assert (
        "ACCEPTED FOR A FILE THAT IS NOT HERE: valgebra_jsonschema/moved.py"
        in capsys.readouterr().out
    )


@pytest.mark.parametrize("status", ["timeout", "segfault", "not checked", "suspicious"])
def test_a_mutant_that_returned_no_verdict_is_a_rig_fault(tmp_path: Path, status: str) -> None:
    baseline = _baseline(tmp_path / "b.json", [])
    assert _gate(tmp_path, [*SWEPT, _mutant(5, status)], baseline) == 2


def test_no_report_another_release_and_no_baseline_each_leave_the_gate_unrun(
    tmp_path: Path,
) -> None:
    def gate(*argv: str) -> int:
        try:
            return mutation_gate.main(list(argv))
        except SystemExit as stopped:
            return int(stopped.code or 0)

    report = tmp_path / "report.json"
    assert gate("--report", str(report)) == 2
    report.write_text(
        json.dumps({**mutation.report([], []), "tool": "mutmut 3.8.0"}), encoding="utf-8"
    )
    assert gate("--report", str(report)) == 2
    _write(report, SWEPT)
    assert gate("--report", str(report), "--baseline", str(tmp_path / "none.json")) == 2
    baseline = tmp_path / "recorded.json"
    assert gate("--report", str(report), "--baseline", str(baseline), "--update") == 0
    assert json.loads(baseline.read_text(encoding="utf-8"))["survivors"] == sorted(
        mutation_gate.identities(SWEPT)
    )


def test_a_change_touches_the_functions_a_line_of_its_code_lies_in() -> None:
    # A nested function is its holder's, a decorator its function's, and a class's own lines,
    # outside any method, name nothing mutmut mutates; nor does a function mutmut 3.10.0 leaves
    # whole for its decorators, any but a lone bare `staticmethod` or `classmethod`.
    source = (
        "def plain():\n"  # 1
        "    def inner():\n"  # 2
        "        return 1\n"  # 3
        "    return inner\n"  # 4
        "@decorated\n"  # 5
        "def wrapped():\n"  # 6
        "    return 2\n"  # 7
        "class Holder:\n"  # 8
        "    size = 3\n"  # 9
        "    def method(self):\n"  # 10
        "        return 4\n"  # 11
        "    @classmethod\n"  # 12
        "    def made(cls):\n"  # 13
        "        return 5\n"  # 14
        "    @staticmethod\n"  # 15
        "    def static():\n"  # 16
        "        return 6\n"  # 17
        "    @property\n"  # 18
        "    def read(self):\n"  # 19
        "        return 7\n"  # 20
        "    @staticmethod\n"  # 21
        "    @cache\n"  # 22
        "    def kept():\n"  # 23
        "        return 8\n"  # 24
    )
    assert code_changes.touched(source, {3, 5, 7, 9, 11, 12, 17, 20, 22, 24}, "m") == {
        "m.x_plain",
        "m.xǁHolderǁmethod",
        "m.xǁHolderǁmade",
        "m.xǁHolderǁstatic",
    }
    assert code_changes.touched(source, {5, 9, 18, 21}, "m") == set()


def test_a_diff_s_code_lines_are_read_and_its_blank_and_comment_lines_are_not() -> None:
    diff = (
        "diff --git a/valgebra_jsonschema/m.py b/valgebra_jsonschema/m.py\n"
        "--- a/valgebra_jsonschema/m.py\n"
        "+++ b/valgebra_jsonschema/m.py\n"
        "@@ -4,2 +4,3 @@\n"
        "-    return 1\n"
        "-\n"
        "+    # a comment\n"
        "+    return 2\n"
        "+\n"
    )
    assert code_changes.changes(diff) == {"valgebra_jsonschema/m.py": ({4}, {5})}
    unprefixed = diff.replace("--- a/", "--- ").replace("+++ b/", "+++ ")
    assert code_changes.changes(unprefixed) is None


def _repo(tmp_path: Path) -> Path:
    def git(*argv: str) -> str:
        return subprocess.run(  # noqa: S603 - git, on a repository this test makes
            ["git", "-C", str(tmp_path), *argv],  # noqa: S607
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=True,
            env={
                **os.environ,
                "GIT_AUTHOR_NAME": "t",
                "GIT_AUTHOR_EMAIL": "t@t",
                "GIT_COMMITTER_NAME": "t",
                "GIT_COMMITTER_EMAIL": "t@t",
            },
        ).stdout.strip()

    git("init", "-q", "-b", "main")
    for number in (1, 2, 3):
        (tmp_path / "f.txt").write_text(str(number), encoding="utf-8")
        git("add", "f.txt")
        git("commit", "-q", "-m", f"commit {number}")
    return tmp_path


def test_a_push_is_measured_from_the_tip_it_replaced_and_a_base_at_head_from_its_parent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = _repo(tmp_path)
    monkeypatch.setattr(change_base, "CHECKOUT", repo)
    first = change_base._commit("HEAD~2")
    parent = change_base._commit("HEAD~1")
    for base, expected in ((first, first), (change_base._commit("HEAD"), parent)):
        monkeypatch.setenv("BASE_SHA", base or "")
        monkeypatch.setenv("EVENT", "push")
        assert change_base.main([]) == 0
        assert capsys.readouterr().out.strip() == expected
    monkeypatch.setenv("BASE_SHA", "0" * 40)
    monkeypatch.setenv("DEFAULT_BRANCH", "")
    assert change_base.main([]) == 2


@pytest.mark.parametrize(
    ("hosted", "flags", "swept"), [("", [], False), ("true", [], True), ("", ["--local"], True)]
)
def test_a_sweep_runs_on_github_alone_unless_it_is_asked_for_here(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
    hosted: str,
    flags: list[str],
    *,
    swept: bool,
) -> None:
    """A refused sweep mutates nothing and writes no report."""
    monkeypatch.setenv("GITHUB_ACTIONS", hosted)
    ran: list[Path] = []
    monkeypatch.setattr(mutation, "run", lambda out, *_: ran.append(out) or 0)
    report = tmp_path / "mutants.json"
    assert mutation.main(["--report", str(report), *flags]) == (0 if swept else 2)
    assert ran == ([report] if swept else [])
    assert ("it runs on GitHub alone" in capsys.readouterr().err) is not swept


def test_a_bare_mutmut_run_stops_at_a_plugin_no_module_is(tmp_path: Path) -> None:
    """The sweep alone puts its own plugin in that one's place."""
    config = tomllib.loads((mutation.ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    given = config["tool"]["mutmut"]["pytest_add_cli_args"]
    assert given[:2] == ["-p", mutation.ABSENT]
    ran = subprocess.run(  # noqa: S603 - this suite's own pytest
        [sys.executable, "-m", "pytest", *given[:2], str(tmp_path)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    assert ran.returncode != 0
    assert f"No module named '{mutation.ABSENT}'" in ran.stderr


def test_a_shard_takes_every_n_th_function_and_a_name_its_function_s_mutants_alone() -> None:
    patterns = [f"m.x_{name}__mutmut_*" for name in "abcde"]
    assert mutation.shard(patterns, "1/2") == ["m.x_b__mutmut_*", "m.x_d__mutmut_*"]
    assert sorted(mutation.shard(patterns, "0/2") + mutation.shard(patterns, "1/2")) == patterns
    with pytest.raises(ValueError, match="0 <= K < N"):
        mutation.shard(patterns, "2/2")
    assert mutation.named("m.x_a__mutmut_12", "m.x_a__mutmut_*")
    assert not mutation.named("m.x_ab__mutmut_1", "m.x_a__mutmut_*")
    assert all(p.startswith("valgebra_jsonschema.") for p in mutation.every_pattern())


def test_a_sweep_runs_the_tests_that_run_a_line_of_its_functions(tmp_path: Path) -> None:
    # A context is a test's node id and its phase. A test running a line of the function is
    # chosen; one running a line outside it, a file `[tool.mutmut]` leaves out, and a line run at
    # collection, in no test, are not.
    module = Path(mutation.ROOT, "valgebra_jsonschema", "mcp.py")
    spans = mutation.functions(module.read_text(encoding="utf-8"), "valgebra_jsonschema.mcp")
    span = spans["valgebra_jsonschema.mcp.x__names_an_object"]
    data = CoverageData(str(tmp_path / ".coverage"))
    for context, line in (
        ("tests/test_mcp.py::test_inside[one]|run", span.start + 1),
        ("tests/test_mcp.py::test_outside|run", span.start - 1),
        ("tests/test_docs.py::test_left_out|run", span.start + 1),
        ("", span.start),
    ):
        data.set_context(context)
        data.add_lines({str(module): [line]})
    # Coverage on Windows writes the file by its own separator.
    data.set_context("tests/test_mcp.py::test_on_windows|run")
    data.add_lines({"C:\\work\\valgebra_jsonschema\\mcp.py": [span.start + 1]})
    data.write()
    pattern = "valgebra_jsonschema.mcp.x__names_an_object__mutmut_*"
    assert mutation.selected([pattern], tmp_path / ".coverage") == [
        "tests/test_mcp.py::test_inside[one]",
        "tests/test_mcp.py::test_on_windows",
    ]


def test_a_coverage_file_with_no_test_s_context_is_refused(tmp_path: Path) -> None:
    module = Path(mutation.ROOT, "valgebra_jsonschema", "mcp.py")
    data = CoverageData(str(tmp_path / ".coverage"))
    data.add_lines({str(module): [1]})
    data.write()
    with pytest.raises(ValueError, match="holds no test's context"):
        mutation.selected(
            ["valgebra_jsonschema.mcp.x__names_an_object__mutmut_*"], tmp_path / ".coverage"
        )


@pytest.mark.skipif(
    sys.platform != "linux", reason="the sweep runs on Linux, whose kernel holds the data limit"
)
@pytest.mark.parametrize(
    ("asked", "outcome"), [(mutation.MEMORY // 4, "1 passed"), (mutation.MEMORY, "1 failed")]
)
def test_a_run_holding_more_than_the_sweep_s_memory_fails_as_a_test_fails(
    tmp_path: Path, asked: int, outcome: str
) -> None:
    # A run held to the bound fails a test that asks past it, which mutmut counts as killed,
    # and passes one asking a quarter of it. Neither touches what it asks, so no page is used.
    (tmp_path / "test_asks.py").write_text(
        f"def test_asks() -> None:\n    assert bytes({asked})\n", encoding="utf-8"
    )
    runs = "import sys\nimport pytest\nsys.exit(pytest.main(['-p', 'no:cacheprovider']))\n"
    ran = subprocess.run(  # noqa: S603 - this interpreter, on a test this test writes
        [sys.executable, "-c", mutation._BOUND + runs],
        capture_output=True,
        encoding="utf-8",
        check=False,
        cwd=tmp_path,
        env={k: v for k, v in os.environ.items() if k != "PYTEST_ADDOPTS"},
    )
    assert outcome in ran.stdout, ran.stdout + ran.stderr


#: A test that holds more at each step, as a mutant looping while it allocates does.
_GROWS = """
def test_runs() -> None:
    held = []
    while True:
        held.append(bytearray(4096))
"""
#: A test that catches `MemoryError` and goes on, as code catching every error does: it asks in
#: halves until 64 bytes are refused, holding all it got, and asks once more.
_FILLS = """
def test_runs() -> None:
    held = []
    size = 1 << 24
    while size >= 64:
        try:
            held.append(bytearray(size))
        except MemoryError:
            size //= 2
    held.append(bytearray(1 << 20))
"""


@pytest.mark.skipif(
    sys.platform != "linux", reason="the sweep runs on Linux, whose kernel holds the data limit"
)
@pytest.mark.parametrize("runs", [_GROWS, _FILLS], ids=["grows", "fills"])
def test_a_run_out_of_the_sweep_s_memory_fails_as_a_test_fails(tmp_path: Path, runs: str) -> None:
    # Out of data, pytest could not read the test's output nor write the native traceback
    # mutmut asks for, and an exception out of `pytest.main` is what mutmut counts as no
    # verdict. The sweep's plugin fails the test short of the limit, past any `except` of the
    # test's own, so the run reports the failure and returns.
    (tmp_path / "test_runs.py").write_text(runs, encoding="utf-8")
    tools = Path(mutation.__file__).resolve().parent
    main = (
        f"import sys\nsys.path.insert(0, {str(tools)!r})\nimport pytest\n"
        f"sys.exit(pytest.main(['--tb=native', '-x', '-p', 'no:cacheprovider', "
        f"'-p', {mutation.PLUGIN!r}]))\n"
    )
    ran = subprocess.run(  # noqa: S603 - this interpreter, on a test this test writes
        [sys.executable, "-c", mutation._BOUND + main],
        capture_output=True,
        encoding="utf-8",
        check=False,
        cwd=tmp_path,
        env={k: v for k, v in os.environ.items() if k != "PYTEST_ADDOPTS"},
    )
    stopped = "the test holds more than the sweep's" in ran.stdout
    assert (ran.returncode, "1 failed" in ran.stdout, stopped) == (1, True, True), (
        ran.stdout + ran.stderr
    )
