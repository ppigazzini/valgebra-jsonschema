"""The ``format`` values read when a caller asks for them to assert.

Draft 2020-12 makes ``format`` an annotation by default, so this applies only on request. An
integer format is a range, and every other the strings of a pattern, its specification's grammar.
A pattern given to valgebra is a set, so a relation through it is decided, and a failure writes
the whole of it out, character by character, as a union naming its branches does. So a format
whose pattern is long is a function, which a failure names: it asks valgebra's match of the
pattern, exact on membership and opaque to a relation. Digits are ASCII throughout, since the
grammars these come from are written over ASCII.
"""

from __future__ import annotations

import functools
from collections.abc import Callable, Mapping
from types import MappingProxyType
from typing import Annotated, Any

from valgebra_jsonschema._valgebra import Regex, Validator

_DAYS_31 = "(?:0[13578]|1[02])-(?:0[1-9]|[12][0-9]|3[01])"
_DAYS_30 = "(?:0[469]|11)-(?:0[1-9]|[12][0-9]|30)"
_DAYS_28 = "02-(?:0[1-9]|1[0-9]|2[0-8])"
_LEAP_YEAR = "(?:[0-9]{2}(?:0[48]|[2468][048]|[13579][26])|(?:[02468][048]|[13579][26])00)"
_DATE = f"(?:[0-9]{{4}}-(?:{_DAYS_31}|{_DAYS_30}|{_DAYS_28})|{_LEAP_YEAR}-02-29)"
_OCTET = "(?:25[0-5]|2[0-4][0-9]|1[0-9]{2}|[1-9]?[0-9])"
_IPV4 = rf"{_OCTET}(?:\.{_OCTET}){{3}}"
_HEX = "[0-9a-fA-F]"
_HEX4 = f"{_HEX}{{4}}"
_DUR_TIME = "T(?:[0-9]+H(?:[0-9]+M(?:[0-9]+S)?)?|[0-9]+M(?:[0-9]+S)?|[0-9]+S)"
_DUR_DATE = "(?:[0-9]+D|[0-9]+M(?:[0-9]+D)?|[0-9]+Y(?:[0-9]+M(?:[0-9]+D)?)?)"

#: The integer formats of the OpenAPI Format Registry, each by its least and its greatest value.
#: They are what schemars, the schema writer of the Rust MCP SDK, says of a Rust integer wider
#: than 16 bits: ``u32`` as ``"format": "uint32"`` with a ``minimum`` of 0 and no ``maximum``.
INTEGER_FORMATS: Mapping[str, tuple[int, int]] = MappingProxyType(
    {f"int{bits}": (-(2 ** (bits - 1)), 2 ** (bits - 1) - 1) for bits in (8, 16, 32, 64)}
    | {f"uint{bits}": (0, 2**bits - 1) for bits in (8, 16, 32, 64)}
)

# RFC 3339's `full-time`, its leap second in any minute.
_HOUR_MINUTE = "(?:[01][0-9]|2[0-3]):[0-5][0-9]"
_ZONE = rf"(?:\.[0-9]+)?(?:[zZ]|[+-]{_HOUR_MINUTE})"
_TIME = f"{_HOUR_MINUTE}:(?:[0-5][0-9]|60){_ZONE}"

# RFC 3986's `IPv6address`, the text forms of RFC 4291: eight groups, or one `::` for the missing.
_GROUP = f"{_HEX}{{1,4}}"
_LAST_TWO = f"(?:{_GROUP}:{_GROUP}|{_IPV4})"
_IPV6 = "|".join(
    (
        f"(?:{_GROUP}:){{6}}{_LAST_TWO}",
        f"::(?:{_GROUP}:){{5}}{_LAST_TWO}",
        *(
            f"(?:(?:{_GROUP}:){{0,{4 - after}}}{_GROUP})?::(?:{_GROUP}:){{{after}}}{_LAST_TWO}"
            for after in range(5)
        ),
        f"(?:(?:{_GROUP}:){{0,5}}{_GROUP})?::{_GROUP}",
        f"(?:(?:{_GROUP}:){{0,6}}{_GROUP})?::",
    )
)

