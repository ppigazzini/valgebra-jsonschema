"""The pages quote the counts the study files hold, and their examples run as written."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


def _page(name):
    """Return a page with every run of whitespace one space: wrapping is not content."""
    return " ".join((ROOT / name).read_text(encoding="utf-8").split())


def _study(name):
    return json.loads((ROOT / "docs" / "studies" / name).read_text(encoding="utf-8"))


def _suite(name):
    files = _study(name)["files"]
    return {k: sum(f[k] for f in files) for k in ("passed", "failed", "skipped", "opaque")}


def test_the_pages_quote_the_draft_2020_12_totals():
    t = _suite("json-schema-test-suite.json")
    run = t["passed"] + t["failed"]
    assert f"{t['passed']} of the {run} cases it runs" in _page("README.md")
    assert f"{t['passed']} of the {run} cases run pass" in _page("docs/results.md")
    assert (
        f"{run} cases run, {t['passed']} passed, {t['failed']} failed; {t['skipped']} skipped"
    ) in _page("docs/compiler.md")
    assert f"{t['opaque']} of the run cases" in _page("docs/compiler.md")


@pytest.mark.parametrize("draft", ["2019-09", "7", "6", "4"])
def test_the_pages_quote_the_older_drafts_totals(draft):
    t = _suite(f"json-schema-test-suite-draft{draft}.json")
    run = t["passed"] + t["failed"]
    name = "draft 2019-09" if draft == "2019-09" else f"draft-0{draft}"
    assert f"{name}, {t['passed']} of {run}" in _page("README.md")
    assert f"{t['passed']} of the {run} cases run pass" in _page("docs/results.md")
    assert (
        f"{run} cases run, {t['passed']} passed, {t['failed']} failed; {t['skipped']} skipped"
    ) in _page("docs/compiler.md")


def test_the_pages_quote_the_corpus_totals():
    rows = _study("jsonschemabench.json")["subsets"]
    total = {k: sum(r[k] for r in rows) for k in ("schemas", "compiled", "values", "disagreed")}
    assert sum(r["crashed"] + r["timed_out"] for r in rows) == 0
    readme, page = _page("README.md"), _page("docs/results.md")
    assert f"{total['schemas']} schemas" in readme
    assert f"{total['compiled']} compile, none crashes" in readme
    assert f"{total['disagreed']} of {total['values']} values" in readme
    assert f"{total['compiled']} of the {total['schemas']} schemas compile, none crashes" in page
    assert f"on {total['disagreed']} of the {total['values']} values" in page


#: The categories of the containment suite where the results page names a label the
#: specification refutes in the proof's direction, each kind with its witness in
#: `TestContainmentLabels`. A proof against a label anywhere else is a defect.
PROVEN_AGAINST_A_WRONG_LABEL = frozenset({"nonvalid"})


def test_the_pages_quote_the_containment_totals():
    rows = _study("containment.json")["rows"]
    keys = ("questions", "refused", "proven", "refuted", "undecided")
    keys += ("proven_against", "refuted_against")
    page, readme = _page("docs/results.md"), _page("README.md")
    for draft in ("2020-12", "7", "6", "4"):
        total = [sum(r[k] for r in rows if r["draft"] == draft) for k in keys]
        assert f"| {draft} | " + " | ".join(map(str, total)) + " |" in page
    grand = {k: sum(r[k] for r in rows) for k in keys}
    proven, against = grand["proven"], grand["proven_against"]
    assert f"{proven} proofs of the {grand['questions']} questions, {against} against" in page
    assert f"{grand['questions']} labeled questions" in readme
    assert f"{proven} proven, {against} against a label" in readme
    assert f"each of the {grand['refuted_against']} refutations against a label" in readme


def test_the_page_quotes_the_edits_study():
    study, page = _study("edits.json"), _page("docs/results.md")
    keys = ("questions", "proven", "refuted", "undecided")
    keys += ("second_decided", "second_alone", "contradicted")
    for row in study["rows"]:
        assert f"| {row['edit']} | " + " | ".join(str(row[k]) for k in keys) + " |" in page
    total = [sum(row[k] for row in study["rows"]) for k in keys]
    assert "| all | " + " | ".join(map(str, total)) + " |" in page
    assert "the `{}` package {}".format(*study["second"].split()) in page


def test_a_proof_against_a_label_is_in_a_category_the_page_names():
    rows = _study("containment.json")["rows"]
    proven = {r["category"] for r in rows if r["proven_against"]}
    assert proven <= PROVEN_AGAINST_A_WRONG_LABEL


#: Every `python` block of the README, the changelog and each page under `docs/`, found rather
#: than listed, so a page added anywhere has its examples run with no edit here.
EXAMPLES = [
    (page.relative_to(ROOT).as_posix(), block)
    for page in [ROOT / "README.md", ROOT / "CHANGELOG.md", *sorted((ROOT / "docs").rglob("*.md"))]
    for block in re.findall(
        r"^```python\n(.*?)^```$", page.read_text(encoding="utf-8"), re.MULTILINE | re.DOTALL
    )
]


def test_the_examples_are_found():
    assert len({page for page, _ in EXAMPLES}) >= 3, EXAMPLES


@pytest.mark.parametrize(("page", "block"), EXAMPLES, ids=[page for page, _ in EXAMPLES])
def test_the_examples_run_as_written(page, block):
    exec(compile(block, page, "exec"), {})  # noqa: S102 - the page's own examples
