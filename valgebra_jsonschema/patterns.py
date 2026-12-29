r"""Read ECMA-262 patterns as the strings they find a match in, in valgebra's regex dialect.

JSON Schema's ``pattern`` and ``patternProperties`` hold ECMA-262 regular expressions, which
``test`` reads unanchored, where valgebra's ``Regex`` matches the whole string. `search` returns
the strings a pattern finds a match in, ``(?s:.*)(?:p)(?s:.*)``, or ``p`` alone between its anchors
(`_found`), after `ecma` reads ``p`` by ECMA-262's grammar under the ``u`` flag and writes it back
with nothing valgebra's engine reads otherwise. Two shapes of lookahead, which the engine holds
none of, are read as the sets they denote. `words` writes the pattern that matches a list of
strings and no other, and `first` reads the string that comes first among those a pattern finds a
match in.

The module reads the pattern language and nothing else: it knows no keyword, and the compiler
reaches it through those three and `in_order` alone. A construct it cannot read with ECMA-262's
meaning raises `Unsupported`, since one read in another dialect's sense would admit strings the
schema refuses.
"""

from __future__ import annotations

import functools
import itertools
import math
import re
from collections.abc import Iterable, Mapping
from typing import Annotated, Any, TypeAlias

from valgebra_jsonschema._valgebra import Regex, Validator, complement, intersection
from valgebra_jsonschema.errors import Unsupported

