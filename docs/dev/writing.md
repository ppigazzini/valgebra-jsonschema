# Technical writing

Three surfaces, one standard: state what is true, with the evidence, in as few words as
carry it.

## The standard

**Authoritative.** Write the fact, not the journey to it. "A fractional `multipleOf` compares in
exact rationals" — not "we tried binary floats and then realized".

**No history.** Not in pages, not in comments, not in commit messages. A text describes
what is, not what was or how it came to be known. Where a past defect is load-bearing,
state the property that prevents it: "a cell inside an `enum` is decided by checking each
listed value, so the spurious remainder valgebra cannot prove empty never reaches the
caller" — never "we saw a spurious cell and then discovered".

**No meta.** Do not describe the text, the process, or who did what. No "this section
covers", no "as mentioned above", no agent, tool or author names, no counts of how long
something went unnoticed.

**No marketing.** No "powerful", "robust", "seamless", "comprehensive", "state of the art".
A property either has a number or is not claimed.

**Lean.** Every sentence carries a fact, a number, or a consequence. Cut anything that
would survive being deleted.

**American English.** Every text here is American English: pages, comments, docstrings,
messages, names and commit messages. `-ize` and `-yze` (`serialize`, `analyze`), `-or` (`behavior`), `-er` (`center`), `-ense` (`license`,
`defense`), one `l` before a suffix (`modeled`, `labeled`), `toward` and `afterward`,
`while` and `among`, and a date month first (`Oct 29, 2026`) or as ISO 8601
(`2026-10-29`). A quotation, a published title and a third party's name keep the
spelling they were published with.

## The untracked surface

Maintainer notes — reports, analyses, plans — live in a working area `.gitignore` names, and
this standard does not govern them. **A tracked file never names that area, or a note in it**:
the area is not in the tree, so the reference dangles for every reader but its author. A page,
a comment and a commit message state the fact a note holds, with its evidence, where the fact
is needed, and a note is never the only place a fact of the tree lives.
`tools/check_markdown.py` sweeps every tracked file, prose and source alike, for the area's
name and for a report's.

## What a claim rests on

**The specification and the theory, never a package built on this one.** What a keyword means is
the draft's, cited by its section. What a set denotes, and what is decided of one, is valgebra's,
and [the theory page](theory.md) names each published result the compiler implements. A figure is
read on a schema or a corpus this tree's tools name.

No page, comment, docstring, test, changelog entry or commit message names a package built on this
one or a program using it, or takes its schemas, its needs or its figures as evidence. A gap or a
defect found through one is written as what it is here: the schema, the value or the pair of
schemas, the answer given, and the section or the result that states the right one. A reader can
check a schema against the specification, and cannot check what another package asked for.

A schema a user shares may stand here as an example or a test's data, as a robot's skills do. The
text says what the schema exercises, and never whose it is.

Three kinds of package are named. valgebra is the one this package reads into. A test oracle, as
the `jsonschema` package or `jsonschema-rs` is, judges an answer without going through the code
under test. A tool is compared with this one to say what this one answers.

`tools/check_markdown.py` refuses the names, `BUILT_ON` there, in every tracked file, and
`tests/test_commit_messages.py` in every unreleased message. Neither sees a claim that rests on
such a package and leaves its name out: that one is a reviewer's to refuse.

## Claims

A claim needs evidence in the same sentence or the next one.

- **Measured** — give the number and the command. 1071 of 1071 suite cases pass, from
  `tools/suite.py --check docs/studies/json-schema-test-suite.json`.
- **Inferred** — say so first, not in a trailing caveat. "The mechanism is X" and "X is
  consistent with the data" are different claims.
- **Untested** — say the gap and what would close it. A gap described as a gap is
  information; a gap left implicit is a defect.

Never write a comparative result from one seed without the words "seed N, one sample" in
the same sentence as the number.

## Numbers

Every published number needs a committed command. Prose is not a study: if a number cannot
be grepped out of a command's output, it is not a result.

Quote a rate with its denominator: 1071 of 1071 cases run, 327 skipped, not "100 %".

A study records counts; a ratio is computed where it is printed, to one decimal place of a
percentage. The counts are the record, and they compare exactly.

## Pages

Structure by what the reader is doing, not by how the code is organized.

The nav of `mkdocs.yml` is the one list of the site's pages and their order. A page's file is
named for its topic, never numbered, and no other page keeps a table of the pages: the sidebar
and `llms.txt` are the index. The manifest's sections repeat the nav in its order, which
`tools/check_markdown.py` holds, and `tests/test_docs.py` runs every `python` block it finds
under `docs/`, so a page added to the nav needs no other edit. A page that moves leaves an
entry under `redirects` in `mkdocs.yml`, so every address the site has served still answers.

State the limit of what a page covers. A page that silently omits a case reads as though
the case does not exist.

A link's text says what the page holds, as "reading an MCP tool" does for the MCP page, and
never the page's file name, which `tools/check_markdown.py` refuses as link text. Link with
relative paths, except in `README.md` and `CHANGELOG.md`. The README is also the package's
page on PyPI, which resolves no relative link, and the site includes the changelog from
outside `docs/`, so both link a published page by its address on the site,
`https://ppigazzini.github.io/valgebra-jsonschema/` and the page's name, and any other file by
the address of `main`, `https://github.com/ppigazzini/valgebra-jsonschema/blob/main/` and the
path. A GitHub address breaks when its file moves, and a site address leaves a redirect.
`tools/check_markdown.py` fails the build on a dead link of either kind, on an anchor no
heading of the page renders to, and on a relative link in the README. The site build checks the published pages again: `mkdocs.yml` raises each of
the builder's link and nav checks to a warning, which `--strict` fails on. It reports a link
from a published page into `docs/dev/` only as information, so that rule is the lint's.

