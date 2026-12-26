r"""Check Markdown against the rendering rules of `docs/dev/writing.md`, and for dead links.

GitHub's inline math renderer is strict and its failures are silent: the page
renders, wrongly. `$^{238}$U` becomes a dangling superscript, `\\!`
inside inline `$...$` prints as a literal `!`, and a range split across two spans
(`$10^4$`-`$10^5$`) renders the second span as source text.

Every tracked file, prose and source alike, is swept for a name of the untracked
working area or of a report in it: `.gitignore` names the area, so such a name
points every reader but its author at nothing. `.gitignore`, which declares the
area, and this file, which names it to refuse it, are exempt.

Every tracked file is swept as well for the name of a package built on this one,
`BUILT_ON`: a claim rests on the specification and the theory, which a reader can
check, and not on what such a package asked for. This file and its test, which
name them to refuse them, are exempt.

    uv run python tools/check_markdown.py            # every tracked file
    uv run python tools/check_markdown.py README.md  # specific files

The site rules valgebra's lint holds: a published page under `docs/` linking into `docs/dev/`,
which `mkdocs.yml` excludes, fails, since the link answers 404 on the site; and the `llmstxt`
sections of `mkdocs.yml` are held to its `nav` both ways and in its order, each line to its
page's `description:`. A link's text says what the page holds: text that is a page's file
name, `[mcp.md](mcp.md)`, fails anywhere in the tree. A link to the site names a page it
publishes, and an anchor that page's headings render to.

Exit status is 1 if anything is found, so it works as a pre-commit hook.

Inline code spans are stripped before the rendering rules match: a page that
documents these rules quotes the broken forms deliberately.
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

# Each rule is (pattern, description). Applied outside fenced blocks and outside
# inline code spans.
RULES: tuple[tuple[str, str], ...] = (
    (r"\$\{?\^", "bare superscript span -- write the whole symbol in one span"),
    (r"\$\{?_", "bare subscript span -- write the whole symbol in one span"),
    (r"\}\$[A-Za-z]", "math span glued to a following letter (split token)"),
    (r"[A-Za-z]\$\{?[A-Za-z^_]", "letter glued to an opening math span"),
    (r"\\text\{[^}]*\\[_^]", r"escaped \_ or \^ inside \text{} -- use n_{\mathrm{in}}"),
    (r"[~\-\u2013]\$", "opening $ glued to a preceding ~, - or en dash"),
    (r"\$[^$\n]*\\[!,;][^$\n]*\$", r"spacing macro (\! \, \;) in inline math"),
)

FENCE = re.compile(r"^\s*(```|~~~)")
LINK = re.compile(r"\[[^\]]*\]\(([^)#\s]+)(?:#[^)\s]*)?\)")
ROOT = Path(__file__).resolve().parent.parent
# The README is also the package's page on PyPI, which resolves no relative link: it links a
# published page by its address on the site, and any other file by the address of `main`. Each
# address names a page the site publishes, or a path the tree holds.
README = ROOT / "README.md"
TREE = re.compile(r"https://github\.com/ppigazzini/valgebra-jsonschema/(?:blob|tree)/main/(.+)")
SITE = "https://ppigazzini.github.io/valgebra-jsonschema/"
SITE_LINK = re.compile(re.escape(SITE) + r"([^)#\s]*)(?:#([^)\s]*))?\)")
#: What the site's build writes, which no page in the tree stands for.
SITE_GENERATED = frozenset({"llms.txt", "llms-full.txt"})
HEADING = re.compile(r"^#{1,6} (.+?) *#*$")
# The untracked working area, a report in it, and an entry of one. Each is named in prose, with no
# path to match, so its name is held directly.
INTERNAL = re.compile(r"__DEV|REPORT-[0-9]+|\bVJ-[0-9]+\b")
# The files that name the area to declare it or to refuse it.
DECLARES_INTERNAL = frozenset({ROOT / ".gitignore", ROOT / "tools" / "check_markdown.py"})

# A package built on this one, or on valgebra beside it, and the word for whoever wrote one.
BUILT_ON = re.compile(r"\bvalgebra[-_](?:planning|vtjson)\b|\badopters?\b", re.IGNORECASE)
# The files that name such a package to refuse it.
DECLARES_BUILT_ON = frozenset(
    {ROOT / "tools" / "check_markdown.py", ROOT / "tests" / "test_check_markdown.py"}
)


def strip_code_spans(line: str) -> str:
    """Blank out inline code spans, by the CommonMark backtick-run rule.

    A run of N backticks opens a span and the next run of *exactly* N closes it.
    A regex cannot express that, and a greedy match splits an inline
    ``` ```math ``` span in the middle, exposing an unrelated ``$`` further along
    the line as unbalanced.
    """
    out: list[str] = []
    i = 0
    while i < len(line):
        if line[i] != "`":
            out.append(line[i])
            i += 1
            continue
        n = 0
        while i + n < len(line) and line[i + n] == "`":
            n += 1
        j = i + n
        while j < len(line):
            if line[j] != "`":
                j += 1
                continue
            m = 0
            while j + m < len(line) and line[j + m] == "`":
                m += 1
            if m == n:
                break
            j += m
        if j >= len(line):  # unclosed run: leave the rest as prose
            out.append(line[i:])
            break
        out.append("``")
        i = j + n
    return "".join(out)