#: ECMA-262's ``\d``, ``\w`` and ``\s`` as code point ranges: ASCII digits, ASCII word
#: characters, and ``WhiteSpace`` with ``LineTerminator``. Unicode's White_Space, which
#: valgebra's engine reads ``\s`` as, adds U+0085 and lacks U+FEFF.
_SHORTHANDS: Mapping[str, tuple[tuple[int, int], ...]] = {
    "d": ((0x30, 0x39),),
    "w": ((0x30, 0x39), (0x41, 0x5A), (0x5F, 0x5F), (0x61, 0x7A)),
    "s": (
        (0x09, 0x0D),
        (0x20, 0x20),
        (0xA0, 0xA0),
        (0x1680, 0x1680),
        (0x2000, 0x200A),
        (0x2028, 0x2029),
        (0x202F, 0x202F),
        (0x205F, 0x205F),
        (0x3000, 0x3000),
        (0xFEFF, 0xFEFF),
    ),
}
#: The last code point, and the scalar values: the code points a string valgebra's engine
#: reads can hold.
_LAST = 0x10FFFF
_SCALARS = ((0, 0xD7FF), (0xE000, _LAST))
#: UTF-16's lead and trail surrogates, which ``\uHHHH\uHHHH`` pairs into one code point.
_LEADS, _TRAILS = range(0xD800, 0xDC00), range(0xDC00, 0xE000)
#: ECMA-262's ``.``: every code point but its four line terminators.
_DOT = r"[^\x{A}\x{D}\x{2028}\x{2029}]"
#: The control escapes; inside a class ``\b`` is a backspace and ``\-`` a hyphen too.
#: The control escapes, and `\b`, a backspace where `_code` reads it: in a class, since outside
#: one `_token` reads it first, as a word boundary.
_CONTROL = {"f": 0x0C, "n": 0x0A, "r": 0x0D, "t": 0x09, "v": 0x0B, "b": 0x08}
#: What an escape makes literal under the ``u`` flag: ``SyntaxCharacter`` and ``/``.
_SYNTAX = frozenset("^$\\.*+?()[]{}|/")
#: The General_Category values ECMA-262 names, short, long and alias, which valgebra's
#: engine reads alike.
_CATEGORIES = frozenset(
    {
        *("L", "Lu", "Ll", "Lt", "LC", "Lm", "Lo", "M", "Mn", "Mc", "Me", "N", "Nd", "Nl"),
        *("No", "P", "Pc", "Pd", "Ps", "Pe", "Pi", "Pf", "Po", "S", "Sm", "Sc", "Sk", "So"),
        *("Z", "Zs", "Zl", "Zp", "C", "Cc", "Cf", "Cs", "Co", "Cn", "Letter", "Cased_Letter"),
        *("Uppercase_Letter", "Lowercase_Letter", "Titlecase_Letter", "Modifier_Letter"),
        *("Other_Letter", "Mark", "Nonspacing_Mark", "Spacing_Mark", "Enclosing_Mark"),
        *("Number", "Decimal_Number", "Letter_Number", "Other_Number", "Punctuation"),
        *("Connector_Punctuation", "Dash_Punctuation", "Open_Punctuation"),
        *("Close_Punctuation", "Initial_Punctuation", "Final_Punctuation"),
        *("Other_Punctuation", "Symbol", "Math_Symbol", "Currency_Symbol", "Modifier_Symbol"),
        *("Other_Symbol", "Separator", "Space_Separator", "Line_Separator"),
        *("Paragraph_Separator", "Other", "Control", "Format", "Surrogate", "Private_Use"),
        *("Unassigned", "digit", "punct", "cntrl", "Combining_Mark"),
    }
)
#: The binary properties ECMA-262 names, long and alias, but the one valgebra's engine lacks. The
#: engine matches a name loosely, so a name is looked up here first, and a Script value is read
#: behind ``sc=`` or ``scx=`` alone.
_BINARY = frozenset(
    {
        *("ASCII", "ASCII_Hex_Digit", "AHex", "Alphabetic", "Alpha", "Any", "Assigned"),
        *("Bidi_Control", "Bidi_C", "Bidi_Mirrored", "Bidi_M", "Case_Ignorable", "CI", "Cased"),
        *("Changes_When_Casefolded", "CWCF", "Changes_When_Casemapped", "CWCM"),
        *("Changes_When_Lowercased", "CWL", "Changes_When_Titlecased", "CWT"),
        *("Changes_When_Uppercased", "CWU", "Dash", "Default_Ignorable_Code_Point", "DI"),
        *("Deprecated", "Dep", "Diacritic", "Dia", "Emoji", "Emoji_Component", "EComp"),
        *("Emoji_Modifier", "EMod", "Emoji_Modifier_Base", "EBase", "Emoji_Presentation"),
        *("EPres", "Extended_Pictographic", "ExtPict", "Extender", "Ext", "Grapheme_Base"),
        *("Gr_Base", "Grapheme_Extend", "Gr_Ext", "Hex_Digit", "Hex", "IDS_Binary_Operator"),
        *("IDSB", "IDS_Trinary_Operator", "IDST", "ID_Continue", "IDC", "ID_Start", "IDS"),
        *("Ideographic", "Ideo", "Join_Control", "Join_C", "Logical_Order_Exception", "LOE"),
        *("Lowercase", "Lower", "Math", "Noncharacter_Code_Point", "NChar", "Pattern_Syntax"),
        *("Pat_Syn", "Pattern_White_Space", "Pat_WS", "Quotation_Mark", "QMark", "Radical"),
        *("Regional_Indicator", "RI", "Sentence_Terminal", "STerm", "Soft_Dotted", "SD"),
        *("Terminal_Punctuation", "Term", "Unified_Ideograph", "UIdeo", "Uppercase", "Upper"),
        *("Variation_Selector", "VS", "White_Space", "space", "XID_Continue", "XIDC"),
        *("XID_Start", "XIDS"),
    }
)
#: The binary property ECMA-262 names and valgebra's engine lacks.
_UNREAD = frozenset({"Changes_When_NFKC_Casefolded", "CWKCF"})
_SCRIPT = r"(?:Script|sc|Script_Extensions|scx)=[A-Z][a-z]+(?:_[A-Z][a-z]+)*"
_HEX = frozenset("0123456789abcdefABCDEF")
_QUANTIFIER = re.compile(r"\{([0-9]+)(,([0-9]*))?\}")
_GROUP = re.compile(r"\(\?(?::|=|!|<=|<!|<[A-Za-z_$][A-Za-z0-9_$]*>)")
#: A group that sets flags for what it holds, or clears them: ``(?i:``, ``(?s-m:``.
_FLAGGED = r"\(\?([ims]*)(?:-([ims]*))?:"


@functools.cache
def expression(text: str) -> re.Pattern[str]:
    """Return the expression ``text`` writes, compiled once, where the first is needed."""
    return re.compile(text)


#: What a schema writes for each text valgebra is given, by the text: a pattern, or the strings a
#: ``const`` or an ``enum`` lists.
Written: TypeAlias = dict[str, set[str | tuple[str, ...]]]

#: A pattern atom: a code point, a set of code point ranges, or a property escape.
_Atom: TypeAlias = int | tuple[tuple[int, int], ...] | str


def _refuse(pattern: str, what: str) -> Unsupported:
    return Unsupported(f"pattern {pattern!r} holds {what}, which ECMA-262 refuses under `u`")


def _unread(pattern: str, what: str) -> Unsupported:
    """Return the refusal of a construct ECMA-262 reads and this module does not."""
    return Unsupported(f"pattern {pattern!r} holds {what}, which this package does not read")


