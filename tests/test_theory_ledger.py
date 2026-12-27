"""The theory page, its table of works, the package and the papers, held to each other.

`docs/dev/theory.md` says which published result each item of the package rests on, so a
reader can check a step against a page of a paper rather than a recollection. That holds only
while every citation names its place, every claim names the items resting on it, and every
item citing a work is named under a claim citing that work. `docs/dev/writing.md` states the
rule; this holds it, over the comments and docstrings of `valgebra_jsonschema` and the page.

The form and the place are held over every tracked file of the kinds `READ` names. A place is
read in the text of the paper, which is not redistributed: a clone has none, and the tests
reading one skip there.

What no test can see is an item that implements a result and cites nothing: a reader decides
that a function is a theorem, and this holds the citation once written.
"""

from __future__ import annotations

import ast
import io
import re
import subprocess
import tokenize
from dataclasses import dataclass, field
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
PACKAGE = ROOT / "valgebra_jsonschema"
THEORY = ROOT / "docs" / "dev" / "theory.md"

#: A surname, as `Attouche` or `D'Antoni`.
NAME = r"[A-Z][\w'\u2019-]*[a-z]"
#: A citation key: two surnames, or one with `et al.`, and the year.
KEY = re.compile(rf"\b{NAME}(?: et al\.| and {NAME}) (?:19|20)[0-9]{{2}}\b")
#: One place in a work: a section, or a numbered statement of a form the writing rule lists.
ONE_PLACE = r"§[0-9]+(?:\.[0-9]+)*|(?:Def|Thm|Lem|Prop|Cor|Ex|Alg|Fig)\. [0-9]+(?:\.[0-9]+)*"
#: The places after a key: a comma, then one place or more, a comma between two.
PLACES = re.compile(rf", (?:{ONE_PLACE})(?:, (?:{ONE_PLACE}))*")
#: A line break inside prose, a comment or a docstring, with what continues it.
BREAK = re.compile(r"\s*\n\s*(?:#+:?\s*)?")
#: A row of the table of works: its key in the first cell.
ROW = re.compile(rf"^\| ({NAME}(?: et al\.| and {NAME})? (?:19|20)[0-9]{{2}}) \|", re.MULTILINE)
#: A claim's tag.
TAG = re.compile(r"\*\*\[(LOAD-BEARING|DEVIATION): ([a-z][a-z0-9-]*)\]\*\*")
CODE = re.compile(r"`[^`\n]*`")

#: The kinds of tracked file whose citations are read. Name a kind and never a path: a list of
#: paths misses the next page, whose citations then go unread with every test green.
READ = (".md", ".py", ".toml", ".yml")
#: This file, which writes the forms it refuses.
SELF = "tests/test_theory_ledger.py"
#: The file each work of the table is read in. No page names it, since no clone holds it.
PAPERS = {
    "Attouche et al. 2022": "JSS_Attouche2022_WitnessGenerationJSONSchema_PVLDB",
    "Attouche et al. 2024": "JSS_Attouche2024_ValidationModernJSONSchema_POPL",
    "Attouche et al. 2026": "JSS_Attouche2025_AnnotationEliminationModernJSONSchema",
    "Baazizi et al. 2023": "JSS_Baazizi2022_NegationClosureJSONSchema",
    "Habib et al. 2021": "JSS_Habib2021_DataCompatibilityBugsJSONSubschema_ISSTA",
    "Castagna and Duboc 2024": "SST_Castagna2024_GuardAnalysisElixir",
    "Frisch et al. 2008": "SST_Frisch2008_SemanticSubtyping_JACM",
    "Viotti and Mior 2025": "JSS_Viotti2025_Blaze_PVLDB",
}
#: The maintainer's notes, which hold the papers. The name is assembled from its pieces, since
#: `tools/check_markdown.py` refuses a tracked file that spells it.
NOTES = "__" + "DEV"
NO_PAPERS = "the papers are not redistributed, so a clone has none to read"

#: The word a paper prints a statement under, for each abbreviation a place takes.
STATEMENT = {
    "Def": "Definition",
    "Thm": "Theorem",
    "Lem": "Lemma",
    "Prop": "Proposition",
    "Cor": "Corollary",
    "Ex": "Example",
    "Alg": "Algorithm",
    "Fig": r"Fig(?:ure|\.)",
}
#: A citation as the rule writes it.
WHOLE = re.compile(rf"\({KEY.pattern}{PLACES.pattern}\)")
#: What a citation in another form leaves: a place outside one, a statement spelled out, an
#: `et al.` with no year after it, or a label in brackets. A section of an RFC is none.
STRAY = re.compile(
    rf"(?<!RFC [0-9]{{4}} )(?:{ONE_PLACE})"
    r"|§ [0-9]+"
    r"|\b(?:Definition|Theorem|Lemma|Proposition|Corollary|Algorithm|Figure) [0-9]+"
    r"|\bet al\b(?!\.`|\. (?:19|20)[0-9]{2}\b)"
    r"|\[[A-Z][A-Za-z]{0,3}\+?[0-9]{2}[a-z]?, [^\]]+\]"
)


