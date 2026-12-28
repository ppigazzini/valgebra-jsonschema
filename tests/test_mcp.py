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
    dialect,
    read_tool,
)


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

    @pytest.mark.parametrize("scheme", ["http", "https"])
    @pytest.mark.parametrize("draft", ["draft/2020-12", "draft/2019-09", "draft-07", "draft-06"])
    def test_an_empty_fragment_names_the_same_draft(self, scheme, draft):
        # A `contains` of a draft past 07 evaluates its items, and one before 2019-09 none.
        held = {"contains": {"type": "string"}, "items": {"type": ["string", "integer"]}}
        read = []
        for end in ("", "#"):
            uri = f"{scheme}://json-schema.org/{draft}/schema{end}"
            schema = {"$schema": uri, "allOf": [held], "minProperties": 1}
            part = {"$defs": {"p": {"$id": "p", "$schema": uri, **held}}, "$ref": "p"}
            supplied = compile_schema({"$ref": "urn:x"}, documents={"urn:x": schema})
            read.append([compile_schema(schema), compile_schema(part), supplied])
        assert read[0] == read[1]
        assert read[0][0] == read[0][2]

    @pytest.mark.parametrize("end", ["", "#"])
    def test_an_empty_fragment_names_the_draft_of_a_resource_inside_an_older_one(self, end):
        # `prefixItems` is no keyword of draft-07, which reads it as an annotation.
        this = f"https://json-schema.org/draft/2020-12/schema{end}"
        part = {"$id": "p", "$schema": this, "prefixItems": [{"type": "string"}]}
        older = "http://json-schema.org/draft-07/schema#"
        s = compile_schema({"$schema": older, "definitions": {"p": part}, "allOf": [{"$ref": "p"}]})
        assert s.is_valid(["a"])
        assert not s.is_valid([1])
        # The draft's own meta-schema registers no keyword, wherever a caller holds it.
        assert dialect({"$schema": this}, {this.rstrip("#"): {"$vocabulary": {}}}, {}) is None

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
#: What `read_tool` says of an `inputSchema` whose root does not state `type: "object"` itself,
#: a pattern holding no character a pattern reads apart.
_UNSTATED = 'whose root does not state type: "object"'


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
            ({"name": "t", "inputSchema": {"type": "string"}}, _UNSTATED),
            ({"name": "t", "inputSchema": True}, _UNSTATED),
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

    def test_a_root_typed_object_beside_a_reference_names_an_object(self):
        # A `$ref` is an applicator its siblings meet (draft 2020-12, section 8.2.3.1), so a root
        # stating `type: "object"` beside one is an object schema, as the same set through
        # `allOf` is. A root typed otherwise beside a reference to an object names none.
        defs = {"$defs": {"Q": {"type": "object", "properties": {"q": {"type": "string"}}}}}
        for root in (
            {"type": "object", "$ref": "#/$defs/Q", **defs},
            {"type": "object", "allOf": [{"$ref": "#/$defs/Q"}], **defs},
        ):
            tool = read_tool({"name": "search", "inputSchema": root})
            assert tool.arguments.is_valid({"q": "x"})
            assert not tool.arguments.is_valid({"q": 1})
        with pytest.raises(Unsupported, match=_UNSTATED):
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


#: The schema object `Args`, which requires `a`, under each keyword that names a definition.
_ARGS = {"type": "object", "required": ["a"]}
_DRAFT7 = "http://json-schema.org/draft-07/schema#"
_CHAINED = {f"d{k}": {"$ref": f"#/$defs/d{k + 1}"} for k in range(1, 41)} | {"d41": _ARGS}


@pytest.mark.parametrize(
    ("root", "member", "other"),
    [
        (
            {"$schema": _DRAFT7, "$ref": "#/definitions/Args", "definitions": {"Args": _ARGS}},
            {"a": 1},
            {},
        ),
        ({"$ref": "#/$defs/d1", "$defs": _CHAINED}, {"a": 1}, {}),
        (
            {"$id": "https://example.com/tool", "$ref": "#/$defs/Args", "$defs": {"Args": _ARGS}},
            {"a": 1},
            {},
        ),
        ({"$ref": "#/$defs/Args", "$defs": {"Args": _ARGS}, "x-label": "args"}, {"a": 1}, {}),
        ({"$ref": "#/$defs/Args", "$defs": {"Args": _ARGS}, "$anchor": "root"}, {"a": 1}, {}),
        ({"$ref": "#/$defs/Args", "$defs": {"Args": _ARGS}, "$comment": "c"}, {"a": 1}, {}),
        (
            {"$ref": "#/$defs/Args", "$defs": {"Args": _ARGS}, "minProperties": 2},
            {"a": 1, "b": 2},
            {"a": 1},
        ),
        (
            {
                "$ref": "inner",
                "$defs": {
                    "inner": {"$id": "inner", "$ref": "#/$defs/args", "$defs": {"args": _ARGS}},
                    "args": {"type": "string"},
                },
            },
            {"a": 1},
            {},
        ),
        ({"type": ["object"]}, {}, []),
        ({"type": ["object"], "$ref": "#/$defs/Args", "$defs": {"Args": _ARGS}}, {"a": 1}, {}),
        ({"$ref": "#/$defs/Args", "$defs": {"Args": {"type": ["object"]}}}, {}, []),
        (
            {
                "$schema": _DRAFT7,
                "$ref": "#/definitions/Args",
                "type": "string",
                "definitions": {"Args": _ARGS},
            },
            {"a": 1},
            {},
        ),
        (
            {
                "$schema": "https://json-schema.org/draft/2019-09/schema",
                "$ref": "#/$defs/Args",
                "type": "string",
                "$defs": {"Args": _ARGS},
            },
            {"a": 1},
            {},
        ),
    ],
    ids=[
        "named-draft-07",
        "a-chain-of-forty-one",
        "an-id-beside",
        "an-extension-beside",
        "an-anchor-beside",
        "an-annotation-beside",
        "an-assertion-beside",
        "through-an-embedded-resource",
        "a-type-list",
        "a-type-list-beside",
        "a-type-list-at-the-target",
        "a-string-beside-in-draft-07",
        "a-string-beside-in-draft-2019-09",
    ],
)
def test_a_root_that_does_not_state_type_object_itself_is_refused_as_the_sdk_client_refuses_it(
    root, member, other
):
    # The protocol's schema gives `inputSchema` the literal `type: "object"` (MCP 2026-07-28,
    # `Tool.inputSchema`), and the SDK client refuses a listing holding a bare `$ref` root or a
    # `type` list. Each root here compiles, and the same root stating the literal is read as its
    # dialect reads what stands beside it: draft-07 drops a `$ref`'s siblings, so a root naming
    # a definition holds what the definition holds, and 2019-09 and 2020-12 meet them.
    compile_schema(root)
    with pytest.raises(Unsupported, match=_UNSTATED):
        read_tool({"name": "t", "inputSchema": root})
    tool = read_tool({"name": "t", "inputSchema": {**root, "type": "object"}})
    assert tool.arguments.is_valid(member)
    assert not tool.arguments.is_valid(other)


def test_a_cycle_of_references_is_refused_before_the_root_is_read():
    # `read_tool` compiles first, which refuses the cycle whatever the root states beside it.
    cycle = {"$defs": {"a": {"$ref": "#/$defs/b"}, "b": {"$ref": "#/$defs/a"}}, "$ref": "#/$defs/a"}
    for root in (cycle, {**cycle, "type": "object"}):
        with pytest.raises(Unsupported, match="reaches itself at one instance"):
            read_tool({"name": "t", "inputSchema": root})