def _point(cp: int) -> str:
    return f"\\x{{{cp:X}}}"


def _ranges(ranges: tuple[tuple[int, int], ...]) -> str:
    return "".join(_point(a) if a == b else f"{_point(a)}-{_point(b)}" for a, b in ranges)


def _complement(ranges: tuple[tuple[int, int], ...]) -> tuple[tuple[int, int], ...]:
    """Return the scalar values outside ``ranges``, which are sorted and disjoint."""
    out: list[tuple[int, int]] = []
    for low, high in _SCALARS:
        at = low
        for a, b in ranges:
            if b < at or a > high:
                continue
            if a > at:
                out.append((at, a - 1))
            at = max(at, b + 1)
        if at <= high:
            out.append((at, high))
    return tuple(out)


def _hex(pattern: str, at: int, digits: int) -> int | None:
    text = pattern[at : at + digits]
    return int(text, 16) if len(text) == digits and set(text) <= _HEX else None


def _unicode_escape(pattern: str, i: int) -> tuple[int, int]:
    r"""Read ``\uHHHH``, a surrogate pair of two, or ``\u{H...}`` at ``i``."""
    if pattern.startswith("{", i + 2):
        close = pattern.find("}", i + 3)
        text = pattern[i + 3 : close] if close > 0 else ""
        if not text or not set(text) <= _HEX or int(text, 16) > _LAST:
            raise _refuse(pattern, r"a malformed \u{...} escape")
        return int(text, 16), close + 1
    lead = _hex(pattern, i + 2, 4)
    if lead is None:
        raise _refuse(pattern, r"a \u escape without four hex digits")
    trail = _hex(pattern, i + 8, 4) if pattern.startswith("\\u", i + 6) else None
    if lead in _LEADS and trail is not None and trail in _TRAILS:
        return 0x10000 + ((lead - _LEADS.start) << 10) + (trail - _TRAILS.start), i + 12
    return lead, i + 6


#: A property escape's letter, its braces and the name between them, read past the backslash.
_PROPERTY_NAME = re.compile(r"[pP]\{([^}]*)\}")


def _property(pattern: str, i: int) -> tuple[str, int]:
    r"""Read ``\p{...}`` or ``\P{...}`` at ``i``, refusing a name ECMA-262 does not define."""
    braced = _PROPERTY_NAME.match(pattern, i + 1)
    name = braced[1] if braced else ""
    end = braced.end() if braced else i + 2
    category = name.removeprefix("General_Category=").removeprefix("gc=")
    if category in _CATEGORIES or name in _BINARY or expression(_SCRIPT).fullmatch(name):
        return pattern[i:end], end
    refuse = _unread if name in _UNREAD else _refuse
    raise refuse(pattern, f"the property escape {pattern[i:end]!r}")


def _escape(pattern: str, i: int) -> tuple[_Atom, int]:
    r"""Read the escape at ``i``: a code point, a set of ranges, or a property escape.

    Every escape ECMA-262 defines under ``u`` is read as it says. An escape of any other
    punctuation is read as the character, as Annex B and Python's ``re`` read it; any
    other letter or digit is refused, since the dialects read it apart: ``\A`` is an anchor
    to valgebra's engine and the letter ``A`` to Annex B.
    """
    if i + 1 >= len(pattern):
        raise _refuse(pattern, "a trailing backslash")
    nxt = pattern[i + 1]
    if nxt.lower() in _SHORTHANDS:
        ranges = _SHORTHANDS[nxt.lower()]
        return (_complement(ranges) if nxt.isupper() else ranges), i + 2
    if nxt in "pP":
        return _property(pattern, i)
    if nxt == "u":
        return _unicode_escape(pattern, i)
    if nxt in "123456789" or pattern.startswith("k<", i + 1):
        msg = f"pattern {pattern!r} holds a backreference, which valgebra's engine does not read"
        raise Unsupported(msg)
    code = _code(pattern, i)
    if code is None:
        raise _refuse(pattern, f"the escape \\{nxt}")
    return code


def _code(pattern: str, i: int) -> tuple[int, int] | None:
    """Return the code point a one-character escape at ``i`` spells and the index after it."""
    nxt, after = pattern[i + 1], pattern[i + 2 : i + 3]
    if nxt == "x" and (code := _hex(pattern, i + 2, 2)) is not None:
        return code, i + 4
    if nxt == "c" and after.isascii() and after.isalpha():
        return ord(after) % 32, i + 3
    if nxt == "0" and not after.isdigit():
        return 0, i + 2
    if nxt in _CONTROL:
        return _CONTROL[nxt], i + 2
    if nxt in _SYNTAX or not nxt.isalnum():
        return ord(nxt), i + 2
    return None