def _located(text: str) -> list[tuple[str, tuple[str, ...]]]:
    flat = BREAK.sub(" ", text)
    found = []
    for match in KEY.finditer(flat):
        tail = PLACES.match(flat, match.end())
        found.append((match.group(), tuple(re.findall(ONE_PLACE, tail.group()) if tail else ())))
    return found


def _tracked() -> dict[str, str]:
    """Return the text of each file `READ` names, by its path, this one left out."""
    if not (ROOT / ".git").exists():
        pytest.skip("a source distribution carries no index to list the tree from")
    listed = subprocess.run(
        ["git", "ls-files", "-z"],  # noqa: S607
        cwd=ROOT,
        check=True,
        capture_output=True,
        encoding="utf-8",
    )
    paths = [name for name in listed.stdout.split("\0") if name.endswith(READ) and name != SELF]
    return {name: (ROOT / name).read_text("utf-8") for name in paths if (ROOT / name).is_file()}


def _strays(text: str) -> list[str]:
    """Return each citation in ``text``, rows of the table apart, that takes another form."""
    rest = WHOLE.sub("", BREAK.sub(" ", ROW.sub("", text)))
    found = [match.group() for match in STRAY.finditer(rest)]
    return found + [key for key in KEY.findall(rest) if key in PAPERS]


def _noted(*parts: str, root: Path = ROOT) -> Path | None:
    """Return a file or a folder of the notes, or None in a clone, which has no notes.

    Fail where the notes are here and hold no such file: read as a clone's, a paper moved or
    renamed would stand every test reading it down.
    """
    notes = root / NOTES
    if not notes.is_dir():
        return None
    note = notes.joinpath(*parts)
    assert note.exists(), f"the notes are here and hold no {'/'.join(parts)}"
    return note


def _prints(text: str, place: str) -> bool:
    """Return whether a paper's ``text`` prints the section or the statement ``place`` names.

    Both open a line, a heading by its number and a title, and a statement by its word and
    number and then a stop or its name in parentheses. A mention inside a sentence is neither.
    A numbered line of an algorithm opens as the heading of a whole section does, and is told
    by the code it holds.
    """
    if place.startswith("§"):
        number = place[1:]
        code = "" if "." in number else r"(?!.*(?::=|\(| : ))"
        return re.search(rf"(?m)^[ \t]*{re.escape(number)}\.?[ \t]+{code}[A-Z]", text) is not None
    form, number = place.split(". ")
    opening = rf"(?mi)^[ \t]*{STATEMENT[form]}[ \t]+{re.escape(number)}[ \t]*(?:[.:](?![0-9])|\(|$)"
    return re.search(opening, text) is not None


def _keys(text: str) -> set[str]:
    return set(KEY.findall(BREAK.sub(" ", text)))


def _prose(text: str) -> str:
    """Return the comments and docstrings of a source, one after another."""
    tree = ast.parse(text)
    parts = [
        doc
        for node in ast.walk(tree)
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
        and (doc := ast.get_docstring(node)) is not None
    ]
    parts += [
        token.string
        for token in tokenize.generate_tokens(io.StringIO(text).readline)
        if token.type == tokenize.COMMENT
    ]
    return "\n\n".join(parts)


def _items(module: str, text: str) -> dict[str, set[str]]:
    """Return each item of a module the page may name, with the works its docstring cites.

    An item is the module, as `schema.py`, or a class or a function in it, as
    `schema.py::Compiler._index`; a comment inside it, and in no item nested in it, is its own.
    """
    tree = ast.parse(text)
    found = {module: _keys(ast.get_docstring(tree) or "")}
    spans: list[tuple[int, int, str]] = []

    def walk(node: ast.AST, owner: str) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
                qualified = f"{owner}{child.name}"
                name = f"{module}::{qualified}"
                found[name] = _keys(ast.get_docstring(child) or "")
                spans.append((child.lineno, child.end_lineno or child.lineno, name))
                walk(child, f"{qualified}.")

    walk(tree, "")
    for token in tokenize.generate_tokens(io.StringIO(text).readline):
        if token.type == tokenize.COMMENT:
            line = token.start[0]
            owners = [name for start, end, name in spans if start <= line <= end]
            found[owners[-1] if owners else module] |= _keys(token.string)
    return found