def tracked() -> list[Path]:
    """Return every file git knows about."""
    out = subprocess.run(
        ["git", "ls-files"],  # noqa: S607
        capture_output=True,
        text=True,
        encoding="locale",
        check=True,
    )
    return [Path(line) for line in out.stdout.splitlines() if line]


def internal_references(path: Path) -> list[str]:
    """Return one message per name of the untracked working area, or of a report in it."""
    if path.resolve() in DECLARES_INTERNAL:
        return []
    text = path.read_bytes().decode("utf-8", errors="replace")
    return [
        f"{path}:{n}: names {match[0]}, which is untracked: the reference dangles for every "
        "reader but its author, so the sentence states the fact itself"
        for n, line in enumerate(text.splitlines(), 1)
        for match in INTERNAL.finditer(line)
    ]


def built_on_problems(line: str) -> list[str]:
    """Return one message per name of a package built on this one."""
    return [
        f"names {name}, a package built on this one: state the schema, and the section or the "
        "result that settles it"
        for name in BUILT_ON.findall(line)
    ]


def built_on_references(path: Path) -> list[str]:
    """Return one message per name in ``path`` of a package built on this one."""
    if path.resolve() in DECLARES_BUILT_ON:
        return []
    text = path.read_bytes().decode("utf-8", errors="replace")
    return [
        f"{path}:{n}: {why}"
        for n, line in enumerate(text.splitlines(), 1)
        for why in built_on_problems(line)
    ]


#: A link whose text is a file name or a path to a Markdown page, as `[mcp.md](mcp.md)`.
FILE_NAMED = re.compile(r"\[`?([\w./-]+\.md)`?\]\(")


def link_text_problems(line: str) -> list[str]:
    """Return one message per link whose text is a page's file name rather than its topic."""
    return [
        f"link text names a file; say what the page holds -> [{name}]"
        for name in FILE_NAMED.findall(line)
    ]


def _slug(heading: str) -> str:
    """Give the anchor MkDocs renders a heading to, as Python-Markdown's `toc` slugifies it."""
    text = re.sub(r"[^\w\s-]", "", heading).strip().lower()
    return re.sub(r"[-\s]+", "-", text)


def _anchors(page: Path) -> set[str]:
    """Return the anchors of the headings of ``page``, outside its code blocks."""
    anchors, in_fence = set(), False
    for line in page.read_text(encoding="utf-8").splitlines():
        if FENCE.match(line):
            in_fence = not in_fence
        elif not in_fence and (match := HEADING.match(line)):
            anchors.add(_slug(match[1]))
    return anchors


def site_link_problems(line: str) -> list[str]:
    """Return one message per link to the site naming no page it publishes, or no anchor of it."""
    problems: list[str] = []
    for address, anchor in SITE_LINK.findall(line):
        name = address.rstrip("/")
        if name in SITE_GENERATED:
            continue
        page = ROOT / "docs" / f"{name or 'index'}.md"
        if not page.is_file() or not _on_the_site(page):
            problems.append(f"dead link -> {SITE}{address}")
        elif anchor and anchor not in _anchors(page):
            problems.append(f"dead anchor -> {SITE}{address}#{anchor}")
    return problems


def link_problems(path: Path, line: str) -> list[str]:
    """Return one message per dead link on ``line``, and per relative one in the README."""
    problems: list[str] = []
    for target in LINK.findall(line):
        if target.startswith(("http://", "https://", "mailto:")):
            own = TREE.match(target)
            if own and not (ROOT / own[1]).exists():
                problems.append(f"dead link -> {target}")
        elif path.resolve() == README:
            problems.append(f"relative link in the README, which PyPI cannot follow -> {target}")
        elif not (path.parent / target).exists():
            problems.append(f"dead link -> {target}")
        elif _on_the_site(path) and _unpublished(path.parent / target):
            problems.append(
                f"link leaves the site, where docs/dev/ is not published; link the page by its"
                f" GitHub address -> {target}"
            )
    return problems