### Markdown that GitHub renders

The renderer is strict and the failures are silent. `tools/check_markdown.py` catches these.

- Never split a token across the math boundary: write the whole symbol in one span, or
  plain text.
- No bare sub- or superscript spans.
- No spacing macros in inline `$...$`. They render literally.
- Keep a numeric range in one span. `$\sim10^4\text{ to }10^5$`, or plain text.
- Do not glue an opening `$` to a preceding `~` or `-`.
- When wrapping prose, never start a continuation line with `+ `, `- ` or `* `.
- No images, anywhere. A committed plot stops tracking the code that produced it and cannot
  be grepped against a study row.
- A diagram is a `mermaid` block instead: text the page carries, which the site and GitHub
  draw alike and grep reads. It shows which part reads or decides what, never a number, and
  each node names a function, a keyword or a set the text beside it states. No colors of its
  own: the site draws it in its palette, light or dark. Parse it with Mermaid 11, the version
  the site loads, before it lands; a block that does not parse is drawn as an error box.

## Code comments

**The default is no comment.** Code states what it does; a comment is for what the code
cannot state. Most lines need none.

Comment when the reason is not recoverable from the line:

- a value that looks arbitrary and is not
- an ordering that matters
- a library default being overridden
- an invariant a later edit would silently break
- a cheaper-looking alternative that is wrong

**Imperative mood.** "Keep the cell", not "This keeps the cell" or "Keeps the cell". Same
for docstring summaries, which `ruff` enforces.

Name the owner, the invariant and the failure:

```python
# Refuse the keyword. Skipping it would admit values the schema refuses, and every inclusion
# decided from the compiled set would be wrong.
```

That names the action, what breaks without it, and how far the damage reaches. `# keep it to be safe` carries none of it.

Do not restate the signature, narrate the obvious, or leave commented-out code.

Docstrings follow the numpy convention. A module docstring states what the module is
responsible for and what it must not do. A function docstring states the contract, not the
implementation.

## Citing a paper

**Cite a work by its key and the result by its place**: the surnames of its one or two
authors, or its first author's with `et al.`, the year, then the place in the work, as in
`(Attouche et al. 2024, §4.2)`. A place is `§` and a section number, or `Def.`, `Thm.`,
`Lem.`, `Prop.`, `Cor.`, `Ex.`, `Alg.` or `Fig.` and the number the copy cited prints, several
separated by commas. A specification is cited by its section where it is read, as `draft
2020-12, section 8.2` or `RFC 3339`; a key is for a paper.

**Every item implementing a published result cites it**, in its docstring, a module or a
function alike, at the clause the result supports and before its punctuation, and
[the theory page](theory.md) names the item under a claim: an `IMPLEMENTED-BY:` line for the
items, a `HELD-BY:` line for the tests that fail when the claim is false. The page's table of
works is the one place a cited work's identifier is written.

`tests/test_theory_ledger.py` holds the package and the page to each other: a citation with no
place, a key the table does not list or a row nothing cites, an `IMPLEMENTED-BY:` entry naming
no item or one citing none of its claim's works, a citing item no claim names, and a `HELD-BY:`
name that is no test all fail.

It holds the form over every tracked file of the kinds its `READ` names: a place outside a
citation, a statement spelled out, an `et al.` with no year after it and a label in brackets all
fail. A work named whole, as `(Geng et al. 2025, MIT)`, gives no place, and the table need not
list it. And it holds each place to the paper: the section or the statement cited is one the
paper's text prints at the opening of a line, so a wrong number fails. The papers are not
redistributed, so that half skips in a clone and in CI: run the ledger where the papers are,
before the push of a citation. No check reads whether the place says what the clause claims.

## Commit messages

A commit states what the change does and what it measures. Same standard as everything
else: fact, no history, no meta.

```
scope: what the change does

The defect, stated as a property of the code. What the change does about it. The
measurement. What remains open.
```

- **Subject**: lowercase after the scope, no trailing period, under 72 characters. Scope is
  the module touched — `schema`, `mcp`, `study`, `suite`, `sample`, `docs`, `tools`, `build`, `ci`
  — or `repo` for the whole tree.
- **Body**: wrapped at 88. Give the numbers.
- One logical change per commit. A subject needing "and" is two commits.
- No provenance: not who found it, not how, not what was tried first, not how long it stood.
- No references to uncommitted files, external trackers, or the tooling that produced the
  change.
- No package built on this one, as [what a claim rests on](#what-a-claim-rests-on) says: the
  message argues from the specification, the sets and the result.

A defect is described in the present tense as a property:

```
The compiler's walk recurses once per level of a document, so one nested a few hundred levels
down raises `RecursionError` with no keyword to name. A document past `MAX_NESTING` is refused
before the walk; `tests/test_schema.py` pins the refusal.
```

Not: "this was introduced by the previous fix", "found while investigating X", "had been
wrong for four milestones".

If a cause is not established, state what is established and what is open. Do not narrate
the search.

## What not to write

| avoid | write |
|---|---|
| "significantly faster" | "2.68x, 917.2 ms to 342.2 ms" |
| "should work correctly" | the test that shows it does |
| "we discovered that" | the fact |
| "this was broken for months" | the property that makes it correct |
| "obviously", "simply", "just" | nothing; delete |
| "comprehensive", "robust" | the coverage, as a number |
| "note that", "it is worth mentioning" | the note |
