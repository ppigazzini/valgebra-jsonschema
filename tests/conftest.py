"""What every test starts from: tables of shared sets of its own.

`Compiler.shared_beside` keeps the callable of a part a fixpoint leaves open in `_SHARED`, by the
text the part is read from, while a schema holds it, and `typing` keeps the last annotations it
built, so the table outlives the test that filled it. A later compile of the same text then
answers with the getter of the compile that made the callable first, and a set compiled again at
membership is compiled by that compile's options. The package's `functools` caches outlive a test
as well, each answering with what the first test to ask was given. Read against tables of its own,
each test compiles its sets by its own compiles: a mutant's run, which mutmut forks from a run of
the tests before it, among them, where a cache filled before the mutant answers for it.
"""

from __future__ import annotations

import os
import sys
from weakref import WeakValueDictionary

import pytest

from valgebra_jsonschema import patterns, sample, schema

#: The functions of the package that keep what they answer.
_CACHED = [
    held
    for module in (patterns, sample, schema)
    for held in vars(module).values()
    if hasattr(held, "cache_clear") and held.__module__ == module.__name__
]


def pytest_configure() -> None:
    """Hand ``-X warn_default_encoding`` to each worker, which takes the environment alone."""
    if sys.flags.warn_default_encoding:
        os.environ["PYTHONWARNDEFAULTENCODING"] = "1"


@pytest.fixture(autouse=True)
def _shared_tests_of_its_own(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(schema, "_SHARED", WeakValueDictionary())
    for cached in _CACHED:
        cached.cache_clear()