def ecma(pattern: str) -> str:
    r"""Rewrite an ECMA-262 pattern into valgebra's regex dialect, with ECMA-262's meaning.

    The pattern is read as ECMA-262 reads it under the ``u`` flag and written back with
    nothing valgebra's engine could read otherwise: every literal is a ``\x{...}`` code
    point, every class a list of code point ranges and property escapes, of a
    General_Category, a Script or a binary property, ``\d``, ``\w``, ``\s`` and their
    complements the ASCII and ECMA-262 ranges they denote there, ``.`` every code point but
    ECMA-262's four line terminators, and ``\b``, ``\B`` boundaries of its ASCII word
    characters. Annex B's literals, which
    every dialect reads as the character -- an escape of punctuation, a lone ``]`` or
    ``}``, a ``{`` that opens no count -- are read so. Every other construct ECMA-262
    refuses under ``u`` is refused: an escape it does not define, a quantifier with
    nothing to repeat, a group form other than ``(?:``, a lookaround or a named group, a
    class range with a class escape at an end. A group that sets flags and a name past ASCII
    mean something there and are refused as unread here. A construct valgebra's engine
    refuses -- a lookaround, a backreference -- is refused when the set is built.
    """
    out: list[str] = []
    repeatable = False
    depth = i = 0
    while i < len(pattern):
        # The pattern sits inside `(?:...)` in `search`, so an unmatched `)` would close
        # that group and pair with a later `(`: `a)|(b` would read as `(.*a)|(b.*)`.
        depth += {"(": 1, ")": -1}.get(pattern[i], 0)
        if depth < 0:
            raise _refuse(pattern, "an unmatched )")
        part, i, repeatable = _token(pattern, i, repeatable=repeatable)
        out.append(part)
    if depth:
        raise _refuse(pattern, "an unclosed group")
    return "".join(out)


def _token(pattern: str, i: int, *, repeatable: bool) -> tuple[str, int, bool]:
    """Return the rewrite of the token at ``i``, the index after it, and whether it repeats."""
    ch = pattern[i]
    if ch == "\\":
        if pattern[i + 1 : i + 2] in ("b", "B"):
            return f"(?-u:\\{pattern[i + 1]})", i + 2, False
        atom, end = _escape(pattern, i)
        return _atom(atom), end, True
    if ch == "[":
        close = _class_end(pattern, i)
        return _class(pattern, i + 1, close), close + 1, True
    if ch in "*+?" or (ch == "{" and _QUANTIFIER.match(pattern, i)):
        if not repeatable:
            raise _refuse(pattern, "a quantifier with nothing to repeat")
        end = _quantifier_end(pattern, i)
        return pattern[i:end], end, False
    if ch == "{" and pattern.startswith(",", i + 1):
        raise _refuse(pattern, "a count with no lower bound")
    if ch in ".{}]":
        return (_DOT if ch == "." else _point(ord(ch))), i + 1, True
    if ch == "(" and pattern.startswith("?", i + 1):
        group = _GROUP.match(pattern, i)
        if group is None:
            raise _group_refused(pattern, i)
        return group[0], group.end(), False
    return ch, i + 1, ch not in "(|^$"


def _group_refused(pattern: str, i: int) -> Unsupported:
    """Return the refusal of the group form at ``i``, which `_GROUP` does not read.

    ECMA-262 lets a group set and clear the flags ``i``, ``m`` and ``s``, each named once and one
    of them at least, and a name hold any letter of an identifier, or an escape of one.
    """
    if flagged := expression(_FLAGGED).match(pattern, i):
        flags = flagged[1] + (flagged[2] or "")
        if flags and len(set(flags)) == len(flags):
            return _unread(pattern, f"a group that sets flags, {flagged[0]!r}")
    if pattern.startswith("<", i + 2):
        return _unread(pattern, "a group named by no ASCII identifier")
    return _refuse(pattern, "a group form other than (?:, a lookaround or a name")


def _quantifier_end(pattern: str, i: int) -> int:
    """Return the index after the quantifier at ``i`` and its lazy ``?``."""
    count = _QUANTIFIER.match(pattern, i)
    if count is None:
        end = i + 1
    elif count[3] and int(count[1]) > int(count[3]):
        raise _refuse(pattern, f"the count {count[0]} out of order")
    else:
        end = count.end()
    return end + pattern.startswith("?", end)


def _atom(atom: _Atom) -> str:
    if isinstance(atom, int):
        return _point(atom)
    if isinstance(atom, str):
        return atom
    return f"[{_ranges(atom)}]"