# RFC 1123's hostname, and RFC 5321's `Mailbox`, whose domain is one or an address in brackets.
_LABEL = "[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
_HOSTNAME = rf"{_LABEL}(?:\.{_LABEL})*"
_MAX_HOSTNAME = 253
_ATOM = "[A-Za-z0-9!#$%&'*+/=?^_`{|}~-]+"
_QUOTED = r'"(?:[ !#-\[\]-~]|\\[ -~])*"'
_SNUM = "(?:25[0-5]|2[0-4][0-9]|[01]?[0-9]{1,2})"
_LITERAL = rf"\[(?:{_SNUM}(?:\.{_SNUM}){{3}}|[Ii][Pp][Vv]6:(?:{_IPV6}))\]"
_MAILBOX = rf"(?:{_ATOM}(?:\.{_ATOM})*|{_QUOTED})@(?:{_HOSTNAME}|{_LITERAL})"

# RFC 3986's appendix A, a URI and a relative reference. RFC 3987 section 2.2 is the same grammar
# with `ucschar` among the unreserved characters, here `<u>`, and `iprivate` in a query, `<p>`.
_PERCENT = f"%{_HEX}{{2}}"
_PLAIN = "<u>A-Za-z0-9._~!$&'()*+,;="
_PCHAR = f"(?:[{_PLAIN}:@-]|{_PERCENT})"
_SEGMENTS = f"(?:/{_PCHAR}*)*"
_FUTURE = rf"[vV]{_HEX}+\.[A-Za-z0-9._~!$&'()*+,;=:-]+"
_HOST = rf"(?:\[(?:{_IPV6}|{_FUTURE})\]|(?:[{_PLAIN}-]|{_PERCENT})*)"
_AUTHORITY = f"(?:(?:[{_PLAIN}:-]|{_PERCENT})*@)?{_HOST}(?::[0-9]*)?"
_ROOTED = f"//{_AUTHORITY}{_SEGMENTS}|/(?:{_PCHAR}+{_SEGMENTS})?"
_TAIL = rf"(?:\?(?:[<p>{_PLAIN}:@/?-]|{_PERCENT})*)?(?:#(?:[{_PLAIN}:@/?-]|{_PERCENT})*)?"
_WHOLE = f"[A-Za-z][A-Za-z0-9+.-]*:(?:{_ROOTED}|{_PCHAR}+{_SEGMENTS}|){_TAIL}"
_REFERENCE = f"{_WHOLE}|(?:{_ROOTED}|(?:[{_PLAIN}@-]|{_PERCENT})+{_SEGMENTS}|){_TAIL}"

_UCSCHAR = r"\x{a0}-\x{d7ff}\x{f900}-\x{fdcf}\x{fdf0}-\x{ffef}\x{e1000}-\x{efffd}" + "".join(
    rf"\x{{{plane:x}0000}}-\x{{{plane:x}fffd}}" for plane in range(1, 14)
)
_IPRIVATE = r"\x{e000}-\x{f8ff}\x{f0000}-\x{ffffd}\x{100000}-\x{10fffd}"

# RFC 6901's pointer, and RFC 6570's template, whose literals erratum 6937 gives the apostrophe.
_POINTER = "(?:/(?:[^/~]|~[01])*)*"
_VARCHAR = f"(?:[A-Za-z0-9_]|{_PERCENT})"
_VARSPEC = rf"{_VARCHAR}(?:\.?{_VARCHAR})*(?::[1-9][0-9]{{0,3}}|\*)?"
_EXPRESSION = rf"\{{[+#./;?&=,!@|]?{_VARSPEC}(?:,{_VARSPEC})*\}}"
_TEXT = rf"[!#$&-;=?-\[\]_a-z~{_UCSCHAR}{_IPRIVATE}]"

#: The formats that are a pattern over the whole string.
LANGUAGES: Mapping[str, str] = MappingProxyType(
    {
        "date": _DATE,
        "duration": f"P(?:[0-9]+W|{_DUR_DATE}(?:{_DUR_TIME})?|{_DUR_TIME})",
        "ipv4": _IPV4,
        "json-pointer": _POINTER,
        "relative-json-pointer": f"(?:0|[1-9][0-9]*)(?:#|{_POINTER})",
        "uuid": f"{_HEX4}{_HEX4}-{_HEX4}-{_HEX4}-{_HEX4}-{_HEX4}{_HEX4}{_HEX4}",
    }
)

#: The pattern each of `PREDICATES` asks, over the whole string.
_GRAMMARS: Mapping[str, str] = MappingProxyType(
    {
        "date-time": f"{_DATE}[Tt]{_TIME}",
        "email": _MAILBOX,
        "hostname": _HOSTNAME,
        "ipv6": _IPV6,
        "iri": _WHOLE.replace("<u>", _UCSCHAR).replace("<p>", _IPRIVATE),
        "iri-reference": _REFERENCE.replace("<u>", _UCSCHAR).replace("<p>", _IPRIVATE),
        "time": _TIME,
        "uri": _WHOLE.replace("<u>", "").replace("<p>", ""),
        "uri-reference": _REFERENCE.replace("<u>", "").replace("<p>", ""),
        "uri-template": f"(?:{_TEXT}|{_PERCENT}|{_EXPRESSION})*",
    }
)


