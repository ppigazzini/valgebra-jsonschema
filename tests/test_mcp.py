"""What the Model Context Protocol asks of a schema reader, and what its authors emit."""

from __future__ import annotations

import datetime as dt
import re
import uuid
from typing import Literal, Optional

import pytest
from pydantic import BaseModel, Field

from valgebra_jsonschema import (
    Unsupported,
    UnsupportedDialect,
    compile_schema,
    read_tool,
)
from valgebra_jsonschema import mcp as mcp_module


class TestDialects:
    @pytest.mark.parametrize(
        "uri",
        [
            "http://json-schema.org/draft-03/schema#",
            "https://example.com/my-dialect",
            "https://json-schema.org/draft/2019-09/hyper-schema",
        ],
    )
    def test_an_unsupported_dialect_fails_saying_so(self, uri):
        with pytest.raises(UnsupportedDialect, match="this dialect is not supported"):
            compile_schema({"$schema": uri, "type": "object"})

    def test_a_dialect_error_is_a_refusal_a_caller_already_catches(self):
        assert issubclass(UnsupportedDialect, Unsupported)

    def test_no_schema_keyword_is_draft_2020_12(self):
        # `prefixItems` asserts in 2020-12, and an array `items` is refused there.
        tuple_of_one = compile_schema({"prefixItems": [{"type": "string"}]})
        assert not tuple_of_one.is_valid([1])
        with pytest.raises(Unsupported):
            compile_schema({"items": [{"type": "string"}]})

    def test_draft_07_is_the_spec_s_example_of_a_declared_dialect(self):
        declared = {
            "$schema": "http://json-schema.org/draft-07/schema#",
            "items": [{"type": "string"}],
        }
        assert not compile_schema(declared).is_valid([1])
        assert compile_schema(declared).is_valid(["a", 1])

    @pytest.mark.parametrize("end", ["", "#"])
    def test_draft_2019_09_reads_its_own_words(self, end):
        uri = f"https://json-schema.org/draft/2019-09/schema{end}"
        array = {"$schema": uri, "items": [{"type": "string"}], "additionalItems": False}
        assert compile_schema(array).is_valid(["a"])
        assert not compile_schema(array).is_valid(["a", 1])
        recursive = {
            "$schema": uri,
            "$recursiveAnchor": True,
            "type": "object",
            "properties": {"next": {"$recursiveRef": "#"}},
            "additionalProperties": False,
        }
        assert compile_schema(recursive).is_valid({"next": {"next": {}}})
        assert not compile_schema(recursive).is_valid({"next": {"other": 1}})
        # A `$ref` keeps its siblings from 2019-09 on, where draft-07 drops them.
        sibling = {
            "$schema": uri,
            "$defs": {"a": {"type": "integer"}},
            "$ref": "#/$defs/a",
            "minimum": 3,
        }
        assert not compile_schema(sibling).is_valid(2)
        assert compile_schema(sibling).is_valid(3)

    def test_a_recursive_reference_elsewhere_is_refused(self):
        uri = "https://json-schema.org/draft/2019-09/schema"
        with pytest.raises(Unsupported, match="recursiveRef"):
            compile_schema({"$schema": uri, "$recursiveRef": "other"})

    def test_a_network_reference_is_not_dereferenced(self):
        with pytest.raises(Unsupported, match=r"\$ref"):
            compile_schema({"$ref": "https://example.com/schema.json"})


_ARGUMENTS = {
    "type": "object",
    "properties": {"location": {"type": "string"}},
    "required": ["location"],
}


