import json
from pathlib import Path

import pytest

from valgebra_jsonschema.suite import REMOTE, remotes, run, run_older

SUITE = Path(__file__).parent / "data" / "json-schema-test-suite"
REMOTES = Path(__file__).parent / "data" / "json-schema-test-suite-remotes"
DRAFT7 = Path(__file__).parent / "data" / "json-schema-test-suite-draft7"


@pytest.fixture(scope="module")
def outcomes():
    return run(SUITE)


def test_every_case_the_compiler_accepts_gets_the_specified_verdict(outcomes):
    failures = [f for o in outcomes.values() for f in o.failures]
    assert failures == []


def test_the_compiler_accepts_the_core_assertion_vocabulary(outcomes):
    for stem in (
        "type",
        "enum",
        "const",
        "minimum",
        "maximum",
        "exclusiveMinimum",
        "exclusiveMaximum",
        "multipleOf",
        "minLength",
        "maxLength",
        "pattern",
        "items",
        "prefixItems",
        "minItems",
        "maxItems",
        "contains",
        "properties",
        "required",
        "additionalProperties",
        "allOf",
        "anyOf",
        "oneOf",
        "not",
        "if-then-else",
        "dependentRequired",
        "boolean_schema",
    ):
        # A few cases in these files combine the keyword with `unevaluated*`, which is out
        # of scope; nothing else may be skipped.
        assert all("unevaluated" in r for r in outcomes[stem].reasons), stem


def test_a_skip_names_its_reason(outcomes):
    for o in outcomes.values():
        assert sum(o.reasons.values()) == o.skipped


def test_a_remote_is_named_by_the_uri_its_cases_reach_it_by():
    documents = remotes(REMOTES)
    assert len(documents) == len(list(REMOTES.rglob("*.json")))
    assert documents[REMOTE + "integer.json"] == {"type": "integer"}
    name = REMOTES / "draft7" / "name.json"
    assert documents[REMOTE + "draft7/name.json"] == json.loads(name.read_text(encoding="utf-8"))


def test_an_older_draft_s_cases_get_the_specified_verdict_through_upgrade():
    outcomes = run_older(DRAFT7, 7, remotes(REMOTES))
    assert set(outcomes) == {p.stem for p in DRAFT7.glob("*.json")}
    assert [f for o in outcomes.values() for f in o.failures] == []
    # Upgraded, an array `items` and `dependencies` compile, and a remote declaring no dialect
    # is read in draft 7. What is skipped is a group naming the draft-07 meta-schema, which
    # the remotes do not hold.
    skipped = {stem: dict(o.reasons) for stem, o in outcomes.items() if o.skipped}
    assert skipped == {"definitions": {"$ref 'http": 2}, "ref": {"$ref 'http": 2}}
