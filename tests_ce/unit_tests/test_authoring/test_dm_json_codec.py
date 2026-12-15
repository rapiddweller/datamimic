# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

"""Schema, parser and workspace boundaries of the DM JSON codec."""

import json
from pathlib import Path, PurePosixPath

import pytest

from datamimic_ce.authoring.adapters.dm_json_codec import CeDmJsonCodec
from datamimic_ce.authoring.domain.dm_json import DmJsonDocumentV1


@pytest.fixture
def codec():
    return CeDmJsonCodec()


def test_schema_uses_ce_registry(codec):
    schema = codec.document_schema()
    nodes = schema["$defs"]["DmJsonNodeV1"]["discriminator"]["mapping"]
    assert "generate" in nodes and "echo" in nodes and "condition" in nodes
    assert "kafka" not in nodes and "redis" not in nodes
    assert (
        schema["$defs"]["DmJsonNode_GENERATE"]["properties"]["properties"]["oneOf"][0]["properties"]["traversal_limit"][
            "minimum"
        ]
        == 1
    )


@pytest.mark.parametrize("spelling", ["endpoint", "uri"])
@pytest.mark.parametrize("with_content", [False, True])
def test_content_alias_cannot_be_submitted_as_a_property(codec, spelling, with_content):
    from pydantic import BaseModel, Field

    from datamimic_ce.authoring.adapters.catalog import CeDslCatalog
    from datamimic_ce.authoring.domain.capabilities import CapabilityDomain
    from datamimic_ce.authoring.domain.dm_json import DmJsonCodecError
    from datamimic_ce.engine.dsl.api import ElementContentMode, ElementContentModeKind
    from datamimic_ce.engine.dsl.model.registry import (
        ElementDefinition,
        register_element_extension,
        unregister_element_extension,
    )

    class Extension(BaseModel):
        endpoint: str | None = Field(default=None, alias="uri")
        label: str

    mode = ElementContentMode(ElementContentModeKind.URI, ("uri",))
    register_element_extension(ElementDefinition("link", Extension, None, content_modes=(mode,)))
    try:
        capability = CeDslCatalog(codec).snapshot().capability(CapabilityDomain.ELEMENT, "link").capability
        assert [field.name for field in capability.attributes] == ["label"]
        assert set(capability.properties_schema["properties"]) == {"label"}
        uri = ' uri="first.xml"' if with_content else ""
        document = codec.decompile(
            '<setup><generate name="rows" count="1"><while condition="False">'
            f'<link label="item"{uri}/></while></generate></setup>'
        )
        assert codec.compile(document).document == document
        raw = document.model_dump(mode="json")
        raw["root"]["children"][0]["children"][0]["children"][0]["properties"][spelling] = "second.xml"
        with pytest.raises(DmJsonCodecError, match="through content") as error:
            codec.compile(DmJsonDocumentV1.model_validate(raw))
        assert error.value.path == ("root", "children", 0, "children", 0, "children", 0, "properties")
    finally:
        unregister_element_extension("link")


def test_descriptor_relative_in_memory_parser(tmp_path):
    from datamimic_ce.engine.dsl.api import DescriptorParser

    descriptor = tmp_path / "logical.xml"
    seen = []

    def loader(path, environment):
        seen.append((path, environment))
        return {}

    xml = (
        '<setup><database id="db" dbms="postgresql"/><generate name="x" count="'
        '1"><key name="id" constant="1"/></generate></setup>'
    )
    descriptor.write_text(xml)
    file_result = DescriptorParser.parse(descriptor, {}, "development", profile_loader=loader)
    descriptor.unlink()
    inline_result = DescriptorParser.parse_xml(xml, descriptor, {}, "development", profile_loader=loader)
    assert type(inline_result) is type(file_result)
    assert seen == [(tmp_path, "local"), (tmp_path, "local")]
    assert not descriptor.exists()


def test_schema_accepts_canonical_document_and_rejects_bad_root(codec):
    from jsonschema import Draft202012Validator

    schema = codec.document_schema()
    Draft202012Validator.check_schema(schema)
    validator = Draft202012Validator(schema)
    document = codec.decompile('<setup><generate name="x" count="1"><key name="id" constant="1"/></generate></setup>')
    validator.validate(document.model_dump(mode="json"))
    assert list(
        validator.iter_errors({"version": "1", "root": {"kind": "key", "properties": {"name": "id", "constant": "1"}}})
    )


