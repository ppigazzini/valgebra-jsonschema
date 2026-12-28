"""Record what an ECMAScript engine answers for each pattern; the suite holds the compiler to it.

    uv run python tools/ecma.py --record tests/data/ecma-patterns.json
    uv run python tools/ecma.py --corpus

`pattern` is read as ECMA-262 defines it and written again in valgebra's dialect, so the
compiler's reading is checked against an engine of the language it reads. Node's `RegExp` is the
engine: ``--record`` asks it, for each pattern of the JSON-Schema-Test-Suite files the suite
vendors and each pattern of `WRITTEN`, whether it finds a match in each of a set of texts, and
writes the texts with the answers. `tests/test_ecma.py` holds the compiler to every answer, so
the suite needs no Node. ``--corpus`` asks the same of every pattern of the corpus
`tools/corpus.py` fetches and prints each pattern the two read differently; it needs Node and
the corpus, and is run by hand when the translation changes.

A pattern is asked of Node under the ``u`` flag, and one ``u`` refuses without flags: the
conformance page's ledger names the constructs read as Annex B reads them. Annex B reads a
pattern by UTF-16 code units where the compiler reads code points, so such a pattern is asked of
texts inside the Basic Multilingual Plane alone. A text holds no lone surrogate, which no
pattern matches here (the ledger again), nor a character either engine leaves unassigned, since
their Unicode tables are of different releases. V8 14.6 misses the match of a class ending an
unanchored pattern on a text's last character past that plane, `/[^a]$/u` on one emoji, which
ECMA-262 finds: a difference of that shape is V8's. And a text is at most 32 characters: V8
backtracks, and a pattern of nested counts takes it a minute on a text of 58.
"""

from __future__ import annotations

import argparse
import json
import random
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Annotated, Any

from valgebra import Regex, Validator

from valgebra_jsonschema.errors import Unsupported
from valgebra_jsonschema.patterns import _BINARY
from valgebra_jsonschema.sample import _from_pattern
from valgebra_jsonschema.schema import compile_schema

ROOT = Path(__file__).parent.parent
SUITES = ROOT / "tests" / "data"
#: The texts a pattern is asked of, at most, and the length of the longest.
TEXTS = 64
LONGEST = 32
#: The first code point past the Basic Multilingual Plane, which UTF-16 writes as two units.
ASTRAL = 0x10000

#: The binary properties whose characters the Unicode release Node reads moves by the dozen: 39
#: and 672 of those both releases assign. The ledger says which release a property is read by.
MOVED = frozenset({"Diacritic", "Dia", "Extended_Pictographic", "ExtPict"})

#: One pattern for each construct the compiler page says a `pattern` is written with: literals
#: and astral code points, classes and their ranges, the class escapes, `.`, the boundaries, the
#: property escapes, counts, groups and anchors, what Annex B reads as a character, the two
#: lookahead shapes read as sets, and constructs the compiler refuses.
WRITTEN = (
    "^abc$",
    "^\U0001f432$",
    "^\\u{1F432}$",
    "^\\uD83D\\uDC32$",
    "^\\x41\\u0042$",
    "^\\t\\n\\v\\f\\r$",
    "^\\cJ$",
    "^\\0$",
    "^[a-z]+$",
    "^[^a-z]+$",
    "^[\\d\\s]$",
    "^[\\w-]+$",
    "^[\\b]$",
    "^[^]$",
    "^[]$",
    "^[\\u{1F600}-\\u{1F64F}]$",
    "^[^\\u{1F600}]$",
    "^[^\\uD7FF\\uE000]$",
    "^[^\\u0000-\\uD7FF\\uE000-\\uFFFF]$",
    "^[^\\W\\d_]+$",
    "^[\\-\\]]$",
    "^\\d$",
    "^\\D$",
    "^\\w$",
    "^\\W$",
    "^\\s$",
    "^\\S$",
    "^.$",
    "^.+$",
    "a.c",
    "\\bfoo\\b",
    "\\Bfoo",
    "\\B|\u00e9",
    "^\\b$",
    "^\\p{L}$",
    "^\\p{Lu}+$",
    "^\\P{L}$",
    "^\\p{Script=Greek}+$",
    "^\\p{sc=Latin}$",
    "^\\p{General_Category=Nd}$",
    "^[\\p{L}\\p{N}]+$",
    "^[^\\p{L}]$",
    "^a{2}$",
    "^a{2,}$",
    "^a{2,3}$",
    "^(ab){1,2}$",
    "^a{0}$",
    "^a*?b$",
    "^a+?$",
    "^a??$",
    "^(a|bc)$",
    "^(?:a|b)+$",
    "^(?<name>a)b$",
    "a|^b",
    "(a)|b$",
    "^$",
    "$",
    "foo$",
    "\\:",
    "^a\\-b$",
    "^]$",
    "^}$",
    "^a{$",
    "^a{1$",
    "^a{,2}$",
    "^(?!a)\\w+$",
    "^(?=b)\\w+$",
    "^((?!ab).)*$",
    "^([A-Za-z_][A-Za-z0-9_]*(\\.[A-Za-z_][A-Za-z0-9_]*)*)*$",
    "(a)\\1",
    "(?<=a)b",
    "a(?=b)",
    "^(?i:a)$",
    "^\\p{CWKCF}$",
    "^\\P{Any}$",
    "^[^\\p{ASCII}]$",
    *(f"^\\p{{{name}}}+$" for name in sorted(_BINARY - MOVED)),
)

