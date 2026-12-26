"""``format`` as an assertion, on request, against the official format suite."""

from __future__ import annotations

import ipaddress
import itertools
import json
import random
from pathlib import Path
from typing import Any

import pytest
from valgebra import ValidationError, Validator

from valgebra_jsonschema import (
    INTEGER_FORMATS,
    Compiler,
    Keyword,
    Unsupported,
    compile_schema,
    formats,
    read_tool,
)
from valgebra_jsonschema.formats import LANGUAGES, PREDICATES, READ, written
from valgebra_jsonschema.schema import _apart
from valgebra_jsonschema.suite import run_formats

FORMATS = Path(__file__).parent / "data" / "json-schema-test-suite-format"
OVER_STRINGS = sorted({*LANGUAGES, *PREDICATES})


def test_format_annotates_unless_it_is_asked_to_assert():
    assert compile_schema({"format": "uuid"}).is_valid("not a uuid")
    assert compile_schema({"format": "no-such-format"}).is_valid("anything")
    assert not compile_schema({"format": "uuid"}, assert_format=True).is_valid("not a uuid")


def test_every_case_passes_but_the_labels_idna_alone_refuses():
    outcomes = run_formats(FORMATS)
    assert set(outcomes) == set(OVER_STRINGS)
    for stem, outcome in outcomes.items():
        assert outcome.skipped == 0, stem
        if stem != "hostname":
            assert outcome.failures == [], stem
    # The ledger's one row: a label is read, and what it decodes to under IDNA is not.
    assert outcomes["hostname"].failed == 23
    assert outcomes["hostname"].passed == 43


@pytest.mark.parametrize("name", OVER_STRINGS)
def test_a_format_passes_every_other_kind(name):
    compiled = compile_schema({"format": name}, assert_format=True)
    for value in (None, True, 1, 1.5, [], {}):
        assert compiled.is_valid(value), value


@pytest.mark.parametrize("name", sorted(READ))
def test_a_format_alone_admits_only_json_values(name):
    """An asserted format alone is met with the JSON values, as every keyword is.

    The values outside its strings that are no JSON instance, `nan`, a tuple, bytes and a
    set, are refused, on the root and under a tool's arguments, and the format alone is
    below `true`: a set that held them was not.
    """
    compiled = compile_schema({"format": name}, assert_format=True)
    spec = {"name": "t", "inputSchema": {"type": "object", "properties": {"on": {"format": name}}}}
    arguments = read_tool(spec, assert_format=True).arguments
    for value in (float("nan"), (1, 2), b"x", {1}):
        assert not compiled.is_valid(value), value
        assert not arguments.is_valid({"on": value}), value
    assert compiled.relation_to(compile_schema(True)) == "subset"


def test_the_integer_formats_are_the_registry_s():
    """The eight names and ranges the OpenAPI Format Registry gives."""
    assert dict(INTEGER_FORMATS) == {
        "int8": (-128, 127),
        "int16": (-32768, 32767),
        "int32": (-2147483648, 2147483647),
        "int64": (-9223372036854775808, 9223372036854775807),
        "uint8": (0, 255),
        "uint16": (0, 65535),
        "uint32": (0, 4294967295),
        "uint64": (0, 18446744073709551615),
    }


@pytest.mark.parametrize("name", sorted(INTEGER_FORMATS))
def test_an_integer_format_holds_the_integers_of_its_range_alone(name):
    least, most = INTEGER_FORMATS[name]
    compiled = compile_schema({"format": name}, assert_format=True)
    for value in (least, most, 0, 1.0):
        assert compiled.is_valid(value), value
    # A fraction is a number, and so an instance the format is of; the float past 2**53 that
    # rounds the greatest value up is out of the range.
    for value in (least - 1, most + 1, 0.5, float(2 * most)):
        assert not compiled.is_valid(value), value
    # Every other kind passes, a string of an integer among them.
    for value in (None, True, "300", [], {}):
        assert compiled.is_valid(value), value


@pytest.mark.parametrize("name", sorted(INTEGER_FORMATS))
def test_an_integer_format_is_decided_as_its_range(name):
    least, most = INTEGER_FORMATS[name]
    asserted = compile_schema({"type": "integer", "format": name}, assert_format=True)
    ranged = compile_schema({"type": "integer", "minimum": least, "maximum": most})
    assert asserted.relation_to(ranged) == "subset"
    assert ranged.relation_to(asserted) == "subset"
    wider = compile_schema({"type": "integer", "minimum": least})
    assert wider.relation_to(asserted) == "not_subset"


