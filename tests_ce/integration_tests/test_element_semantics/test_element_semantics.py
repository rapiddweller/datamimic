# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

"""Follow the written and canonical forms of a source through Authoring and Build."""

from pathlib import Path, PurePosixPath

import pytest
from jsonschema import Draft202012Validator

from datamimic_ce.authoring import create_authoring_application
from datamimic_ce.authoring.contracts import (
    CapabilityDomain,
    CompileDocumentRequest,
    DecompileDocumentRequest,
    DmJsonDocumentV1,
    LintRequest,
    ReadyBuild,
    ReadyCompileDocument,
    ReadyDecompileDocument,
    RejectedCompileDocument,
)

ENTRY = PurePosixPath("datamimic.xml")


@pytest.mark.parametrize(
    ("declaration", "property_name"),
    [('count="2"', "traversal_count"), ('minCount="2" maxCount="2"', "traversal_limit")],
)
def test_iteration_round_trip_keeps_the_primary_key_and_ordered_source_rows(
    project_dir: Path, declaration: str, property_name: str
) -> None:
    app = create_authoring_application(project_dir, descriptor_path=ENTRY)
    path = project_dir / ENTRY
    xml = path.read_text(encoding="utf-8").replace('count="2"', declaration)
    assert "iterate" in app.capability(CapabilityDomain.ELEMENT, "generate").capability.aliases
    assert app.lint(LintRequest(xml=xml)).ok
    decoded = app.decompile_document(DecompileDocumentRequest(xml=xml, descriptor_path=ENTRY))
    assert isinstance(decoded, ReadyDecompileDocument)
    root = decoded.document.root
    assert root.properties["rng_seed"] == 17
    (orders,) = root.children
    assert orders.kind == "generate"
    assert orders.properties[property_name] == 2
    assert orders.children[0].kind == "id"

    compiled = app.compile_document(CompileDocumentRequest(document=decoded.document, descriptor_path=ENTRY))
    assert isinstance(compiled, ReadyCompileDocument)
    assert compiled.artifact.semantic_sha256 == decoded.semantic_sha256
    assert "<id " in compiled.artifact.compiled_xml
    for attribute in declaration.split():
        assert attribute in compiled.artifact.compiled_xml

    for source in (xml, compiled.artifact.compiled_xml):
        path.write_text(source, encoding="utf-8")
        result = create_authoring_application(project_dir, descriptor_path=ENTRY).build()
        assert isinstance(result, ReadyBuild)
        assert [(entity.name, entity.rows) for entity in result.evidence] == [
            ("orders", ({"code": "A", "order_no": 1}, {"code": "B", "order_no": 2}))
        ]


def test_source_requirement_depends_on_the_written_element(project_dir: Path) -> None:
    app = create_authoring_application(project_dir, descriptor_path=ENTRY)
    xml = (
        (project_dir / ENTRY)
        .read_text(encoding="utf-8")
        .replace(' source="data/orders.ent.csv" distribution="ordered" count="2" columns="code"', ' count="2"')
    )
    lint = app.lint(LintRequest(xml=xml))
    assert not lint.ok
    assert any(
        d.rule == "DM203" and "/setup/iterate" in d.path and d.location and d.location.line == 2
        for d in lint.diagnostics
    )
    assert app.decompile_document(DecompileDocumentRequest(xml=xml, descriptor_path=ENTRY)).outcome == "rejected"
    assert app.lint(LintRequest(xml=xml.replace("iterate", "generate"))).ok


@pytest.mark.parametrize(
    ("value", "count_valid", "limit_valid"),
    [
        (-1, False, False),
        (0, True, False),
        (1, True, True),
        (2.0, True, True),
        (1.5, False, False),
        (True, False, False),
        (False, False, False),
        ("2", False, False),
        ("", False, False),
        ("{row_count}", True, False),
    ],
)
def test_traversal_contract_agrees_with_public_compile(
    project_dir: Path, value: int | float | str | bool, count_valid: bool, limit_valid: bool
) -> None:
    app = create_authoring_application(project_dir, descriptor_path=ENTRY)
    xml = (project_dir / ENTRY).read_text(encoding="utf-8")
    decoded = app.decompile_document(DecompileDocumentRequest(xml=xml, descriptor_path=ENTRY))
    assert isinstance(decoded, ReadyDecompileDocument)
    schema = app.capability(CapabilityDomain.ELEMENT, "generate").capability.properties_schema
    validator = Draft202012Validator(schema)
    for name, valid in (("traversal_count", count_valid), ("traversal_limit", limit_valid)):
        document = decoded.document.model_dump(mode="json")
        properties = document["root"]["children"][0]["properties"]
        del properties["traversal_count"]
        properties[name] = value
        assert validator.is_valid(properties) is valid
        result = app.compile_document(
            CompileDocumentRequest(document=DmJsonDocumentV1.model_validate(document), descriptor_path=ENTRY)
        )
        if valid:
            assert isinstance(result, ReadyCompileDocument)
        else:
            assert isinstance(result, RejectedCompileDocument)
            assert result.diagnostics[0].path == ("root", "children", 0, "properties", name)