def _class_end(pattern: str, start: int) -> int:
    """Return the index of the ``]`` that closes the class opened at ``start``.

    In ECMA-262 a ``]`` right after ``[`` or ``[^`` closes the class -- ``[]`` matches
    nothing and ``[^]`` anything -- and an escaped ``]`` does not close it.
    """
    # A `^` opening the class is read as any character the loop passes, which no `]` is.
    i = start + 1
    while i < len(pattern):
        if pattern[i] == "\\":
            i += 2
            continue
        if pattern[i] == "]":
            return i
        i += 1
    msg = f"pattern {pattern!r} has an unclosed class"
    raise Unsupported(msg)


def _class(pattern: str, start: int, close: int) -> str:
    """Rewrite the class between ``start`` and ``close`` as code point ranges.

    ECMA-262's grammar: an atom followed by ``-`` and another atom is a range; a ``-``
    first, last or right after a range is the character. A range with a class escape at
    an end is refused, as ECMA-262 refuses it under ``u``. A negated shorthand is its
    complement's ranges, so a class holding one, negated or not, is one class.
    """
    negated = pattern.startswith("^", start)
    i = start + negated
    if i == close:
        return "(?s:.)" if negated else r"[^\s\S]"
    ranges: list[tuple[int, int]] = []
    properties: list[str] = []
    while i < close:
        atom, i = _class_atom(pattern, i)
        if pattern[i] == "-" and i + 1 < close:
            high, i = _class_atom(pattern, i + 1)
            if not isinstance(atom, int) or not isinstance(high, int):
                raise _refuse(pattern, "a class range with a class escape at an end")
            if atom > high:
                raise _refuse(pattern, "a class range whose ends are out of order")
            ranges.append((atom, high))
        elif isinstance(atom, int):
            ranges.append((atom, atom))
        elif isinstance(atom, str):
            properties.append(atom)
        else:
            ranges += atom
    return f"[{'^' if negated else ''}{_ranges(tuple(ranges))}{''.join(properties)}]"


def _class_atom(pattern: str, i: int) -> tuple[_Atom, int]:
    if pattern[i] == "\\":
        return _escape(pattern, i)
    return ord(pattern[i]), i + 1


#: Each character valgebra's dialect reads as more than itself, after the backslash that makes
#: it the character.
_ESCAPED = {ord(ch): f"\\{ch}" for ch in _SYNTAX - {"/"}}


def words(listed: Iterable[str]) -> str:
    """Return the text that matches each string of ``listed`` whole, and no other string.

    It is one text for every list of the same strings: valgebra compares two patterns by their
    texts, and lists the strings of one from it, to look a value up in a table of them. No
    string of the list holds a lone surrogate, which no pattern of valgebra's holds.
    """
    return "|".join(map(_word, sorted(set(listed))))


def _word(text: str) -> str:
    """Return the text that matches ``text`` alone, each character that prints as itself.

    A failure names the pattern it was refused by, so a caller reads the string there.
    """
    written = text.translate(_ESCAPED)
    if written.isprintable():
        return written
    return "".join(ch if ch.isprintable() else _point(ord(ch)) for ch in written)


def search(pattern: str, written: Written | None = None) -> Validator[Any]:
    """Return the strings ``pattern`` finds a match in, as ECMA-262's ``test`` does.

    valgebra's engine holds no lookaround, and two shapes of one are read as the sets they
    denote, of patterns it holds. Lookaheads ``^(?!A)(?=C)B`` opening a pattern hold where
    ``^B`` finds a match, no match of ``A`` starts the string and one of ``C`` does, so long
    as ``B`` alternates at no top level, where the lookaheads would bind its first branch
    alone. ``^((?!A).)*$`` holds the strings with no line terminator in which ``A`` occurs
    nowhere, so long as ``A`` matches no empty string and asserts no position, where it
    could match at the end, which the loop never tests. Any other lookaround is refused.

    A pattern with no lookaround is one text valgebra matches whole, recorded in ``written``
    under the schema's text; the parts a lookaround is read as are not the pattern, and a
    failure names the part.
    """
    if not isinstance(pattern, str):
        msg = f"pattern {pattern!r} is no string, as a JSON object's every key is"
        raise Unsupported(msg)
    try:
        if "(?=" not in pattern and "(?!" not in pattern:
            return _one_text(pattern, written)
        if (bodies := _tempered(pattern)) is not None:
            return intersection(
                _regex(f"{_DOT}*"),
                *(complement(_regex(f"(?s:.*)(?:{ecma(a)})(?s:.*)")) for a in bodies),
            )
        if (split := _lookaheads(pattern)) is not None:
            looks, rest = split
            return intersection(
                _regex(_found(ecma(rest))),
                *(
                    _regex(f"(?:{ecma(a)})(?s:.*)")
                    if positive
                    else complement(_regex(f"(?:{ecma(a)})(?s:.*)"))
                    for positive, a in looks
                ),
            )
        return _one_text(pattern, written)
    except _OutsideDialectError as outside:
        refused = outside.__cause__
        msg = f"pattern {pattern!r} is outside valgebra's regex dialect: {refused}"
        raise Unsupported(msg) from refused


