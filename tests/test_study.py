"""The study files read back as the records they declare, and refuse what contradicts itself."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest
from valgebra import ValidationError

from valgebra_jsonschema.study import (
    StudyError,
    dumps,
    load_containment,
    load_corpus,
    load_edits,
    load_suite,
)

STUDIES = Path(__file__).resolve().parent.parent / "docs" / "studies"


def _suite() -> Any:
    return {
        "format": 1,
        "draft": "7",
        "suite_commit": "a" * 40,
        "files": [
            {"file": "type", "passed": 3, "failed": 1, "skipped": 2, "opaque": 1},
            {"file": "enum", "passed": 0, "failed": 0, "skipped": 0, "opaque": 0},
        ],
    }


def _corpus() -> Any:
    # Every outcome of the first subset is nonzero, so a rule leaving one out of the sum
    # refuses the study, and it disagrees on every value it checks, the most it may. The
    # refused schemas lie in both subsets and the reasons in two rows, so a sum over one of
    # either refuses it too.
    return {
        "format": 1,
        "corpus": "guidance-ai/jsonschemabench",
        "commit": "b" * 40,
        "subsets": [
            {
                "subset": "Github_easy",
                "schemas": 4,
                "compiled": 1,
                "refused": 1,
                "crashed": 1,
                "timed_out": 1,
                "values": 3,
                "disagreed": 3,
            },
            {
                "subset": "Kubernetes",
                "schemas": 2,
                "compiled": 0,
                "refused": 2,
                "crashed": 0,
                "timed_out": 0,
                "values": 0,
                "disagreed": 0,
            },
        ],
        "refusals": [
            {"reason": "the keyword $dynamicRef", "schemas": 2},
            {"reason": "a pattern ECMA-262 refuses under the u flag", "schemas": 1},
        ],
    }


def _containment() -> Any:
    # Every answer of the first row is nonzero, and each count against a label equals the
    # count it is part of, the most it may.
    return {
        "format": 1,
        "suite": "sdbs-uni-p/json-schema-containment-testsuite",
        "commit": "c" * 40,
        "rows": [
            {
                "draft": "7",
                "category": "valid",
                "questions": 5,
                "refused": 1,
                "timed_out": 1,
                "proven": 1,
                "refuted": 1,
                "undecided": 1,
                "proven_against": 1,
                "refuted_against": 1,
            },
            {
                "draft": "4",
                "category": "nonvalid",
                "questions": 0,
                "refused": 0,
                "timed_out": 0,
                "proven": 0,
                "refuted": 0,
                "undecided": 0,
                "proven_against": 0,
                "refuted_against": 0,
            },
        ],
    }


def _edits() -> Any:
    # Every answer of the first row is nonzero, and the second procedure alone decides each
    # question left undecided, the most it may; in the last row it decides one of two.
    return {
        "format": 1,
        "corpus": "guidance-ai/jsonschemabench",
        "commit": "d" * 40,
        "second": "jsonschema-rs 0.67.0",
        "rows": [
            {
                "edit": "property added",
                "questions": 4,
                "proven": 1,
                "refuted": 1,
                "undecided": 2,
                "second_decided": 3,
                "second_alone": 2,
                "contradicted": 0,
            },
            {
                "edit": "maximum raised",
                "questions": 2,
                "proven": 0,
                "refuted": 0,
                "undecided": 2,
                "second_decided": 1,
                "second_alone": 1,
                "contradicted": 0,
            },
        ],
    }


def _text(study):
    """Return a study as JSON text with none of `dumps`' checks, as a hand edit can leave it."""
    return json.dumps(study)


KINDS = [
    pytest.param(_suite, load_suite, id="suite"),
    pytest.param(_corpus, load_corpus, id="corpus"),
    pytest.param(_containment, load_containment, id="containment"),
    pytest.param(_edits, load_edits, id="edits"),
]


@pytest.mark.parametrize(("build", "load"), KINDS)
def test_a_study_written_by_dumps_reads_back_as_the_study_it_was(tmp_path, build, load):
    path = tmp_path / "study.json"
    path.write_text(dumps(build(), load), encoding="utf-8")
    text = path.read_text(encoding="utf-8")
    assert load(text) == build()
    assert text.endswith("}\n")
    assert not text.endswith("\n\n")


