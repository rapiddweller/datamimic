# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

"""A named expectation reference carries that kind's schema, not the whole expectation union (#841)."""

import json

import pytest
from jsonschema import Draft202012Validator
from pydantic import TypeAdapter
from typer.testing import CliRunner

from datamimic_ce.authoring import create_authoring_application
from datamimic_ce.authoring.adapters.catalog import _reachable_defs, _refs
from datamimic_ce.authoring.domain.expectations import ExpectationIntent
from datamimic_ce.authoring.domain.reference import AuthoringVariantReference
from datamimic_ce.authoring.domain.requests import ReferenceRequest, ReferenceTopic
from datamimic_ce.interfaces.cli import app

_UNION = TypeAdapter(ExpectationIntent).json_schema()
_KINDS = tuple(sorted(_UNION["discriminator"]["mapping"]))
_NAMED_LINE_LIMIT = 400  # the full union was about 980 lines per kind


def _entry(name: str) -> AuthoringVariantReference:
    result = create_authoring_application().reference(ReferenceRequest(topic=ReferenceTopic.EXPECTATIONS, name=name))
    assert result.ok
    (entry,) = result.entries
    assert isinstance(entry, AuthoringVariantReference)
    return entry


def _unresolved(schema: dict) -> set[str]:
    prefix = "#/$defs/"
    return {ref for ref in _refs(schema) if ref[len(prefix) :] not in schema["$defs"]}


@pytest.mark.parametrize("kind", _KINDS)
def test_named_expectation_holds_only_its_own_closure(kind: str) -> None:
    entry = _entry(kind)
    schema = entry.json_schema
    own = _UNION["discriminator"]["mapping"][kind]
    assert schema["$ref"] == own
    assert own[len("#/$defs/") :] in schema["$defs"]
    assert not _unresolved(schema)  # complete: every reference resolves in the entry itself
    others = {ref[len("#/$defs/") :] for other, ref in _UNION["discriminator"]["mapping"].items() if other != kind}
    assert not others & set(schema["$defs"])  # minimal: no sibling kind
    assert len(schema["$defs"]) < len(_UNION["$defs"])
    assert len(json.dumps(entry.model_dump(mode="json"), indent=2).splitlines()) < _NAMED_LINE_LIMIT


@pytest.mark.parametrize("kind", _KINDS)
def test_pruned_schema_still_validates_its_usage_example(kind: str) -> None:
    entry = _entry(kind)
    Draft202012Validator(entry.json_schema).validate(entry.usage_example)


def test_listing_prunes_every_entry_and_names_every_kind() -> None:
    listing = create_authoring_application().reference(ReferenceRequest(topic=ReferenceTopic.EXPECTATIONS))
    assert tuple(entry.name for entry in listing.entries) == _KINDS
    for entry in listing.entries:
        assert entry.json_schema == _entry(entry.name).json_schema


@pytest.mark.parametrize("kind", _KINDS)
def test_named_expectation_has_cli_and_service_parity(kind: str) -> None:
    result = create_authoring_application().reference(ReferenceRequest(topic=ReferenceTopic.EXPECTATIONS, name=kind))
    cli = CliRunner().invoke(app, ["authoring", "reference", "--topic", "expectations", "--name", kind])
    assert cli.exit_code == 0, cli.stdout
    assert json.loads(cli.stdout) == result.model_dump(mode="json")


@pytest.mark.anyio
@pytest.mark.parametrize("kind", ["exact_count", "group_sum"])
async def test_named_expectation_has_mcp_and_service_parity(kind: str) -> None:
    fastmcp_client = pytest.importorskip("fastmcp.client")
    from datamimic_ce.interfaces.mcp.server import create_server

    result = create_authoring_application().reference(ReferenceRequest(topic=ReferenceTopic.EXPECTATIONS, name=kind))
    async with fastmcp_client.Client(create_server()) as client:
        call = await client.call_tool("datamimic_reference", {"topic": "expectations", "name": kind})
    assert json.loads(call.content[0].text) == result.model_dump(mode="json")


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


def test_reachable_defs_follows_nested_and_cyclic_references_and_drops_the_rest() -> None:
    defs = {
        "A": {"properties": {"b": {"$ref": "#/$defs/B"}, "list": {"items": {"anyOf": [{"$ref": "#/$defs/C"}]}}}},
        "B": {"properties": {"a": {"$ref": "#/$defs/A"}}},
        "C": {"type": "string"},
        "Other": {"type": "integer"},
    }
    assert set(_reachable_defs("#/$defs/A", defs)) == {"A", "B", "C"}


def test_negative_control_the_completeness_check_fails_on_a_dropped_definition() -> None:
    schema = _entry("group_sum").json_schema
    referenced = {ref[len("#/$defs/") :] for ref in _refs(schema["$defs"][schema["$ref"][len("#/$defs/") :]])}
    assert referenced, "group_sum references a shared definition"
    broken = {**schema, "$defs": {k: v for k, v in schema["$defs"].items() if k not in referenced}}
    assert _unresolved(broken)
    assert not _unresolved(schema)