def _parts(path: Path) -> tuple[str, ...]:
    try:
        return path.resolve().relative_to(ROOT).parts
    except ValueError:
        return ()


def _on_the_site(path: Path) -> bool:
    """Answer whether mkdocs renders the page: under `docs/`, outside `docs/dev/`."""
    parts = _parts(path)
    return len(parts) > 1 and parts[0] == "docs" and parts[1] != "dev"


def _unpublished(path: Path) -> bool:
    """Answer whether the page is in the developer set `mkdocs.yml` excludes."""
    return _parts(path)[:2] == ("docs", "dev")


DESCRIPTION = re.compile(r"^description: (.+)$", re.MULTILINE)


def manifest_problems(config: str, pages: Path) -> list[str]:
    """Hold the llms.txt manifest of ``config`` to its nav, in its order, and to each description.

    `mkdocs.yml` names every user page twice: in `nav`, which builds the site, and in the
    `llmstxt` sections, which build `/llms.txt` for a reader that is not a browser. A page added
    to one alone is missing from the half no person opens; a summary is a copy of the page's
    `description:`, and a copy that moves apart describes a page the site no longer has. The
    manifest lists the pages in the nav's order, so the two lists are one list written twice.
    """
    head, marker, tail = config.partition("  - llmstxt:")
    if not marker:
        return ["mkdocs.yml: no llmstxt plugin"]
    order = re.findall(r"^ +- [^:\n]+: ([A-Za-z0-9-]+\.md)$", head, re.MULTILINE)
    nav = set(order)
    lines = dict(re.findall(r"^ +- ([A-Za-z0-9-]+\.md): (.+)$", tail, re.MULTILINE))
    if not nav or not lines:
        return ["mkdocs.yml: the nav or the llms.txt manifest reads as empty"]
    problems = [
        f"mkdocs.yml: {page} is in the {here} but not the {there}"
        for named, here, there in (
            (nav - lines.keys(), "nav", "llms.txt manifest"),
            (lines.keys() - nav, "llms.txt manifest", "nav"),
        )
        for page in sorted(named)
    ]
    if not problems and order != list(lines):
        problems.append("mkdocs.yml: the llms.txt manifest lists the pages in another order")
    for page, summary in sorted(lines.items()):
        source = pages / page
        described = (
            DESCRIPTION.search(source.read_text(encoding="utf-8")) if source.exists() else None
        )
        if described is None or described.group(1).strip() != summary.strip():
            problems.append(f"mkdocs.yml: the llms.txt line for {page} is not its description")
    return problems


def check(path: Path) -> list[str]:
    """Return one message per problem found in ``path``."""
    problems: list[str] = []
    in_fence = False
    for n, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if FENCE.match(raw):
            in_fence = not in_fence
            continue

        problems.extend(f"{path}:{n}: {why}" for why in link_problems(path, raw))
        problems.extend(f"{path}:{n}: {why}" for why in site_link_problems(raw))

        if in_fence:
            continue
        problems.extend(f"{path}:{n}: {why}" for why in link_text_problems(raw))
        line = strip_code_spans(raw)
        if line.count("$") % 2:
            problems.append(f"{path}:{n}: odd number of $ -- the whole line stops rendering")
        for pattern, why in RULES:
            if re.search(pattern, line):
                problems.append(f"{path}:{n}: {why}\n    {raw.strip()[:100]}")
    return problems


def main(argv: list[str]) -> int:
    """Scan the named files, or every tracked file: the rendering rules read its pages."""
    files = [Path(a) for a in argv] if argv else tracked()
    files = [p for p in files if p.exists()]
    pages = [p for p in files if p.suffix == ".md"]
    problems = [msg for p in pages for msg in check(p)]
    problems += [msg for p in files for msg in internal_references(p) + built_on_references(p)]
    if not argv:
        problems += manifest_problems((ROOT / "mkdocs.yml").read_text("utf-8"), ROOT / "docs")
    for msg in problems:
        print(msg)
    print(f"\n{len(problems)} problem(s) in {len(files)} file(s), {len(pages)} of them pages")
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