#: Characters each pattern is asked of alone, and spliced into each text drawn for it: digits and
#: letters of other scripts, the line terminators `.` refuses, the white space `\s` holds, the
#: first code point past the surrogates, a letter of two bytes between two word characters, an
#: astral code point, and the characters a case-blind reading would take for `K`, `s` and `i`.
PROBES = (
    "",
    "a",
    "A",
    "z",
    "0",
    "9",
    "_",
    "-",
    ".",
    "/",
    "\u0663",
    "\uff11",
    "\u00e9",
    "\u00df",
    "\u03b1",
    "\n",
    "\r",
    "\u2028",
    "\u2029",
    "\t",
    " ",
    "\u00a0",
    "\ufeff",
    "\u1680",
    "\u2003",
    "\u3000",
    "\u0085",
    "\ue000",
    "a\u00e9a",
    "\U0001f600",
    "\u212a",
    "\u017f",
    "\u0130",
    "x\n",
    "\ny",
)
SPLICED = ("\u0663", "\u00e9", "\n", "\u2028", "\u00a0", "\U0001f600", " ", "\ufeff")

#: Asks each pattern of its texts: the flags it compiled under, or null where it compiled under
#: none, and per text whether it finds a match, or null where the text holds a character this
#: engine's Unicode leaves unassigned.
NODE = r"""
const asked = JSON.parse(require("fs").readFileSync(0, "utf8"));
const unassigned = /\p{Cn}/u;
const answers = asked.map(([pattern, texts]) => {
  let re = null, flags = null;
  for (const f of ["u", ""]) {
    try { re = new RegExp(pattern, f); flags = f; break; } catch {}
  }
  return [flags, texts.map((t) => (re === null || unassigned.test(t) ? null : re.test(t)))];
});
const engine = `node ${process.version}, Unicode ${process.versions.unicode}`;
process.stdout.write(JSON.stringify({ engine, answers }));
"""

#: A text holding a character valgebra's engine leaves unassigned.
_UNASSIGNED = Validator(Annotated[str, Regex(r"(?s:.*)\p{Cn}(?s:.*)")])


def suite_patterns() -> list[str]:
    """Return every pattern the vendored suites name, as `pattern` or a `patternProperties` key."""
    found: set[str] = set()
    for path in sorted(SUITES.glob("json-schema-test-suite*/**/*.json")):
        found.update(patterns_in(json.loads(path.read_text(encoding="utf-8"))))
    return sorted(found)


def patterns_in(document: object) -> set[str]:
    """Return the patterns ``document`` names, at any depth."""
    found: set[str] = set()
    if isinstance(document, dict):
        for key, value in document.items():
            if key == "pattern" and isinstance(value, str):
                found.add(value)
            if key == "patternProperties" and isinstance(value, dict):
                found.update(value)
            found |= patterns_in(value)
    elif isinstance(document, list):
        for value in document:
            found |= patterns_in(value)
    return found


def texts_for(pattern: str) -> list[str]:
    """Return the texts ``pattern`` is asked of: probes, drawn matches and their edits."""
    texts = set(PROBES)
    for seed in range(6):
        drawn = _from_pattern(pattern, random.Random(seed))
        if drawn is None:
            continue
        texts.add(drawn)
        for probe in SPLICED:
            texts.update({drawn + probe, probe + drawn})
            if drawn:
                at = random.Random(seed).randrange(len(drawn))
                texts.add(drawn[:at] + probe + drawn[at + 1 :])
    for character in set(pattern):
        if character.isprintable():
            texts.update({character, character * 2})
    kept = sorted(t for t in texts if len(t) <= LONGEST and _readable(t))
    random.Random(pattern).shuffle(kept)
    return sorted(kept[:TEXTS])


