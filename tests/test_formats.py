"""``format`` as an assertion, on request, against the official format suite."""

from __future__ import annotations

from pathlib import Path

import pytest

from valgebra_jsonschema import INTEGER_FORMATS, Compiler, Unsupported, compile_schema, read_tool
from valgebra_jsonschema.formats import LANGUAGES, PREDICATES, READ
from valgebra_jsonschema.suite import run_formats

FORMATS = Path(__file__).parent / "data" / "json-schema-test-suite-format"


def test_format_annotates_unless_it_is_asked_to_assert():
    assert compile_schema({"format": "uuid"}).is_valid("not a uuid")
    assert compile_schema({"format": "no-such-format"}).is_valid("anything")
    assert not compile_schema({"format": "uuid"}, assert_format=True).is_valid("not a uuid")


def test_every_case_passes_but_the_labels_idna_alone_refuses():
    outcomes = run_formats(FORMATS)
    assert set(outcomes) == set(LANGUAGES) | set(PREDICATES)
    for stem, outcome in outcomes.items():
        assert outcome.skipped == 0, stem
        if stem != "hostname":
            assert outcome.failures == [], stem
    # The ledger's one row: a label is read, and what it decodes to under IDNA is not.
    assert outcomes["hostname"].failed == 23
    assert outcomes["hostname"].passed == 43


@pytest.mark.parametrize("name", sorted(set(LANGUAGES) | set(PREDICATES)))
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
    unread = {"properties": {"size": {"format": "uint8"}, "at": {"format": "uri"}}}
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
    with pytest.raises(ValueError, match="'uint128', 'uri': no format read here, which are date,"):
        compile_schema({}, assert_format=["uri", "uint8", "uint128"])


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


def test_a_format_it_does_not_read_is_refused_when_it_asserts():
    with pytest.raises(Unsupported, match="format"):
        compile_schema({"format": "uri"}, assert_format=True)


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


def test_a_predicate_is_exact_and_opaque_to_a_relation():
    time = compile_schema({"type": "string", "format": "time"}, assert_format=True)
    assert time.is_valid("12:00:00Z")
    assert not time.is_valid("noon")
    assert compile_schema({"type": "string"}).relation_to(time) == "undecided"


@pytest.mark.parametrize(
    ("text", "admitted"),
    [
        ("12:00:00+00:59", True),
        ("12:00:00+00:60", False),
        ("12:00:00-23:59", True),
        ("12:00:00+24:00", False),
        ("23:59:60Z", True),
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
    assert PREDICATES["time"](text) is admitted


def test_a_hostname_is_at_most_253_characters():
    longest = ".".join(["a" * 63, "b" * 63, "c" * 63, "d" * 61])
    assert len(longest) == 253
    assert PREDICATES["hostname"](longest)
    assert not PREDICATES["hostname"](longest + "d")


@pytest.mark.parametrize("domain", ["x1.2.3.4]", "[1.2.3.4x"])
def test_an_address_literal_is_in_two_brackets(domain: str):
    assert PREDICATES["email"]("a@[1.2.3.4]")
    assert not PREDICATES["email"](f"a@{domain}")


def test_a_tool_reads_it_too():
    spec = {
        "name": "t",
        "inputSchema": {"type": "object", "properties": {"on": {"format": "date"}}},
    }
    assert read_tool(spec).arguments.is_valid({"on": "soon"})
    assert not read_tool(spec, assert_format=True).arguments.is_valid({"on": "soon"})
    assert read_tool(spec, assert_format=True).arguments.is_valid({"on": "2024-02-29"})
    assert not read_tool(spec, assert_format=True).arguments.is_valid({"on": "2023-02-29"})