def _one_text(pattern: str, written: Written | None) -> Validator[Any]:
    """Return the strings ``pattern`` finds a match in, its text recorded in ``written``."""
    body = _text(pattern)
    if written is not None:
        written.setdefault(body, set()).add(pattern)
    return _regex(body)


def _found(text: str) -> str:
    """Return the text that matches whole the strings ``text``, written by `ecma`, is found in.

    Without the ``m`` flag ``^`` holds at a string's start alone and ``$`` at its end (ECMA-262,
    section 22.2.2.4), so a match of ``^p$`` is the whole string, and the strings it is found in
    are those ``p`` matches whole. valgebra answers a first question of ``p`` in a fortieth of
    the instructions the search around it takes, or fewer. An anchor binds one alternative
    alone where the text alternates outside every group, so that text is searched for as it
    stands. `ecma` writes each bar, parenthesis and anchor that is a character as a code point.
    """
    nested = (part.count("(") - part.count(")") for part in text.split("|")[:-1])
    if 0 in itertools.accumulate(nested):
        return f"(?s:.*)(?:{text})(?s:.*)"
    before = "" if text.startswith("^") else "(?s:.*)"
    after = "" if text.endswith("$") else "(?s:.*)"
    return f"{before}{text.removeprefix('^').removesuffix('$')}{after}"


@functools.lru_cache(maxsize=4096)
def _text(pattern: str) -> str:
    """Return the text that matches whole the strings ``pattern`` is found in.

    It is kept while it is among the last 4096 asked: `ecma` and `_found` read a pattern in
    Python, a token and an alternative at a time, and a document names one pattern at many
    keys. Compiling every fourth schema of the corpus study once, in one process, asks for
    10,295 texts, 773 of them distinct. A pattern refused is asked again, and refused again.
    """
    return _found(ecma(pattern))


class _OutsideDialectError(Exception):
    """A text valgebra's engine refuses, its refusal the cause; `search` names the pattern."""


@functools.lru_cache(maxsize=4096)
def _regex(body: str) -> Validator[Any]:
    """Return the strings ``body`` matches whole, kept while it is among the last 4096 asked.

    valgebra reads a pattern into its automaton at each build, as `schema._language` says, and
    a document names one pattern at many keys: compiling each schema of the corpus study once,
    in one process, builds 17,958 patterns, 2,369 of them distinct. A pattern refused is
    asked again, and refused again.
    """
    try:
        return Validator(Annotated[str, Regex(body)])
    except Exception as exc:
        raise _OutsideDialectError from exc


def _tokens(pattern: str) -> list[tuple[int, str]]:
    """Return where each token of ``pattern`` starts, and its rewrite, with its end last."""
    out: list[tuple[int, str]] = []
    i, repeatable = 0, False
    while i < len(pattern):
        part, end, repeatable = _token(pattern, i, repeatable=repeatable)
        out.append((i, part))
        i = end
    return [*out, (len(pattern), "")]


def _opens(part: str) -> bool:
    return part == "(" or _GROUP.fullmatch(part) is not None


def _group(tokens: list[tuple[int, str]], k: int) -> int:
    """Return the index of the token after the group token ``k`` opens, or 0 if none closes it."""
    depth = 0
    for j in range(k, len(tokens) - 1):
        part = tokens[j][1]
        depth += _opens(part) - (part == ")")
        if depth == 0:
            return j + 1
    return 0


def _lookaheads(pattern: str) -> tuple[list[tuple[bool, str]], str] | None:
    """Return the lookaheads opening ``^(?!A)(?=C)B``, and ``^B``.

    Each lookahead is whether it is positive and its body. None for any other pattern, or
    where ``B`` alternates at its top level.
    """
    tokens = _tokens(pattern)
    if tokens[0][1] != "^":
        return None
    looks: list[tuple[bool, str]] = []
    k = 1
    while tokens[k][1] in ("(?=", "(?!") and (end := _group(tokens, k)):
        looks.append((tokens[k][1] == "(?=", pattern[tokens[k + 1][0] : tokens[end - 1][0]]))
        k = end
    depth = 0
    for _, part in tokens[k:]:
        if part == "|" and depth == 0:
            return None
        depth += _opens(part) - (part == ")")
    return (looks, "^" + pattern[tokens[k][0] :]) if looks else None