def _readable(text: str) -> bool:
    """Whether ``text`` holds no lone surrogate and nothing valgebra leaves unassigned."""
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return not _UNASSIGNED.is_valid(text)


def ask_node(cases: list[tuple[str, list[str]]]) -> tuple[str, list[list[Any]]]:
    """Return the engine Node names and its answers for each pattern and its texts."""
    node = shutil.which("node")
    if node is None:
        msg = "no `node` on the PATH: the ECMAScript engine the answers are read from"
        raise SystemExit(msg)
    done = subprocess.run(  # noqa: S603 - Node on the PATH, with the script named here
        [node, "-e", NODE],
        input=json.dumps(cases),
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
    )
    read = json.loads(done.stdout)
    return read["engine"], read["answers"]


def asked(flags: str, text: str) -> bool:
    """Whether a pattern compiled under ``flags`` is held to Node's answer on ``text``.

    Without ``u`` Node reads code units, so a text past the Basic Multilingual Plane is left out.
    """
    return flags == "u" or all(ord(c) < ASTRAL for c in text)


def compiled(pattern: str) -> Validator[Any] | None:
    """Return the set ``pattern`` compiles to, or None where the compiler refuses it."""
    try:
        return compile_schema({"type": "string", "pattern": pattern})
    except Unsupported:
        return None


def entry(pattern: str, texts: list[str], flags: str | None, found: list[Any]) -> dict[str, Any]:
    """Return the record of one pattern: its texts and Node's answers, or that it is refused."""
    if compiled(pattern) is None:
        return {"pattern": pattern, "refused": True}
    if flags is None:
        msg = f"the compiler reads {pattern!r}, which Node refuses under every flag"
        raise SystemExit(msg)
    kept = [
        (text, answer)
        for text, answer in zip(texts, found, strict=True)
        if answer is not None and asked(flags, text)
    ]
    return {
        "pattern": pattern,
        "flags": flags,
        "texts": [text for text, _ in kept],
        "found": "".join("1" if answer else "0" for _, answer in kept),
    }


def record(path: Path) -> int:
    """Write the patterns' texts and Node's answers to ``path``."""
    patterns = sorted(set(suite_patterns()) | set(WRITTEN))
    cases = [(pattern, texts_for(pattern)) for pattern in patterns]
    engine, answers = ask_node(cases)
    entries = [
        entry(pattern, texts, flags, found)
        for (pattern, texts), (flags, found) in zip(cases, answers, strict=True)
    ]
    document = {"engine": engine, "patterns": entries}
    path.write_text(json.dumps(document, indent=1) + "\n", encoding="utf-8")
    asked = sum(len(e.get("texts", ())) for e in entries)
    refused = sum(1 for e in entries if e.get("refused"))
    print(f"{len(entries)} patterns, {refused} refused, {asked} texts, {engine}")
    return 0


def corpus() -> int:
    """Print every pattern of the corpus the compiler and Node read differently."""
    from corpus import CACHE  # noqa: PLC0415 - the corpus is fetched only for this mode

    patterns: set[str] = set()
    for path in sorted(CACHE.glob("*/*.json")):
        try:
            patterns |= patterns_in(json.loads(path.read_text(encoding="utf-8")))
        except (UnicodeDecodeError, json.JSONDecodeError):
            continue
    cases = [(pattern, texts_for(pattern)) for pattern in sorted(patterns)]
    _, answers = ask_node(cases)
    differ = 0
    for (pattern, texts), (flags, found) in zip(cases, answers, strict=True):
        schema = compiled(pattern)
        if schema is None or flags is None:
            continue
        wrong = [
            text
            for text, answer in zip(texts, found, strict=True)
            if answer is not None and asked(flags, text) and schema.is_valid(text) != answer
        ]
        if wrong:
            differ += 1
            print(f"{pattern!r} ({flags or 'no flags'}): {wrong[:5]!r}")
    print(f"{len(cases)} patterns, {differ} read differently")
    return 1 if differ else 0


def main(argv: list[str]) -> int:
    """Run the command line."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--record", type=Path, help="write the texts and Node's answers here")
    mode.add_argument("--corpus", action="store_true", help="compare over the corpus")
    args = parser.parse_args(argv)
    return corpus() if args.corpus else record(args.record)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