@pytest.mark.parametrize(
    ("name", "load"),
    [
        *(
            pytest.param(path.name, load_suite, id=path.name)
            for path in sorted(STUDIES.glob("json-schema-test-suite*.json"))
        ),
        pytest.param("jsonschemabench.json", load_corpus, id="jsonschemabench.json"),
        pytest.param("containment.json", load_containment, id="containment.json"),
        pytest.param("edits.json", load_edits, id="edits.json"),
    ],
)
def test_every_committed_study_writes_back_to_its_own_bytes(name, load):
    # `--check` reads what `--json` wrote: a committed study holds its rules between fields,
    # and `dumps` writes it again to the bytes the tools committed.
    text = (STUDIES / name).read_text(encoding="utf-8")
    assert dumps(load(text), load) == text


@pytest.mark.parametrize("load", [load_suite, load_corpus, load_containment, load_edits])
@pytest.mark.parametrize("text", ["{not json", "", '{"format": 1'])
def test_text_that_is_not_json_is_refused_as_a_study_error(load, text):
    with pytest.raises(StudyError, match="json_invalid") as excinfo:
        load(text)
    assert isinstance(excinfo.value.__cause__, ValidationError)


@pytest.mark.parametrize(
    ("build", "load", "records"),
    [
        (_suite, load_suite, "files"),
        (_corpus, load_corpus, "subsets"),
        (_corpus, load_corpus, "refusals"),
        (_containment, load_containment, "rows"),
    ],
)
def test_a_key_the_format_does_not_name_is_refused_with_its_path(build, load, records):
    study = build()
    study[records][1]["note"] = 0
    with pytest.raises(StudyError, match=re.escape(f"at {records}[1].note")):
        load(_text(study))
    study = build()
    study["note"] = 0
    with pytest.raises(StudyError, match="at note: expected no unexpected key"):
        load(_text(study))


def test_every_failure_in_a_study_is_reported_at_once_with_its_path():
    study = _suite()
    study["format"] = 2
    study["files"][0]["passed"] = -1
    del study["files"][1]["opaque"]
    with pytest.raises(StudyError) as excinfo:
        load_suite(_text(study))
    message = str(excinfo.value)
    assert message.startswith("3 validation errors")
    for path in ("at format:", "at files[0].passed:", "at files[1].opaque:"):
        assert path in message


@pytest.mark.parametrize("count", [-1, True, 1.0, "1", None])
def test_a_count_is_a_non_negative_integer_and_never_a_boolean(count):
    study = _suite()
    study["files"][0]["passed"] = count
    with pytest.raises(StudyError, match=re.escape("at files[0].passed:")):
        load_suite(_text(study))


@pytest.mark.parametrize(
    ("build", "load", "key", "value", "admitted"),
    [
        (_suite, load_suite, "format", 2, False),
        (_suite, load_suite, "draft", "3", False),
        (_suite, load_suite, "draft", "2019-09", True),
        (_suite, load_suite, "draft", "format", True),
        (_corpus, load_corpus, "format", 0, False),
        (_containment, load_containment, "format", "1", False),
        (_edits, load_edits, "format", 2, False),
    ],
)
def test_a_study_names_its_format_and_a_draft_its_tool_measures(build, load, key, value, admitted):
    study = build()
    study[key] = value
    if admitted:
        assert load(_text(study))[key] == value
    else:
        with pytest.raises(StudyError, match=f"at {key}:"):
            load(_text(study))


def test_a_containment_row_names_a_draft_the_containment_suite_has():
    # The containment suite has no draft 2019-09, so neither has its study.
    study = _containment()
    study["rows"][1]["draft"] = "2019-09"
    with pytest.raises(StudyError, match=re.escape("at rows[1].draft:")):
        load_containment(_text(study))


@pytest.mark.parametrize("field", ["schemas", "compiled", "refused", "crashed", "timed_out"])
def test_a_corpus_subset_whose_outcomes_do_not_add_up_to_its_schemas_is_refused(field):
    study = _corpus()
    study["subsets"][0][field] += 1
    with pytest.raises(StudyError, match=r"^corpus subset Github_easy contradicts itself$"):
        load_corpus(_text(study))


def test_a_corpus_subset_disagreeing_on_more_values_than_it_checks_is_refused():
    study = _corpus()
    study["subsets"][1]["disagreed"] = 1
    with pytest.raises(StudyError, match=r"^corpus subset Kubernetes contradicts itself$"):
        load_corpus(_text(study))