#: What a token asserting a position is rewritten to: a lookahead body holding one may match
#: the empty string at one position and not at another.
_POSITIONS = frozenset({"^", "$", "(?-u:\\b)", "(?-u:\\B)"})


def _tempered(pattern: str) -> list[str] | None:
    """Return the bodies ``A`` of ``^((?!A).)*$``.

    None for any other pattern, or where an ``A`` matches the empty string or asserts a
    position.
    """
    tokens = _tokens(pattern)
    if [part for _, part in tokens[:2]] not in (["^", "("], ["^", "(?:"]):
        return None
    bodies: list[str] = []
    k = 2
    while tokens[k][1] == "(?!" and (end := _group(tokens, k)):
        inner = tokens[k + 1 : end - 1]
        if any(part in _POSITIONS for _, part in inner):
            return None
        bodies.append(pattern[tokens[k + 1][0] : tokens[end - 1][0]])
        k = end
    if not bodies or [part for _, part in tokens[k:]] != [_DOT, ")", "*", "$", ""]:
        return None
    if any(_regex(ecma(a)).is_valid("") for a in bodies):
        return None
    return bodies


#: The place of each ASCII character among them, the letters and digits before the others.
_PLACES = {
    ord(ch): place
    for place, ch in enumerate(sorted(map(chr, range(128)), key=lambda ch: (not ch.isalnum(), ch)))
}


def in_order(text: str) -> tuple[int, str]:
    """Return the place of ``text`` in one order over all strings, a shorter one before a longer.

    Of two as long, the first character they differ by tells, an ASCII letter or digit before
    any other character. A string before another stays before it with one text put at either end
    of both, so the first string of a concatenation is that of its parts, one after the other.
    """
    return len(text), text.translate(_PLACES)


#: The first character of the order, which stands for the strings before and after a match.
_FIRST = "0"
#: The most characters `first` writes, and the most it reads the strings of a pattern to.
_WRITTEN, _READ = 256, 48
#: What a pattern repeats, and its least and greatest count: a character, a group of
#: alternatives, or None for a class no character is of.
_Item: TypeAlias = "tuple[str | list[list[_Item]] | None, int, float]"


@functools.lru_cache(maxsize=4096)
def first(pattern: str, least: int = 0) -> str:
    """Return a string no later in order than any of ``least`` characters ``pattern`` is found in.

    It is the first of them (`in_order`) but where the pattern holds a word boundary, a lookaround
    or an anchor inside a group, which are read as nothing and so refuse none, and where it is
    past the bounds here or outside the dialect, where it is the first string of ``least``
    characters, or the empty one.
    """
    floor = _FIRST * least if least <= _WRITTEN else ""
    try:
        branches = _alternatives([part for _, part in _tokens(pattern)][:-1])
    except Unsupported:
        return floor
    shortest = _shortest(branches)
    if shortest is None:
        return floor
    if len(shortest) >= least:
        return shortest
    # No string read to `_READ` characters is of more, and a length read once is not read again.
    for most in sorted({least, min(2 * least, _READ), _READ}) if least <= _READ else ():
        held = _by_length(branches, most)
        if found := [text for size, text in held.items() if size >= least]:
            return min(found, key=in_order)
    return floor


def _alternatives(parts: list[str]) -> list[list[_Item]]:
    """Return the alternatives of a whole pattern's tokens, each with what stands around a match."""
    branches, start, depth = [], 0, 0
    around: _Item = (_FIRST, 0, math.inf)
    for at, part in enumerate([*parts, "|"]):
        if part == "|" and depth == 0:
            branch = parts[start:at]
            read, _ = _group_from(branch, 0)
            before = [] if branch[:1] == ["^"] else [around]
            after = [] if branch[-1:] == ["$"] else [around]
            branches.append([*before, *read[0], *after])
            start = at + 1
        depth += _opens(part) - (part == ")")
    return branches