@dataclass
class Claim:
    tag: str
    ident: str
    cites: set[str]
    implemented: list[str] = field(default_factory=list)
    held: list[str] = field(default_factory=list)


def _claims(page: str) -> list[Claim]:
    found: list[Claim] = []
    prose: list[str] = []
    for paragraph in re.split(r"\n\s*\n", page):
        text = paragraph.strip()
        label, colon, names = text.partition(": ")
        if text.startswith("#"):
            prose = []
        elif colon and label in ("IMPLEMENTED-BY", "HELD-BY") and found:
            listed = [name.strip() for name in names.split(",") if name.strip()]
            (found[-1].implemented if label == "IMPLEMENTED-BY" else found[-1].held).extend(listed)
        elif tag := TAG.search(text):
            body = CODE.sub("``", "\n".join([*prose, text]))
            found.append(Claim(tag[1], tag[2], _keys(body)))
            prose = []
        else:
            prose.append(text)
    return found


def _sources() -> dict[str, str]:
    return {path.name: path.read_text("utf-8") for path in sorted(PACKAGE.glob("*.py"))}


def _page() -> str:
    return THEORY.read_text("utf-8")


def _cited() -> dict[str, set[str]]:
    cited: dict[str, set[str]] = {}
    for module, text in _sources().items():
        cited.update(_items(module, text))
    return cited


def test_every_citation_names_its_place() -> None:
    texts = {module: _prose(text) for module, text in _sources().items()}
    # A row of the table names a work whole; a citation names a place in it.
    prose = "\n".join(line for line in _page().splitlines() if not line.startswith("|"))
    texts[THEORY.name] = CODE.sub("``", prose)
    bare = [
        f"{where}: {key}"
        for where, text in texts.items()
        for key, places in _located(text)
        if not places
    ]
    assert not bare, "a citation with no place in its work"
    assert any(_located(text) for text in texts.values()), "the ledger reads no citation"


def test_every_work_cited_is_a_row_and_every_row_is_cited() -> None:
    rows = set(ROW.findall(_page()))
    cited = set().union(*_cited().values(), *(claim.cites for claim in _claims(_page())))
    assert rows, "the table of works has no row"
    assert cited <= rows, f"cited and not in the table: {sorted(cited - rows)}"
    assert rows <= cited, f"in the table and cited nowhere: {sorted(rows - cited)}"
    assert rows == set(PAPERS), f"in one of the table and `PAPERS`: {sorted(rows ^ set(PAPERS))}"


def test_every_citation_in_the_tree_takes_the_one_form() -> None:
    texts = _tracked()
    assert "README.md" in texts, "the ledger reads no page"
    strays = [f"{name}: {found}" for name, text in texts.items() for found in _strays(text)]
    assert not strays, "a citation in a form `docs/dev/writing.md` does not list"
    unlisted = [
        f"{name}: {key}"
        for name, text in texts.items()
        for key, places in _located(text)
        if places and key not in PAPERS
    ]
    assert not unlisted, "a place in a work the table does not list"


def test_every_place_cited_is_one_its_paper_prints() -> None:
    folder = _noted("shelf", "text")
    if folder is None:
        pytest.skip(NO_PAPERS)
    papers = {key: (folder / f"{stem}.txt").read_text("utf-8") for key, stem in PAPERS.items()}
    cited = [
        (name, key, place)
        for name, text in _tracked().items()
        for key, places in _located(text)
        for place in places
    ]
    assert len(cited) >= 40, "the ledger reads too few places to hold the tree"
    wrong = [entry for entry in cited if not _prints(papers[entry[1]], entry[2])]
    assert not wrong, "a place its paper does not print"


def test_every_paper_cited_is_held_and_listed_in_the_notes() -> None:
    index, folder = _noted("REFERENCES.md"), _noted("shelf", "pdf")
    if index is None or folder is None:
        pytest.skip(NO_PAPERS)
    listed = set(re.findall(r"Shelf:\s+`(\w+)`", index.read_text("utf-8")))
    assert not set(PAPERS.values()) - listed, "a paper cited with no entry in the notes' index"
    assert not [stem for stem in PAPERS.values() if not (folder / f"{stem}.pdf").is_file()]


def test_every_claim_is_implemented_and_held_by_tests_that_exist() -> None:
    tests = {
        name
        for path in sorted((ROOT / "tests").glob("test_*.py"))
        for name in re.findall(
            r"^\s*(?:async )?def (test_\w+)", path.read_text("utf-8"), re.MULTILINE
        )
    }
    claims = _claims(_page())
    assert claims, "the page holds no claim"
    assert len({claim.ident for claim in claims}) == len(claims), "two claims share an id"
    for claim in claims:
        assert claim.implemented, f"[{claim.ident}] names no item"
        assert claim.held, f"[{claim.ident}] names no test"
        missing = [name for name in claim.held if name not in tests]
        assert not missing, f"[{claim.ident}] is held by no test named {missing}"