@pytest.mark.parametrize("change", ["count", "drop", "add"])
def test_the_refusals_by_reason_add_up_to_the_refused_schemas_of_every_subset(change):
    study = _corpus()
    if change == "count":
        study["refusals"][1]["schemas"] = 2
    elif change == "drop":
        del study["refusals"][0]
    else:
        study["refusals"].append({"reason": "the keyword $vocabulary", "schemas": 1})
    match = r"^the refusals by reason do not add up to the refused schemas$"
    with pytest.raises(StudyError, match=match):
        load_corpus(_text(study))


@pytest.mark.parametrize(
    "field", ["questions", "refused", "timed_out", "proven", "refuted", "undecided"]
)
def test_a_containment_row_whose_answers_do_not_add_up_to_its_questions_is_refused(field):
    study = _containment()
    study["rows"][0][field] += 1
    with pytest.raises(StudyError, match=r"^containment row 7/valid does not add up$"):
        load_containment(_text(study))


@pytest.mark.parametrize("field", ["proven_against", "refuted_against"])
def test_a_containment_row_with_more_answers_against_a_label_than_answers_is_refused(field):
    study = _containment()
    study["rows"][1][field] = 1
    with pytest.raises(StudyError, match=r"^containment row 4/nonvalid contradicts itself$"):
        load_containment(_text(study))


@pytest.mark.parametrize("field", ["questions", "proven", "refuted", "undecided"])
def test_an_edits_row_whose_answers_do_not_add_up_to_its_questions_is_refused(field):
    study = _edits()
    study["rows"][0][field] += 1
    with pytest.raises(StudyError, match=r"^edits row property added does not add up$"):
        load_edits(_text(study))


@pytest.mark.parametrize("row", [0, 1])
def test_an_edits_row_the_second_decides_alone_past_what_it_may_is_refused(row):
    # No more than valgebra leaves undecided, in the first, nor than the second decides.
    study = _edits()
    study["rows"][row]["second_alone"] += 1
    with pytest.raises(StudyError, match=r"^edits row .* contradicts itself$"):
        load_edits(_text(study))


def test_a_study_of_a_contradiction_is_refused():
    study = _edits()
    study["rows"][1]["contradicted"] = 1
    match = r"^edits row maximum raised holds an answer the second procedure contradicts$"
    with pytest.raises(StudyError, match=match):
        load_edits(_text(study))


@pytest.mark.parametrize(
    ("build", "load", "where", "value", "path"),
    [
        (_suite, load_suite, ("files", 0, "passed"), True, "files[0].passed"),
        (_corpus, load_corpus, ("subsets", 1, "values"), -1, "subsets[1].values"),
        (_containment, load_containment, ("rows", 0, "draft"), "2019-09", "rows[0].draft"),
        (_edits, load_edits, ("rows", 1, "second_alone"), None, "rows[1].second_alone"),
    ],
    ids=["suite", "corpus", "containment", "edits"],
)
def test_dumps_refuses_a_study_this_code_should_never_have_built(build, load, where, value, path):
    study = build()
    records, index, field = where
    study[records][index][field] = value
    with pytest.raises(StudyError, match=re.escape(f"at {path}:")) as excinfo:
        dumps(study, load)
    assert isinstance(excinfo.value.__cause__, ValidationError)


CONTRADICTIONS = [
    pytest.param(
        _corpus,
        load_corpus,
        ("subsets", 0, "compiled"),
        "corpus subset Github_easy contradicts itself",
        id="outcomes",
    ),
    pytest.param(
        _corpus,
        load_corpus,
        ("subsets", 1, "disagreed"),
        "corpus subset Kubernetes contradicts itself",
        id="disagreed",
    ),
    pytest.param(
        _containment,
        load_containment,
        ("rows", 0, "proven"),
        "containment row 7/valid does not add up",
        id="answers",
    ),
    pytest.param(
        _containment,
        load_containment,
        ("rows", 1, "refuted_against"),
        "containment row 4/nonvalid contradicts itself",
        id="against",
    ),
]


@pytest.mark.parametrize(("build", "load", "where", "message"), CONTRADICTIONS)
def test_dumps_refuses_a_study_whose_counts_contradict_each_other(build, load, where, message):
    # Each count is a count, so the shape holds; the rules between the fields refuse it, and
    # a study `--json` would write is one the next `--check` would refuse.
    study = build()
    records, index, field = where
    study[records][index][field] += 1
    with pytest.raises(StudyError, match=f"^{re.escape(message)}$"):
        dumps(study, load)