def test_workspace_validator_uses_logical_path_and_never_writes(tmp_path):
    from datamimic_ce.authoring.adapters.validator import CeDescriptorValidator
    from datamimic_ce.authoring.adapters.workspace import AuthoringWorkspaceContext

    context = AuthoringWorkspaceContext(tmp_path, PurePosixPath("nested/logical.xml"))
    validator = CeDescriptorValidator(context, profile_loader=lambda path, environment: {})
    assert validator.validate('<setup><generate name="x" count="1"><key name="id" constant="1"/></generate></setup>').ok
    failed = validator.validate(
        '<setup><generate name="x" count="1"><key name="id" type="not-a-type"/></generate></setup>'
    )
    assert not failed.ok
    [parser] = [item for item in failed.diagnostics if item.code == "I605"]
    assert "nested/logical.xml" in parser.path
    assert str(tmp_path) not in failed.model_dump_json()
    assert list(tmp_path.iterdir()) == []


def test_workspace_rechecks_symlink_containment(tmp_path, require_symlinks):
    from datamimic_ce.authoring.adapters.validator import CeDescriptorValidator
    from datamimic_ce.authoring.adapters.workspace import AuthoringWorkspaceContext

    context = AuthoringWorkspaceContext(tmp_path, PurePosixPath("sub/logical.xml"))
    (tmp_path / "sub").symlink_to(tmp_path.parent, target_is_directory=True)
    validator = CeDescriptorValidator(context, profile_loader=lambda path, environment: {})
    assert not validator.validate("<setup/>").ok
    with pytest.raises(ValueError):
        context.resolve_descriptor_path(PurePosixPath("../outside.xml"))


def test_shared_frozen_ee_codec_goldens(codec):
    fixtures = json.loads((Path(__file__).parent / "fixtures" / "dm_json_codec_goldens.json").read_text())
    assert len(fixtures) == 5
    for name, golden in fixtures.items():
        document = DmJsonDocumentV1.model_validate(golden["document"])
        compiled = codec.compile(document)
        assert compiled.xml == golden["xml"], name
        assert compiled.document.model_dump(mode="json") == golden["document"], name
        assert codec.decompile(golden["xml"]).model_dump(mode="json") == golden["document"], name


def test_codec_compile_does_not_certify_parser_validity(tmp_path, codec):
    from datamimic_ce.authoring.adapters.validator import CeDescriptorValidator
    from datamimic_ce.authoring.adapters.workspace import AuthoringWorkspaceContext

    document = codec.decompile('<setup><generate count="1"><key name="id" constant="1"/></generate></setup>')
    xml = codec.compile(document).xml
    validator = CeDescriptorValidator(AuthoringWorkspaceContext(tmp_path), profile_loader=lambda path, environment: {})
    assert not validator.validate(xml).ok


def test_parser_errors_carry_logical_descriptor_path(tmp_path):
    from datamimic_ce.engine.dsl.api import DescriptorParser
    from datamimic_ce.errors.base import ParserValidationError

    with pytest.raises(ParserValidationError) as error:
        DescriptorParser.parse_xml(
            '<setup><generate name="x" count="1"><key name="id" type="bad"/></generate></setup>',
            tmp_path / "not-written.xml",
            {},
            "development",
            profile_loader=lambda path, env: {},
            logical_descriptor_path="nested/project.xml",
        )
    assert error.value.location.descriptor_path == "nested/project.xml"
    assert error.value.validation_errors


def test_extension_scalar_is_converted_once_per_direction(codec):
    from typing import Annotated

    from pydantic import BaseModel, BeforeValidator

    from datamimic_ce.engine.dsl.model.registry import (
        ElementDefinition,
        register_element_extension,
        unregister_element_extension,
    )

    seen = []

    def observe(value: str) -> str:
        seen.append(value)
        return value

    class Extension(BaseModel):
        label: Annotated[str, BeforeValidator(observe)]

    register_element_extension(ElementDefinition("labelled", Extension, None))
    try:
        document = codec.decompile(
            '<setup><generate name="orders" count="1"><while condition="False">'
            '<labelled label="orders"/></while></generate></setup>'
        )
        assert seen == ["orders"]
        seen.clear()
        assert codec.compile(document).document == document
        # The second conversion reads the serialized XML used for the semantic hash.
        assert seen == ["orders", "orders"]
    finally:
        unregister_element_extension("labelled")