class TestTool:
    def test_a_tool_reads_as_its_two_contracts(self):
        tool = read_tool(
            {
                "name": "get_weather",
                "inputSchema": _ARGUMENTS,
                "outputSchema": {"type": "number"},
            }
        )
        assert tool.name == "get_weather"
        assert tool.arguments.is_valid({"location": "Paris"})
        assert not tool.arguments.is_valid({})
        assert tool.result is not None
        assert tool.result.is_valid(21.5)
        assert not tool.result.is_valid("warm")

    def test_an_output_schema_is_optional_and_may_be_any_schema(self):
        assert read_tool({"name": "t", "inputSchema": _ARGUMENTS}).result is None
        listed = read_tool(
            {"name": "t", "inputSchema": _ARGUMENTS, "outputSchema": {"type": "array"}}
        )
        assert listed.result is not None
        assert listed.result.is_valid([])

    def test_a_tool_with_no_parameters_is_an_object_schema(self):
        none = read_tool(
            {"name": "t", "inputSchema": {"type": "object", "additionalProperties": False}}
        )
        assert none.arguments.is_valid({})
        assert not none.arguments.is_valid({"a": 1})

    @pytest.mark.parametrize(
        ("spec", "said"),
        [
            ({"name": "t"}, "tool 't' has no inputSchema"),
            ({"name": "t", "inputSchema": {"type": "string"}}, "names no object"),
            ({"name": "t", "inputSchema": True}, "names no object"),
            (
                {"inputSchema": {"type": "object"}},
                "a tool's name is a string, and this one is None",
            ),
        ],
    )
    def test_a_tool_that_names_no_object_is_refused(self, spec, said):
        with pytest.raises(Unsupported, match=re.escape(said)):
            read_tool(spec)

    def test_both_contracts_assert_a_format_where_asked(self):
        spec = {
            "name": "t",
            "inputSchema": {"type": "object"},
            "outputSchema": {"type": "string", "format": "date"},
        }
        annotated = read_tool(spec).result
        assert annotated is not None
        assert annotated.is_valid("soon")
        asserted = read_tool(spec, assert_format=True).result
        assert asserted is not None
        assert not asserted.is_valid("soon")
        assert asserted.is_valid("2024-02-29")

    def test_a_named_root_names_an_object(self):
        # zod's named schema: a draft-07 document whose root is a bare reference.
        named = {
            "$schema": "http://json-schema.org/draft-07/schema#",
            "$ref": "#/definitions/Args",
            "definitions": {"Args": {"type": "object", "required": ["a"]}},
        }
        tool = read_tool({"name": "t", "inputSchema": named})
        assert tool.arguments.is_valid({"a": 1})
        assert not tool.arguments.is_valid({})

    def test_a_chain_of_bare_references_names_the_object_it_ends_at(self):
        # The root and seven definitions each a bare reference to the next, the eighth an object.
        defs: dict[str, object] = {f"d{k}": {"$ref": f"#/$defs/d{k + 1}"} for k in range(1, 8)}
        defs["d8"] = {"type": "object", "required": ["a"]}
        tool = read_tool({"name": "t", "inputSchema": {"$ref": "#/$defs/d1", "$defs": defs}})
        assert tool.arguments.is_valid({"a": 1})
        assert not tool.arguments.is_valid({})

    def test_a_root_typed_object_beside_a_reference_names_an_object(self):
        # A `$ref` is an applicator its siblings meet (draft 2020-12, section 8.2.3.1), so a root
        # naming `type: "object"` beside one is an object schema, as the same set through `allOf`
        # is. A root typed otherwise beside a reference to an object names none.
        defs = {"$defs": {"Q": {"type": "object", "properties": {"q": {"type": "string"}}}}}
        for root in (
            {"$ref": "#/$defs/Q", **defs},
            {"type": "object", "$ref": "#/$defs/Q", **defs},
            {"type": "object", "allOf": [{"$ref": "#/$defs/Q"}], **defs},
        ):
            tool = read_tool({"name": "search", "inputSchema": root})
            assert tool.arguments.is_valid({"q": "x"})
            assert not tool.arguments.is_valid({"q": 1})
        with pytest.raises(Unsupported, match="names no object"):
            read_tool(
                {"name": "search", "inputSchema": {"type": "string", "$ref": "#/$defs/Q", **defs}}
            )

    def test_an_unsupported_dialect_in_either_contract_fails(self):
        wrong = {"$schema": "https://example.com/mine", "type": "object"}
        with pytest.raises(UnsupportedDialect):
            read_tool({"name": "t", "inputSchema": wrong})
        with pytest.raises(UnsupportedDialect):
            read_tool({"name": "t", "inputSchema": _ARGUMENTS, "outputSchema": wrong})


class Address(BaseModel):
    city: str = Field(min_length=1)
    tags: set[str] = Field(default_factory=set)


class Order(BaseModel):
    id: uuid.UUID
    placed: dt.datetime
    status: Literal["open", "closed"]
    total: float = Field(ge=0)
    quantity: int = Field(ge=1, le=100)
    note: Optional[str] = None  # noqa: UP045 - the spelling pydantic emits a null branch for
    address: Address
    parent: Optional[Order] = None  # noqa: UP045 - a recursion through `$defs`


def _order(**changes):
    value = {
        "id": "7f8a1f50-0000-4000-8000-000000000000",
        "placed": "2026-01-02T03:04:05Z",
        "status": "open",
        "total": 1.5,
        "quantity": 2,
        "address": {"city": "Paris", "tags": ["a"]},
    }
    return {**value, **changes}


class TestWhatPydanticEmits:
    """What the Python SDK and FastMCP emit for a tool, read as it is written."""

    def test_the_model_compiles_and_agrees_with_the_model(self):
        emitted = Order.model_json_schema()
        compiled = compile_schema(emitted)
        for good in (_order(), _order(note=None), _order(note="x"), _order(parent=_order())):
            assert Order.model_validate(good)
            assert compiled.is_valid(good), good
        for bad in (
            _order(status="other"),
            _order(total=-1),
            _order(quantity=0),
            _order(quantity=101),
            _order(note=1),
            _order(address={"city": ""}),
            _order(parent={"id": "x"}),
        ):
            with pytest.raises(ValueError, match="validation error"):
                Order.model_validate(bad)
            assert not compiled.is_valid(bad), bad

    def test_format_is_an_annotation_the_default_leaves_unread(self):
        compiled = compile_schema(Order.model_json_schema())
        assert compiled.is_valid(_order(id="not a uuid"))


