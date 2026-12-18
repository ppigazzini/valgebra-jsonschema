# The CI lanes

One workflow, `.github/workflows/ci.yml`, runs on a push to `main` or `github_ci`, a pull request
into `main`, each night at 04:37 UTC and a dispatch. A tag or another branch runs nothing: the
commit a tag names ran on the branch that carries it. A newer push to the same ref cancels the run
still going, keyed by event as well, so a push to `main` never cancels the night.

## What a push runs

| job | what it holds |
|---|---|
| `lint, types and tests, on Linux at 3.15` | `uv lock --check`, ruff, ty, `tools/check_markdown.py`, the suite at 100% branch coverage under `-X warn_default_encoding`, and every study with `--check`; it records a context for each test and uploads the coverage file as `contexts` |
| `the suite on Linux at 3.11, ..., 3.15t` | the suite on every interpreter `requires-python` admits, the free-threaded 3.14t and 3.15t among them |
| `the suite on macos-26 at 3.15`, `... windows-2025-vs2026 at 3.15` | the suite on the newest interpreter of each other platform |
| `the wheel, the site and the audits` | the wheel built and imported, the site built strict, `gh actions-lock --verify`, zizmor, the public names against the last tag, and pip-audit over the exported lock |
| `mutants plan`, `mutants K` | the mutation sweep of the functions the push changes, below |

The suite and the platforms wait for the first job, so a commit that fails the gate takes no macOS
or Windows runner.

## The mutation lanes

mutmut 3.10.0 mutates the package's functions and runs the tests against each mutant, through
`tools/mutation.py`, which writes a report of every mutant's status and change.
`tools/mutation_gate.py` reads the reports against `tools/mutation_baseline.json`.

**A survivor is a hole in the tests until it is argued.** The baseline holds only equivalent
mutants, each under `_accepted` with the argument for why no input tells it apart from the code:
a mutant a test can kill is killed, and one only a search failed to tell apart stays open. A
survivor outside the baseline fails the gate at exit 1, and so, without `--new-only`, does an
entry that no longer survives.

**A mutant that returns no verdict is a rig fault**, at exit 2: a timeout, a worker killed by a
signal, or one left unchecked. It is repaired in the rig or the code, never written into the
baseline. pytest-timeout fails a test past a minute from `SIGALRM`, so a mutant that never ends is
caught rather than stopped by mutmut's own bound, (its tests' time + `timeout_constant`) x 15 wall
seconds. One that never ends while it allocates is caught sooner: the sweep holds each process to
2.5 GiB of data (`MEMORY` in `tools/mutation.py`), where four such runs at once would swap a runner
past mutmut's bound, and `tools/sweep_plugin.py`, which every run of the sweep loads, fails a test
holding 2 GiB with `pytest.fail`, as pytest-timeout's signal method fails one past its time. A test
that filled the limit would leave nothing for what runs next, pytest reading the test's output and
writing its native traceback, pluggy handing the failure on, and the failures pytest cannot report
end its session in an exception, which mutmut counts as no verdict; the exception `pytest.fail`
raises is no `Exception`, so code that catches every error does not hold it back. The sweep raises
the recursion limit threefold for the frames mutmut's trampoline adds to each call.

**The sweep runs under `-X warn_default_encoding`**, as the suite does on CI, so a text read in
the locale's encoding warns and the suite's `error::EncodingWarning` filter fails the test: a
mutant dropping an encoding is caught where the locale is UTF-8 as well.

**A shard runs the tests that run its functions, and no other.** The first job records a context
for each test (`COVERAGE_CORE=ctrace`, `--cov-context=test`), and `tools/mutation.py --contexts`
hands mutmut the tests that executed a line of a function the shard sweeps. A test that runs no
line of a function calls no mutant of it, so it could not catch one.

**A cache hides what it keeps from the sweep.** mutmut runs the chosen tests once in its own
process and forks each mutant's run from it, so a cache those tests filled answers in the mutant's
run before the mutated code is reached. `_ecma` keeps each pattern's translation by its text: a
pattern that only `compile_schema` asks for is translated before any mutant exists, and under none.
A function behind a cache is held by tests that call it directly, as the tables of
`TestEcmaDialect` in `tests/test_schema.py` call `ecma`, and a survivor in one is read against
those tests before it is argued as equivalent. `_SHARED` keeps the callable of a part a fixpoint
leaves open by the text it is read from, and `typing` keeps that callable alive past the test that
made it, so a set compiled again at membership is compiled by the getter of the first compile:
every test reads a table of its own (`tests/conftest.py`), and a mutant's run compiles its own
sets. No test empties a cache the run shares: mutmut hands the clean run its tests as a set, in an
order each process draws anew, so a mutant reached only through an emptied cache would be caught or
survive by where the emptying fell in that order. A test of the cache reads a fresh one of the same
kind around the function it keeps.

**A push sweeps what it changes.** `mutants plan` lists the functions the diff changes against
the base `tools/change_base.py` names (`tools/code_changes.py`), and the four `mutants K` shards
sweep them and gate `--new-only`: a survivor of a changed function outside the baseline fails the
push. A push changing no function starts no shard. mutmut 3.10.0 leaves a function under any
decorator but a lone bare `staticmethod` or `classmethod` whole, so the list holds none of those:
a shard asked only such functions would stop on mutmut's filter matching nothing.

**The night sweeps every function.** Eight `nightly mutation sweep K` shards each sweep an eighth
of the package with the same selection, and `nightly mutation report` merges the eight reports
and gates them whole, both directions. A dispatch runs the night with `nightly` set, its default.

To sweep locally, with the mutation group installed:

```bash
uv sync --locked --group mutation
uv run --no-sync python tools/mutation.py --patterns functions.txt --report mutants.json
uv run --no-sync python tools/mutation_gate.py --new-only --report mutants.json
```

`functions.txt` lists mutmut's patterns, one a line, `valgebra_jsonschema.patterns.x_ecma__mutmut_*`
for a function; `--contexts .coverage` narrows the tests as the lanes do, from a coverage file a
suite run recorded with `--cov-context=test`.
