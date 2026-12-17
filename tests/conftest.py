"""What every test starts from: a table of shared callables of its own.

`Compiler.shared_beside` keeps the callable of a part a fixpoint leaves open in `_SHARED`, by the
text the part is read from, while a schema holds it, and `typing` keeps the last annotations it
built, so the table outlives the test that filled it. A later compile of the same text then
answers with the getter of the compile that made the callable first, and a set compiled again at
membership is compiled by that compile's options. Read against a table of its own, each test
compiles its sets by its own compiles: a mutant's run, which mutmut forks from a run of the tests
before it, among them.
"""

from __future__ import annotations

from weakref import WeakValueDictionary

import pytest

from valgebra_jsonschema import schema


@pytest.fixture(autouse=True)
def _shared_tests_of_its_own(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(schema, "_SHARED", WeakValueDictionary())