def test_a_format_named_asserts_and_any_other_annotates():
    schema = {"properties": {"size": {"format": "uint8"}, "on": {"format": "date"}}}
    sized = compile_schema(schema, assert_format={"uint8"})
    assert sized.is_valid({"size": 255, "on": "soon"})
    assert not sized.is_valid({"size": 256, "on": "soon"})
    # One this package does not read annotates beside the names, where asserting all refuses it.
    unread = {"properties": {"size": {"format": "uint8"}, "at": {"format": "regex"}}}
    assert compile_schema(unread, assert_format=INTEGER_FORMATS).is_valid({"size": 1, "at": "?"})
    # A value that names no format annotates.
    assert compile_schema({"format": ["uint8"]}, assert_format=INTEGER_FORMATS).is_valid(256)
    # No name at all is `False`.
    assert compile_schema(schema, assert_format=()).is_valid({"size": 256})


def test_every_format_read_is_named_at_once():
    both = compile_schema({"type": ["string", "integer"], "format": "email"}, assert_format=READ)
    assert both == compile_schema(
        {"type": ["string", "integer"], "format": "email"}, assert_format=True
    )
    assert not both.is_valid("x")


def test_a_format_named_that_is_not_read_is_the_caller_s_mistake():
    with pytest.raises(
        ValueError, match="'regex', 'uint128': no format read here, which are date,"
    ):
        compile_schema({}, assert_format=["regex", "uint8", "uint128"])


def test_a_named_format_that_refuses_is_the_keyword_a_failure_names():
    schema = {"properties": {"size": {"type": "integer", "format": "uint8"}}}
    compiler = Compiler(schema, assert_format=INTEGER_FORMATS)
    failed = compiler.keywords_failed({"size": 256}, ("size",))
    assert failed == [("format", "/properties/size/format")]
    annotated = Compiler(schema, assert_format={"date"})
    assert annotated.keywords_failed({"size": 256}, ("size",)) == []


def test_a_tool_s_contracts_read_the_formats_named():
    """What schemars writes for a Rust `u32`: no greatest value but the format's."""
    size = {"type": "integer", "format": "uint32", "minimum": 0}
    spec = {
        "name": "t",
        "inputSchema": {"type": "object", "properties": {"size": size}},
        "outputSchema": {"type": "object", "properties": {"size": {**size, "format": "uint64"}}},
    }
    tool = read_tool(spec, assert_format=INTEGER_FORMATS)
    assert tool.result is not None
    assert tool.arguments.relation_to(tool.result) == "subset"
    assert tool.result.relation_to(tool.arguments) == "not_subset"
    annotated = read_tool(spec)
    assert annotated.result is not None
    assert annotated.result.relation_to(annotated.arguments) == "subset"


@pytest.mark.parametrize("name", ["idn-email", "idn-hostname", "regex", "made-up"])
def test_a_format_it_does_not_read_is_refused_when_it_asserts(name: str):
    with pytest.raises(Unsupported, match=f"keyword 'format' holds '{name}'"):
        compile_schema({"format": name}, assert_format=True)


@pytest.mark.parametrize("name", sorted(LANGUAGES))
def test_a_language_is_decided(name):
    a_string = {"type": "string"}
    compiled = compile_schema({"type": "string", "format": name}, assert_format=True)
    assert compiled.relation_to(compile_schema(a_string)) == "subset"
    assert compile_schema(a_string).relation_to(compiled) == "not_subset"


def test_two_languages_are_told_apart():
    uuid = compile_schema({"type": "string", "format": "uuid"}, assert_format=True)
    date = compile_schema({"type": "string", "format": "date"}, assert_format=True)
    assert uuid.relation_to(date) == "not_subset"
    assert uuid.relation_to(compile_schema({"type": "string", "maxLength": 36})) == "subset"


def _strings(name: str) -> Validator[Any]:
    """Return the strings of a format."""
    return compile_schema({"type": "string", "format": name}, assert_format=True)


@pytest.mark.parametrize(
    ("narrow", "wide"),
    [
        ("uri", "uri-reference"),
        ("uri", "iri"),
        ("uri-reference", "iri-reference"),
        ("iri", "iri-reference"),
        ("ipv4", "hostname"),
        ("ipv4", "uri-reference"),
        ("uuid", "hostname"),
    ],
)
def test_one_grammar_is_proven_inside_another(narrow: str, wide: str):
    assert written(narrow).relation_to(written(wide)) == "subset"
    assert written(wide).relation_to(written(narrow)) == "not_subset"


