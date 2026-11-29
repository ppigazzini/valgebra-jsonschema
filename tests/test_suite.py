import json
from pathlib import Path

import pytest

from valgebra_jsonschema.suite import DIALECTS, REMOTE, remotes, run, run_file, run_older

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


def _case(description: str, data: object, *, valid: bool) -> dict[str, object]:
    return {"description": description, "data": data, "valid": valid}


#: Two remote documents, one an array of one integer as draft 7 writes it.
DOCUMENTS = {
    REMOTE + "integer.json": {"type": "integer"},
    REMOTE + "tuple.json": {"items": [{"type": "integer"}], "additionalItems": False},
}


def test_a_file_counts_each_case_and_names_each_failure(tmp_path: Path):
    groups = [
        {
            "description": "plain",
            "schema": {"$ref": REMOTE + "integer.json"},
            "tests": [_case("one", 1, valid=True), _case("text", "x", valid=True)],
        },
        # Two groups refused for one reason, and a group after them, which still runs.
        {
            "description": "far",
            "schema": {"$ref": "http://example.com/x"},
            "tests": [_case("a", 1, valid=True), _case("b", 2, valid=True)],
        },
        {
            "description": "farther",
            "schema": {"$ref": "http://example.com/y"},
            "tests": [_case("a", 1, valid=True), _case("b", 2, valid=True)],
        },
        {
            "description": "clock",
            "schema": {"format": "time"},
            "tests": [_case("noon", "12:00:00Z", valid=True), _case("word", "noon", valid=False)],
        },
    ]
    path = tmp_path / "cases.json"
    path.write_text(json.dumps(groups), encoding="utf-8")
    asserted = run_file(path, assert_format=True, documents=DOCUMENTS)
    assert (asserted.passed, asserted.failed, asserted.skipped, asserted.opaque) == (3, 1, 4, 2)
    assert asserted.failures == ["cases: plain / text"]
    assert asserted.reasons == {"$ref 'http": 4}
    annotated = run_file(path, documents=DOCUMENTS)
    assert (annotated.passed, annotated.failed, annotated.opaque) == (2, 2, 0)
    assert annotated.failures == ["cases: plain / text", "cases: clock / word"]
    # With no documents the first group's remote is refused as well.
    assert run_file(path).reasons == {"$ref 'http": 6}


def test_an_older_draft_s_group_is_upgraded_unless_it_declares_another_dialect(tmp_path: Path):
    groups = [
        {
            "description": "undeclared",
            "schema": {"dependencies": {"a": ["b"]}},
            "tests": [_case("a alone", {"a": 1}, valid=False)],
        },
        # The remote declares no dialect, so it is read in the file's, where `items` is a tuple.
        {
            "description": "draft 7",
            "schema": {"$schema": DIALECTS[7], "$ref": REMOTE + "tuple.json"},
            "tests": [
                _case("one integer", [1], valid=True),
                _case("one text", ["x"], valid=False),
                _case("two", [1, 2], valid=False),
            ],
        },
        # A group declaring draft 2020-12 is read in it, which knows no `dependencies`.
        {
            "description": "2020-12",
            "schema": {
                "$schema": "https://json-schema.org/draft/2020-12/schema",
                "dependencies": {"a": ["b"]},
            },
            "tests": [_case("a alone", {"a": 1}, valid=True)],
        },
    ]
    path = tmp_path / "older.json"
    path.write_text(json.dumps(groups), encoding="utf-8")
    outcome = run_file(path, draft=7, documents=DOCUMENTS)
    assert (outcome.passed, outcome.failed, outcome.skipped) == (4, 0, 1)
    assert outcome.reasons == {"keyword 'dependencies' is not supported": 1}


def test_a_draft_04_group_is_upgraded_as_draft_04(tmp_path: Path):
    groups = [
        {
            "description": "flag",
            "schema": {"minimum": 5, "exclusiveMinimum": True},
            "tests": [_case("five", 5, valid=False), _case("six", 6, valid=True)],
        }
    ]
    path = tmp_path / "four.json"
    path.write_text(json.dumps(groups), encoding="utf-8")
    outcome = run_file(path, draft=4)
    assert (outcome.passed, outcome.failed, outcome.skipped) == (2, 0, 0)


def test_a_directory_runs_its_files_and_its_optional_ones_by_relative_stem(tmp_path: Path):
    group = {
        "description": "remote",
        "schema": {"$ref": REMOTE + "integer.json"},
        "tests": [_case("one", 1, valid=True)],
    }
    for name in ("a.json", "optional/b.json", "other/c.json"):
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(json.dumps([group]), encoding="utf-8")
    (tmp_path / "notes.txt").write_text("not a suite file", encoding="utf-8")
    outcomes = run(tmp_path, DOCUMENTS)
    assert sorted(outcomes) == ["a", "optional/b"]
    assert all((o.passed, o.skipped) == (1, 0) for o in outcomes.values())