@functools.cache
def written(name: str) -> Validator[Any]:
    """Return the strings of a format's pattern, which hold every string of the format.

    valgebra reads a pattern into its automaton at each build, about 70 us for ``date``'s and a
    millisecond for the longest, so each is built once a process, at its first use.
    """
    pattern = LANGUAGES[name] if name in LANGUAGES else _GRAMMARS[name]
    return Validator(Annotated[str, Regex(pattern)])


_DAY_MINUTES = 24 * 60
_SHORTEST_DATE_TIME = len("2000-01-01T00:00:00Z")


def _ends_a_utc_day(time: str) -> bool:
    """Return whether the minute of a ``full-time`` is the last of a UTC day.

    That is where a leap second is (RFC 3339, section 5.7), so the minute it is read in depends
    on the offset, and an offset east of UTC is subtracted.
    """
    utc = int(time[:2]) * 60 + int(time[3:5])
    if time[-1].isdigit():
        shift = int(time[-5:-3]) * 60 + int(time[-2:])
        utc += -shift if time[-6] == "+" else shift
    return (utc + 1) % _DAY_MINUTES == 0


def _is_time(text: str) -> bool:
    """Return whether ``text`` is RFC 3339's ``full-time``, its seconds the seventh character on."""
    return written("time").is_valid(text) and (text[6] != "6" or _ends_a_utc_day(text))


def _is_date_time(text: str) -> bool:
    """Return whether ``text`` is RFC 3339's ``date-time``, whose time is the twelfth on.

    A text shorter than any is refused before its pattern is asked.
    """
    return (
        len(text) >= _SHORTEST_DATE_TIME
        and written("date-time").is_valid(text)
        and (text[17] != "6" or _ends_a_utc_day(text[11:]))
    )


def _is_hostname(text: str) -> bool:
    """Return whether ``text`` is an RFC 1123 hostname.

    An ``xn--`` label is read as the label it spells: its Punycode and the IDNA rules on what it
    decodes to are not read, as `docs/conformance.md` records.
    """
    return len(text) <= _MAX_HOSTNAME and written("hostname").is_valid(text)


def _is_email(text: str) -> bool:
    """Return whether ``text`` is an RFC 5321 ``Mailbox``, its domain no longer than a hostname.

    A text with no ``@``, most of the ones refused, is refused before its pattern is asked.
    """
    return (
        "@" in text
        and written("email").is_valid(text)
        and len(text) - text.rindex("@") - 1 <= _MAX_HOSTNAME
    )


def _is_ipv6(text: str) -> bool:
    """Return whether ``text`` is an RFC 4291 address, which holds no zone."""
    return written("ipv6").is_valid(text)


def _is_uri(text: str) -> bool:
    """Return whether ``text`` is an RFC 3986 URI, which names its scheme."""
    return written("uri").is_valid(text)


def _is_uri_reference(text: str) -> bool:
    """Return whether ``text`` is an RFC 3986 URI or a relative reference."""
    return written("uri-reference").is_valid(text)


def _is_iri(text: str) -> bool:
    """Return whether ``text`` is an RFC 3987 IRI, which names its scheme."""
    return written("iri").is_valid(text)


def _is_iri_reference(text: str) -> bool:
    """Return whether ``text`` is an RFC 3987 IRI or a relative reference."""
    return written("iri-reference").is_valid(text)


def _is_uri_template(text: str) -> bool:
    """Return whether ``text`` is an RFC 6570 template."""
    return written("uri-template").is_valid(text)


#: The formats held by a function: a predicate, exact on membership and opaque to a relation.
PREDICATES: Mapping[str, Callable[[str], bool]] = MappingProxyType(
    {
        "date-time": _is_date_time,
        "email": _is_email,
        "hostname": _is_hostname,
        "ipv6": _is_ipv6,
        "iri": _is_iri,
        "iri-reference": _is_iri_reference,
        "time": _is_time,
        "uri": _is_uri,
        "uri-reference": _is_uri_reference,
        "uri-template": _is_uri_template,
    }
)

#: Every format read, whichever way.
READ = frozenset(INTEGER_FORMATS) | frozenset(LANGUAGES) | frozenset(PREDICATES)
