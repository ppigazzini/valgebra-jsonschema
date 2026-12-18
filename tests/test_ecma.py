"""`pattern` finds a match where an ECMAScript engine does, on the texts recorded with its answers.

`tools/ecma.py --record` asked Node's `RegExp`, for each pattern the vendored suites name and each
one the tool writes for a construct of the translation, whether it finds a match in each of a set
of texts, and wrote the texts and answers to `tests/data/ecma-patterns.json`. These hold the
compiler to every answer, and to the patterns it refuses, so a change to the translation that
reads one text otherwise fails here, with no Node needed. A construct added to the translation
is a pattern added to the tool's `WRITTEN` and the record written again.
"""

import json
from pathlib import Path
from typing import Any

import pytest

from valgebra_jsonschema.errors import Unsupported
from valgebra_jsonschema.schema import compile_schema

DATA = Path(__file__).parent / "data"
RECORD = json.loads((DATA / "ecma-patterns.json").read_text(encoding="utf-8"))
PATTERNS: list[dict[str, Any]] = RECORD["patterns"]


def _named(document: object) -> set[str]:
    found: set[str] = set()
    if isinstance(document, dict):
        for key, value in document.items():
            if key == "pattern" and isinstance(value, str):
                found.add(value)
            if key == "patternProperties" and isinstance(value, dict):
                found.update(value)
            found |= _named(value)
    elif isinstance(document, list):
        for value in document:
            found |= _named(value)
    return found


def test_every_pattern_finds_a_match_where_the_engine_does():
    wrong = []
    for entry in PATTERNS:
        if entry.get("refused"):
            continue
        schema = compile_schema({"type": "string", "pattern": entry["pattern"]})
        for text, found in zip(entry["texts"], entry["found"], strict=True):
            if schema.is_valid(text) != (found == "1"):
                wrong.append((entry["pattern"], text, found))
    assert sum(len(entry.get("texts", ())) for entry in PATTERNS) > 5000
    assert not wrong, f"{len(wrong)} texts read otherwise than {RECORD['engine']}: {wrong[:10]}"


@pytest.mark.parametrize(
    "pattern", [entry["pattern"] for entry in PATTERNS if entry.get("refused")]
)
def test_a_refused_pattern_is_refused_still(pattern):
    with pytest.raises(Unsupported):
        compile_schema({"type": "string", "pattern": pattern})


def test_the_record_holds_every_pattern_the_vendored_suites_name():
    named: set[str] = set()
    for path in DATA.glob("json-schema-test-suite*/**/*.json"):
        named |= _named(json.loads(path.read_text(encoding="utf-8")))
    recorded = {entry["pattern"] for entry in PATTERNS}
    assert named <= recorded, sorted(named - recorded)


def test_a_pattern_annex_b_reads_is_asked_of_no_astral_text():
    """Annex B reads code units where the compiler reads code points, which the ledger states."""
    lenient = [entry for entry in PATTERNS if entry.get("flags") == ""]
    assert lenient
    for entry in lenient:
        assert all(ord(c) < 0x10000 for text in entry["texts"] for c in text), entry["pattern"]