@pytest.mark.parametrize("name", OVER_STRINGS)
def test_a_format_a_function_holds_is_opaque(name: str):
    compiler = Compiler({}, assert_format=True)
    built = compiler.compile({"type": "string", "format": name})
    assert compiler.opaque == ({f"format {name}"} if name in PREDICATES else set())
    # Whether a string outside it exists is a question a function leaves open.
    told = compile_schema({"type": "string"}).relation_to(built)
    assert told == ("undecided" if name in PREDICATES else "not_subset")
    assert built.relation_to(compile_schema({"type": "string"})) == "subset"


@pytest.mark.parametrize(
    ("text", "admitted"),
    [
        ("12:00:00+00:59", True),
        ("12:00:00+00:60", False),
        ("12:00:00-23:59", True),
        ("12:00:00+24:00", False),
        ("23:59:60Z", True),
        ("23:59:60z", True),
        ("23:58:60Z", False),
        # A leap second is the last second of the UTC day: east of UTC the local clock is ahead.
        ("05:29:60+05:30", True),
        ("05:30:60+05:30", False),
        ("18:29:60-05:30", True),
        ("18:30:60-05:30", False),
        ("00:00:60+00:01", True),
        ("23:58:60-00:01", True),
    ],
)
def test_a_time_s_offset_is_bounded_and_places_its_leap_second(text: str, *, admitted: bool):
    assert _strings("time").is_valid(text) is admitted
    assert _strings("date-time").is_valid(f"2024-02-29T{text}") is admitted


def _refused(schema: dict[str, Any], value: object) -> tuple[Compiler, dict[str, Any]]:
    """Return a compiler asserting ``schema``'s formats, and what it says of a value refused."""
    compiler = Compiler(schema, assert_format=True)
    with pytest.raises(ValidationError) as refused:
        compiler.compile(schema).validate(value)
    return compiler, refused.value.errors[0]


@pytest.mark.parametrize("name", OVER_STRINGS)
def test_a_failure_of_a_format_is_worded_by_its_name(name: str):
    compiler, failure = _refused({"type": "string", "format": name}, "~ no")
    code = "string_pattern_mismatch" if name in LANGUAGES else "predicate_failed"
    assert failure["code"] == code
    worded = compiler.reworded(failure)
    assert worded["expected"] == f"a string of format '{name}'"
    assert worded["message"] == f"expected a string of format '{name}', got '~ no' [{code}]"


@pytest.mark.parametrize("name", OVER_STRINGS)
def test_a_format_that_may_be_null_is_worded_by_its_name(name: str):
    schema = {"anyOf": [{"type": "string", "format": name}, {"type": "null"}]}
    compiler, failure = _refused(schema, "~ no")
    expected = f"one of: None, str and (str and a string of format '{name}')"
    assert compiler.reworded(failure)["expected"] == expected


@pytest.mark.parametrize("name", sorted(PREDICATES))
def test_a_failure_of_a_format_with_a_long_grammar_writes_none_of_it(name: str):
    schema = {"anyOf": [{"type": "string", "format": name}, {"type": "null"}]}
    _, failure = _refused(schema, "~ no")
    assert len(failure["message"]) < 100


def test_each_format_a_failure_holds_is_worded_by_its_name():
    either = {"type": "string", "anyOf": [{"format": "date"}, {"format": "uuid"}]}
    compiler, failure = _refused(either, "no")
    assert compiler.reworded(failure)["expected"] == (
        "one of: str and a string of format 'date', str and a string of format 'uuid'"
    )


def test_a_format_that_annotates_is_worded_nowhere():
    compiler = Compiler({"type": "string"})
    failure = {"expected": "a passing _is_email", "message": "expected a passing _is_email, got 1"}
    assert compiler.reworded(failure) == failure


def test_a_pattern_and_a_format_are_each_worded_by_what_the_schema_writes():
    either = {"type": "string", "anyOf": [{"pattern": "^a+$"}, {"format": "uri-reference"}]}
    compiler, failure = _refused(either, "~ no")
    assert compiler.reworded(failure)["expected"] == (
        "one of: str and a string matching '^a+$', str and a string of format 'uri-reference'"
    )