def _group_from(parts: list[str], at: int) -> tuple[list[list[_Item]], int]:
    """Return the alternatives from ``parts[at]`` to the end of their group, and where it ends."""
    branches: list[list[_Item]] = [[]]
    while at < len(parts):
        part = parts[at]
        at += 1
        if part == ")":
            break
        if part == "|":
            branches.append([])
            continue
        if part in _POSITIONS:
            continue
        atom: str | list[list[_Item]] | None
        if _opens(part):
            atom, at = _group_from(parts, at)
            if part.startswith(("(?=", "(?!", "(?<=", "(?<!")):
                atom = [[]]
        else:
            atom = _first_of(part)
        low, high = 1, 1.0
        if at < len(parts) and (count := _counted(parts[at])):
            low, high = count
            at += 1
        branches[-1].append((atom, low, high))
    return branches, at


def _counted(part: str) -> tuple[int, float] | None:
    """Return the least and the greatest count a quantifier asks for, None of any other token."""
    if part[0] in "*+?":
        return {"*": (0, math.inf), "+": (1, math.inf), "?": (0, 1)}[part[0]]
    if (count := _QUANTIFIER.match(part)) is None:
        return None
    low = int(count[1])
    return low, low if count[2] is None else int(count[3]) if count[3] else math.inf


#: A code point, or a range of them, as `_ranges` writes one.
_WRITTEN_RANGE = r"\\x\{([0-9A-F]+)\}(?:-\\x\{([0-9A-F]+)\})?"


@functools.lru_cache(maxsize=4096)
def _first_of(part: str) -> str | None:
    """Return the first character a token matches, None where it matches none.

    A property escape is read as every character, since which are of one is the engine's to say.
    """
    if len(part) == 1:
        return part
    if "\\p" in part or "\\P" in part or part.startswith("(?s:"):
        return _FIRST
    ranges = tuple(
        (int(low, 16), int(high or low, 16))
        for low, high in expression(_WRITTEN_RANGE).findall(part)
    )
    if part.startswith("[^"):
        ranges = _complement(tuple(sorted(ranges))) if ranges else ()
    points = [
        max(low, start)
        for start, end in _ALNUM
        for low, high in ranges
        if low <= end and high >= start
    ]
    points = points or [low for low, _ in ranges]
    return min(map(chr, points), key=in_order, default=None)


#: The ASCII digits and letters.
_ALNUM = ((0x30, 0x39), (0x41, 0x5A), (0x61, 0x7A))


def _shortest(branches: list[list[_Item]]) -> str | None:
    """Return the first string of ``branches``, None where they hold none of `_WRITTEN` or less."""
    held = [text for branch in branches if (text := _shortest_of(branch)) is not None]
    return min(held, key=in_order, default=None)


def _shortest_of(branch: list[_Item]) -> str | None:
    out = ""
    for atom, low, _ in branch:
        if low == 0:
            continue
        text = _shortest(atom) if isinstance(atom, list) else atom
        if text is None or len(out) + len(text) * low > _WRITTEN:
            return None
        out += text * low
    return out


def _by_length(branches: list[list[_Item]], most: int) -> dict[int, str]:
    """Return the first string of each length ``branches`` hold strings of, to ``most``."""
    out: dict[int, str] = {}
    for branch in branches:
        texts = {0: ""}
        for atom, low, high in branch:
            if isinstance(atom, list):
                one = _by_length(atom, most)
            else:
                one = {} if atom is None else {1: atom}
            texts = _joined(texts, _repeated(one, low, high, most), most)
        out = _merged(out, texts.values())
    return out


def _joined(before: dict[int, str], after: dict[int, str], most: int) -> dict[int, str]:
    out: dict[int, str] = {}
    for (m, one), (n, other) in itertools.product(before.items(), after.items()):
        if m + n <= most:
            _keep(out, one + other)
    return out


def _merged(one: dict[int, str], texts: Iterable[str]) -> dict[int, str]:
    out = dict(one)
    for text in texts:
        _keep(out, text)
    return out


def _keep(held: dict[int, str], text: str) -> None:
    """Hold ``text`` as the string of its length, unless one before it in order is held."""
    size = len(text)
    held[size] = min(held[size], text, key=in_order) if size in held else text


def _repeated(one: dict[int, str], low: int, high: float, most: int) -> dict[int, str]:
    """Return the first string of each length some count of ``one`` from ``low`` to ``high`` is."""
    if one.keys() == {1}:
        # The one string of each length a character repeats to.
        return {size: one[1] * size for size in range(low, int(min(high, most)) + 1)}
    held = {0: ""}
    for _ in range(low):
        longer = _joined(held, one, most)
        if longer == held:
            break
        held = longer
    more = high - low
    once_more = _merged(one, [""])
    while more > 0:
        longer = _joined(held, once_more, most)
        if longer == held:
            break
        held, more = longer, more - 1
    return held