def test_every_item_named_cites_a_work_its_claim_cites() -> None:
    cited = _cited()
    for claim in _claims(_page()):
        for name in claim.implemented:
            assert name in cited, f"[{claim.ident}] names {name}, which is no item of the package"
            assert cited[name] & claim.cites, f"[{claim.ident}] names {name}, citing none of it"


def test_every_citing_item_is_named_under_a_claim_citing_its_works() -> None:
    claims = _claims(_page())
    for name, keys in _cited().items():
        naming = [claim for claim in claims if name in claim.implemented]
        assert not keys or naming, f"{name} cites {sorted(keys)}, and no claim names it"
        for key in keys:
            assert any(key in claim.cites for claim in naming), f"{name} cites {key} unclaimed"


def test_the_ledger_reads_a_place_a_key_and_an_item_as_written() -> None:
    text = "(Attouche et al.\n    2024, §4.2, §4.5), and (Pezoa et al. 2016)"
    assert _located(text) == [("Attouche et al. 2024", ("§4.2", "§4.5")), ("Pezoa et al. 2016", ())]
    source = (
        '"""A module (Pezoa et al. 2016, §3)."""\n\n\nclass C:\n'
        "    def f(self) -> None:\n        # a step (Attouche et al. 2024, §3.1)\n"
        "        return None\n"
    )
    items = _items("m.py", source)
    assert items["m.py"] == {"Pezoa et al. 2016"}
    assert items["m.py::C.f"] == {"Attouche et al. 2024"}
    assert items["m.py::C"] == set()


def test_the_ledger_reads_a_citation_a_comment_wraps() -> None:
    wrapped = [("Attouche et al. 2024", ("§4.2",))]
    assert _located("# a step (Attouche et al.\n# 2024, §4.2)") == wrapped
    assert _located("#: a table (Attouche et al.\n#: 2024, §4.2)") == wrapped


@pytest.mark.parametrize(
    "text",
    [
        "a set [FCB08, §4.1]",
        "a tag [Cas23, (12)]",
        "a claim (Attouche et al. 2024, Section 4.2)",
        "a claim (Attouche et al. 2024, §4.2, section 4.5)",
        "a claim (Attouche et al. 2024)",
        "a claim of Attouche et al. (POPL 2024, section 3)",
        "a claim (Geng et al., 2025)",
        "as Theorem 12 says",
        "as §4.2 says",
    ],
)
def test_a_citation_in_another_form_is_refused(text: str) -> None:
    assert _strays(text)


@pytest.mark.parametrize(
    "text",
    [
        "a claim (Attouche et al. 2024, §4.2, §4.5)",
        "a claim (Attouche et al.\n2022, Def. 8)",
        "JSON has no NaN (RFC 8259 §6)",
        "a suite (Geng et al. 2025, MIT)",
        "a first author's with `et al.`, the year",
        "| Attouche et al. 2024 | Validation of modern JSON Schema | the article | a DOI |",
    ],
)
def test_a_citation_in_the_one_form_and_a_work_named_whole_pass(text: str) -> None:
    assert not _strays(text)


PRINTED = """4 JSON SCHEMA VALIDATION
4.2 Terminal Assertions
6.3.1 Constraints and requirements. We say that an assertion S =
8 Solution := []
9 Prepare (E);
as Section 5.1 and Definition 9 say, and
Definition 8 (Characteristic pattern). Given
Definition 10 states the same, where
THEOREM 4.1. A type
Figure 3. The rules
Fig. 5. The rest
"""


@pytest.mark.parametrize(
    "place", ["§4", "§4.2", "§6.3.1", "Def. 8", "Thm. 4.1", "Fig. 3", "Fig. 5"]
)
def test_a_heading_and_a_statement_are_printed(place: str) -> None:
    assert _prints(PRINTED, place)


@pytest.mark.parametrize(
    "place",
    ["§2", "§8", "§9", "§4.1", "§5.1", "§6.3", "Def. 9", "Def. 10", "Def. 1", "Thm. 4", "Lem. 8"],
)
def test_a_mention_a_listing_and_a_longer_number_are_not(place: str) -> None:
    assert not _prints(PRINTED, place)


def test_a_paper_is_absent_in_a_clone_and_missed_where_the_notes_are(tmp_path: Path) -> None:
    assert _noted("shelf", root=tmp_path) is None
    (tmp_path / NOTES).mkdir()
    with pytest.raises(AssertionError, match="hold no shelf"):
        _noted("shelf", root=tmp_path)