def test_a_chain_of_bare_references_names_an_object_however_long_it_runs():
    # The root and forty definitions each a bare reference to the next, the last an object.
    defs: dict[str, object] = {f"d{k}": {"$ref": f"#/$defs/d{k + 1}"} for k in range(1, 41)}
    defs["d41"] = {"type": "object", "required": ["a"]}
    tool = read_tool({"name": "t", "inputSchema": {"$ref": "#/$defs/d1", "$defs": defs}})
    assert tool.arguments.is_valid({"a": 1})
    assert not tool.arguments.is_valid({})


def test_a_chain_of_bare_references_meeting_one_twice_names_no_object():
    # `read_tool` compiles first, which refuses the cycle as not contractive, so no tool list
    # reaches the walk with one, and the call hands it one directly: the walk ends on it.
    cycle = {"$defs": {"a": {"$ref": "#/$defs/b"}, "b": {"$ref": "#/$defs/a"}}, "$ref": "#/$defs/a"}
    assert mcp_module._names_an_object(cycle) is False
    with pytest.raises(Unsupported, match="not contractive"):
        read_tool({"name": "t", "inputSchema": cycle})


def test_a_sibling_of_a_root_reference_is_read_as_the_dialect_reads_it():
    # Draft-07 drops a `$ref`'s siblings, so a root reference beside `type: "string"` names the
    # object it points to; draft 2019-09 keeps them, and the same root names none.
    draft7 = {
        "$schema": "http://json-schema.org/draft-07/schema#",
        "$ref": "#/definitions/Args",
        "type": "string",
        "definitions": {"Args": _ARGUMENTS},
    }
    tool = read_tool({"name": "t", "inputSchema": draft7})
    assert tool.arguments.is_valid({"location": "Paris"})
    assert not tool.arguments.is_valid({})
    draft2019 = {
        "$schema": "https://json-schema.org/draft/2019-09/schema",
        "$ref": "#/$defs/Args",
        "type": "string",
        "$defs": {"Args": _ARGUMENTS},
    }
    with pytest.raises(Unsupported, match="names no object"):
        read_tool({"name": "t", "inputSchema": draft2019})


@pytest.mark.parametrize(
    "root",
    [
        {"type": ["object"]},
        {"type": ["object"], "$ref": "#/$defs/Args", "$defs": {"Args": _ARGUMENTS}},
        {"$ref": "#/$defs/Args", "$defs": {"Args": {"type": ["object"]}}},
    ],
    ids=["alone", "beside-a-reference", "at-a-reference"],
)
def test_a_type_listing_object_alone_names_an_object(root):
    # A `type` listing one kind admits what the kind written alone does.
    tool = read_tool({"name": "t", "inputSchema": root})
    assert tool.arguments.is_valid({"location": "Paris"})
    assert not tool.arguments.is_valid([])


def test_an_id_beside_a_root_reference_leaves_it_bare():
    # An `$id` asserts nothing: it sets the base the reference resolves against.
    root = {
        "$id": "https://example.com/tool",
        "$ref": "#/$defs/Args",
        "$defs": {"Args": _ARGUMENTS},
    }
    tool = read_tool({"name": "t", "inputSchema": root})
    assert tool.arguments.is_valid({"location": "Paris"})
    assert not tool.arguments.is_valid({})


@pytest.mark.parametrize(
    "beside",
    [{"x-label": "args"}, {"$anchor": "root"}, {"$DEFS": {}}, {"$comment": "c", "title": "t"}],
    ids=["extension", "anchor", "unknown", "annotations"],
)
def test_a_root_reference_beside_keywords_asserting_nothing_names_its_object(beside):
    # A keyword the compiler does not read is no assertion, nor is an anchor or an annotation:
    # the root is a bare reference to the object schema, whatever of them stands beside it.
    defs = {"$defs": {"Args": {"type": "object", "required": ["a"]}}}
    tool = read_tool({"name": "t", "inputSchema": {"$ref": "#/$defs/Args", **defs, **beside}})
    assert tool.arguments.is_valid({"a": 1})
    assert not tool.arguments.is_valid({})


def test_a_root_reference_beside_an_assertion_names_no_object():
    # A bare reference is followed; one an assertion stands beside is a schema of its own, which
    # does not itself state its type.
    defs = {"$defs": {"Args": {"type": "object"}}}
    with pytest.raises(Unsupported, match="names no object"):
        read_tool(
            {"name": "t", "inputSchema": {"$ref": "#/$defs/Args", **defs, "minProperties": 1}}
        )


def test_a_chain_of_bare_references_through_an_embedded_resource_reads_its_own_defs():
    # The resource's `#/$defs/args` is its own object schema, as the compiled root reads it,
    # and not the root's string of the same name.
    inner = {"$id": "inner", "$ref": "#/$defs/args", "$defs": {"args": {"type": "object"}}}
    root = {"$ref": "inner", "$defs": {"inner": inner, "args": {"type": "string"}}}
    tool = read_tool({"name": "t", "inputSchema": root})
    assert tool.arguments.is_valid({})
    assert not tool.arguments.is_valid("s")