def test_two_formats_apart_share_no_string_of_the_official_suite():
    texts = {
        test["data"]
        for file in FORMATS.glob("*.json")
        for case in json.loads(file.read_text(encoding="utf-8"))
        for test in case["tests"]
        if isinstance(test["data"], str)
    }
    held = {name: set(filter(_strings(name).is_valid, texts)) for name in OVER_STRINGS}
    shared = [pair for pair in itertools.combinations(OVER_STRINGS, 2) if _apart(*pair)]
    assert ("email", "hostname") in shared
    assert [pair for pair in shared if held[pair[0]] & held[pair[1]]] == []


def test_a_failure_below_the_root_keeps_its_place_in_its_message():
    schema = {"type": "object", "properties": {"id": {"type": "string", "format": "uuid"}}}
    compiler, failure = _refused(schema, {"id": "no"})
    message = "at id: expected a string of format 'uuid', got 'no' [string_pattern_mismatch]"
    assert compiler.reworded(failure)["message"] == message
    # A message that says something else, or nothing, is left as it is.
    for other in ("not an id", None):
        assert compiler.reworded({**failure, "message": other})["message"] is other


def test_a_failure_naming_a_format_twice_is_worded_at_each():
    short, long = {"format": "uuid", "maxLength": 1}, {"format": "uuid", "minLength": 99}
    compiler, failure = _refused({"type": "string", "anyOf": [short, long]}, "no")
    worded = compiler.reworded(failure)
    expected = str(worded["expected"])
    assert expected.count("a string of format 'uuid'") == 2
    assert worded["message"] == f"expected {expected}, got 'no' [union_error]"


def test_a_failure_of_a_format_is_located_at_it_past_a_keyword_that_fails_too():
    schema = {"type": "string", "x-even": True, "format": "date"}
    even = Keyword("string", lambda text, _: len(text) % 2 == 0)
    compiler = Compiler(schema, assert_format=True, keywords={"x-even": even})
    with pytest.raises(ValidationError) as refused:
        compiler.compile(schema).validate("odd")
    failure = refused.value.errors[0]
    assert failure["code"] == "string_pattern_mismatch"
    assert compiler.keywords_failed("odd", ()) == [("x-even", "/x-even"), ("format", "/format")]
    assert compiler.located(failure, "odd")["keyword"] == "format"


def test_a_not_that_refuses_is_the_keyword_named_past_a_format_that_fails_too():
    schema = {"type": "string", "format": "date", "not": {"minLength": 1}}
    compiler, failure = _refused(schema, "x")
    assert failure["code"] == "unexpected_match"
    assert compiler.keywords_failed("x", ()) == [("format", "/format"), ("not", "/not")]
    assert compiler.located(failure, "x")["keyword"] == "not"


@pytest.mark.parametrize("name", sorted(PREDICATES))
def test_a_function_takes_the_strings_of_its_grammar_alone(name: str):
    for text in ("", "a", "@", "a@b.c", "a:b", "::", "12:30:00Z", "2024-02-29T12:30:00Z", "{a}"):
        assert PREDICATES[name](text) is written(name).is_valid(text)


def test_a_text_too_short_or_with_no_at_is_refused_with_no_pattern_asked(monkeypatch):
    monkeypatch.setattr(formats, "written", lambda name: pytest.fail(f"asked {name}"))
    assert not PREDICATES["email"]("ann.lee")
    assert not PREDICATES["date-time"]("2026-12-26")
    assert not PREDICATES["hostname"]("a" * 254)


def test_a_hostname_is_at_most_253_characters():
    longest = ".".join(["a" * 63, "b" * 63, "c" * 63, "d" * 61])
    assert len(longest) == 253
    assert _strings("hostname").is_valid(longest)
    assert not _strings("hostname").is_valid(longest + "d")
    # An address's domain is a hostname, however long the local part before it.
    for local in ("a", "a" * 64, '"@"'):
        assert _strings("email").is_valid(f"{local}@{longest}")
        assert not _strings("email").is_valid(f"{local}@{longest}d")


@pytest.mark.parametrize(
    ("text", "admitted"),
    [
        # A quoted string holds the printable ASCII characters and the space (RFC 5321, 4.1.2).
        ('" !#[]~"@x.com', True),
        ('"\\ \\"\\\\\\~"@x.com', True),
        ('"\x00"@x.com', False),
        ('"\t"@x.com', False),
        ('"\x1f"@x.com', False),
        ('"\x7f"@x.com', False),
        ('"\u00e9"@x.com', False),
        ('"\\\x7f"@x.com', False),
        # An address in brackets writes each number in up to three digits (section 4.1.3).
        ("a@[1.2.3.4]", True),
        ("a@[127.000.000.001]", True),
        ("a@[255.249.199.09]", True),
        ("a@[256.1.1.1]", False),
        ("a@[1.1.1.0001]", False),
        ("a@[IPv6:::1]", True),
        ("a@[ipv6:1::1.2.3.4]", True),
        ("a@[IPv6:1:2]", False),
        ("a@x1.2.3.4]", False),
        ("a@[1.2.3.4x", False),
    ],
)
def test_a_mailbox_is_the_one_rfc_5321_writes(text: str, *, admitted: bool):
    assert _strings("email").is_valid(text) is admitted


@pytest.mark.parametrize(
    ("name", "text", "admitted"),
    [
        # A private-use character stands in a query alone (RFC 3987, 2.2), and none in a URI.
        ("iri", "a:?\ue000", True),
        ("iri", "a:\ue000", False),
        ("iri", "a:#\ue000", False),
        ("uri", "a:?\ue000", False),
        ("iri", "a:\U000e1000\u00a0\U0001fffd", True),
        ("iri", "a:\U000d0000\U000dfffd", True),
        ("iri", "a:\U000e0fff", False),
        ("iri", "a:\U0001fffe", False),
        ("uri", "a:\u00e9", False),
        # A first segment with a colon would read as a scheme (RFC 3986, 4.2).
        ("uri-reference", "1:b", False),
        ("uri-reference", "./1:b", True),
        ("uri-reference", "a/1:b", True),
        ("uri-reference", "", True),
        ("uri", "", False),
        # A future address is ASCII in an IRI too.
        ("iri", "a://[v1.\u00e9]", False),
        ("iri", "a://[v1.e]", True),
        ("uri", "a://[::1]:80/%2F", True),
        ("uri", "a:%2", False),
        # The apostrophe is a literal by erratum 6937 of RFC 6570.
        ("uri-template", "a'b{x:9999}{+y*,z}", True),
        ("uri-template", "{x:10000}", False),
        ("json-pointer", "/a~0\n/~1", True),
        ("json-pointer", "/~2", False),
        ("relative-json-pointer", "10/a", True),
        ("relative-json-pointer", "0+1/a", False),
    ],
)
def test_a_reference_a_pointer_and_a_template_follow_their_grammars(
    name: str, text: str, *, admitted: bool
):
    assert _strings(name).is_valid(text) is admitted


def _addressed(rng: random.Random) -> str:
    """Return groups around a gap or none, and an end that is IPv4's, a zone, or none."""
    groups = [rng.choice(["0", "1f", "abCD"]) for _ in range(rng.randint(0, 9))]
    if groups and rng.random() < 0.2:
        groups[rng.randrange(len(groups))] = rng.choice(["00000", "g", ""])
    gap = rng.randint(0, len(groups))
    between = rng.choice(["::", ":"])
    end = rng.choice(["", "", "", ":1.2.3.4", ":1.2.3.04", "%1"])
    return ":".join(groups[:gap]) + between + ":".join(groups[gap:]) + end


@pytest.mark.parametrize("seed", range(4))
def test_an_ipv6_address_is_one_python_s_ipaddress_reads(seed: int):
    rng = random.Random(f"ipv6:{seed}")
    form, admitted = _strings("ipv6"), 0
    for _ in range(1000):
        text = _addressed(rng)
        try:
            ipaddress.IPv6Address(text)
        except ValueError:
            read = False
        else:
            # RFC 4291's address holds no zone, which `ipaddress` reads.
            read = "%" not in text
        assert form.is_valid(text) is read, text
        admitted += read
    assert 200 < admitted < 800


def test_a_tool_reads_it_too():
    spec = {
        "name": "t",
        "inputSchema": {"type": "object", "properties": {"on": {"format": "date"}}},
    }
    assert read_tool(spec).arguments.is_valid({"on": "soon"})
    assert not read_tool(spec, assert_format=True).arguments.is_valid({"on": "soon"})
    assert read_tool(spec, assert_format=True).arguments.is_valid({"on": "2024-02-29"})
    assert not read_tool(spec, assert_format=True).arguments.is_valid({"on": "2023-02-29"})
