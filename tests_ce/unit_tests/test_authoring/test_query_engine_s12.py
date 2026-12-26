# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

"""Check field queries and single-element edits on the S12 project."""

from __future__ import annotations

import json
import math
import shutil
from hashlib import sha256
from pathlib import Path, PurePosixPath

import pytest
from typer.testing import CliRunner

from datamimic_ce.authoring import create_authoring_application, open_model_inspection
from datamimic_ce.authoring.contracts import (
    ElementEditOutcome,
    ElementEditRequest,
    FieldImpactOutcome,
    ReadyBuild,
    ReadyWithGapsBuild,
)
from datamimic_ce.interfaces.cli import app

S12_DIR = Path(__file__).resolve().parents[2] / "scenarios" / "s12_personnel_approvals"
RAW_S12_CORE_TOKENS = 10_965


def _snapshot(root: Path) -> dict[Path, bytes]:
    return {path: path.read_bytes() for path in sorted(root.rglob("*")) if path.is_file()}


def _sha256_file(path: Path) -> str:
    return sha256(path.read_bytes()).hexdigest()


def test_s12_field_impact_finds_full_chain_and_stays_compact_and_read_only(tmp_path: Path) -> None:
    project = tmp_path / "s12"
    shutil.copytree(S12_DIR, project)
    before = _snapshot(project)

    result = open_model_inspection(project).field_impact("positions", "seats")
    assert _snapshot(project) == before
    assert result.outcome == FieldImpactOutcome.PARTIAL
    assert result.declaration is not None
    assert (result.declaration.location.file, result.declaration.location.line) == ("model/10_prepare.xml", 67)

    direct_sites = {(ref.file, ref.line, ref.element_tag) for ref in result.direct_xml_references}
    assert ("model/10_prepare.xml", 71, "assert") in direct_sites

    passthrough_files = {item.location.file for item in result.memstore_passthroughs}
    assert "model/20_suitability.xml" in passthrough_files
    assert "delivery/90_validate_output.xml" in passthrough_files
    plan_check = next(
        item
        for item in result.memstore_passthroughs
        if item.consumer_product == "plan_check" and item.source_product == "suitability"
    )
    assert any(ref.file == "delivery/90_validate_output.xml" and ref.line == 26 for ref in plan_check.direct_references)

    acceptance_hits = {(ref.product, ref.kind, ref.condition) for ref in result.acceptance_references}
    assert ("plan_check", "row_condition", "filled == seats") in acceptance_hits

    python_subscripts = {
        (ref.file, ref.line, ref.function) for ref in result.python_references if ref.kind == "subscript_read"
    }
    assert ("lib/staffing.scr.py", 277, "_shortages") in python_subscripts
    assert ("lib/staffing.scr.py", 306, "assign_seats") in python_subscripts

    unresolved_kinds = {(item.file, item.line, item.kind) for item in result.unresolved}
    assert ("datamimic.xml", 3, "unresolved_include") in unresolved_kinds
    assert ("lib/staffing.scr.py", 295, "dynamic_dict_key") in unresolved_kinds

    json_text = result.model_dump_json(exclude_none=True)
    estimated_tokens = math.ceil(len(json_text) / 4)
    assert estimated_tokens < RAW_S12_CORE_TOKENS

    cli = CliRunner().invoke(
        app,
        ["authoring", "field-impact", str(project), "--product", "positions", "--field-path", "seats"],
    )
    assert cli.exit_code == 0, cli.stdout
    assert json.loads(cli.stdout) == json.loads(result.model_dump_json())
    assert _snapshot(project) == before


def test_s12_edit_element_dry_run_apply_preserves_comments_and_baseline_build(tmp_path: Path) -> None:
    project = tmp_path / "s12"
    shutil.copytree(S12_DIR, project)
    target = project / "model/10_prepare.xml"
    original_lines = target.read_text(encoding="utf-8").splitlines()
    original_comments = (original_lines[1], original_lines[3], original_lines[12])
    original_assert_line = original_lines[70]
    assert "&lt;" in original_assert_line

    before = _snapshot(project)
    revision = _sha256_file(target)
    application = create_authoring_application(workspace_root=project)
    dry_request = ElementEditRequest(
        file="model/10_prepare.xml",
        expected_revision=revision,
        line=67,
        tag="key",
        name="seats",
        set_attributes={"script": "int(str(this.seats))"},
        dry_run=True,
    )
    dry_result = application.edit_element(dry_request)
    assert dry_result.outcome == ElementEditOutcome.DRY_RUN
    assert dry_result.dry_run is True
    assert '-        <key name="seats" script="int(this.seats)"/>' in dry_result.diff
    assert '+        <key name="seats" script="int(str(this.seats))"/>' in dry_result.diff
    assert _snapshot(project) == before

    cli = CliRunner().invoke(
        app,
        [
            "authoring",
            "edit-element",
            str(project),
            "--file",
            "model/10_prepare.xml",
            "--expected-revision",
            revision,
            "--line",
            "67",
            "--tag",
            "key",
            "--name",
            "seats",
            "--set",
            "script=int(str(this.seats))",
        ],
    )
    assert cli.exit_code == 0, cli.stdout
    applied = json.loads(cli.stdout)
    assert applied["outcome"] == ElementEditOutcome.APPLIED
    assert applied["previous_revision"] == revision
    assert applied["new_revision"] == _sha256_file(target)

    updated_lines = target.read_text(encoding="utf-8").splitlines()
    assert (updated_lines[1], updated_lines[3], updated_lines[12]) == original_comments
    assert updated_lines[70] == original_assert_line
    assert updated_lines[66] == '        <key name="seats" script="int(str(this.seats))"/>'

    build_result = application.build()
    assert isinstance(build_result, ReadyWithGapsBuild)
    assert len(build_result.diagnostics) == 7
    assert sum(item.rule == "DM214" for item in build_result.diagnostics) == 6
    assert build_result.coverage.unread_data_files == (PurePosixPath("scenario.json"),)
    assert any(item.path == ("coverage", "unread_data_files") for item in build_result.diagnostics)


def test_edit_element_clean_ready_project_preserves_comments_and_stays_ready(tmp_path: Path) -> None:
    (tmp_path / "acceptance").mkdir()
    entry = tmp_path / "datamimic.xml"
    entry.write_text(
        '<setup rngSeed="7">\n'
        "    <!-- keep top comment -->\n"
        '    <generate name="cities" count="3">\n'
        "        <!-- keep field comment -->\n"
        "        <key name=\"region\" values=\"('north', 'south')\"/>\n"
        "    </generate>\n"
        "</setup>\n",
        encoding="utf-8",
    )
    (tmp_path / "acceptance" / "build.json").write_text(
        json.dumps(
            {
                "version": "5.0",
                "expectations": [
                    {"kind": "exact_count", "subject": {"kind": "product", "product": "cities"}, "count": 3}
                ],
            }
        ),
        encoding="utf-8",
    )

    application = create_authoring_application(workspace_root=tmp_path)
    result = application.edit_element(
        ElementEditRequest(
            file="datamimic.xml",
            expected_revision=_sha256_file(entry),
            line=5,
            tag="key",
            name="region",
            set_attributes={"values": "('east', 'west')"},
        )
    )
    assert result.outcome == ElementEditOutcome.APPLIED
    text = entry.read_text(encoding="utf-8")
    assert "<!-- keep top comment -->" in text
    assert "<!-- keep field comment -->" in text
    assert "values=\"('east', 'west')\"" in text
    assert isinstance(application.build(), ReadyBuild)


def test_edit_element_negative_controls_write_nothing(tmp_path: Path) -> None:
    project = tmp_path / "s12"
    shutil.copytree(S12_DIR, project)
    target = project / "model/10_prepare.xml"
    before = _snapshot(project)
    revision = _sha256_file(target)
    application = create_authoring_application(workspace_root=project)

    stale = application.edit_element(
        ElementEditRequest(
            file="model/10_prepare.xml",
            expected_revision="0" * 64,
            line=67,
            tag="key",
            name="seats",
            set_attributes={"script": "int(str(this.seats))"},
        )
    )
    assert stale.outcome == ElementEditOutcome.CONFLICT
    assert _snapshot(project) == before

    bad_attr = application.edit_element(
        ElementEditRequest(
            file="model/10_prepare.xml",
            expected_revision=revision,
            line=67,
            tag="key",
            name="seats",
            set_attributes={"bogusAttr": "1"},
        )
    )
    assert bad_attr.outcome == ElementEditOutcome.REJECTED
    assert any(item.rule is not None for item in bad_attr.diagnostics)
    assert _snapshot(project) == before

    wrong_line = application.edit_element(
        ElementEditRequest(
            file="model/10_prepare.xml",
            expected_revision=revision,
            line=66,
            tag="key",
            name="seats",
            set_attributes={"script": "int(str(this.seats))"},
        )
    )
    assert wrong_line.outcome == ElementEditOutcome.REJECTED
    assert _snapshot(project) == before

    traversal = application.edit_element(
        ElementEditRequest(
            file="../outside.xml",
            expected_revision=revision,
            line=1,
            tag="key",
            set_attributes={"name": "x"},
        )
    )
    assert traversal.outcome == ElementEditOutcome.REJECTED
    assert _snapshot(project) == before


def test_edit_element_rejects_ambiguous_same_line_match(tmp_path: Path) -> None:
    entry = tmp_path / "datamimic.xml"
    entry.write_text(
        '<setup rngSeed="1"><generate name="rows" count="1">'
        '<key name="a" constant="1"/><key name="b" constant="2"/>'
        "</generate></setup>\n",
        encoding="utf-8",
    )
    before = _snapshot(tmp_path)
    result = create_authoring_application(workspace_root=tmp_path).edit_element(
        ElementEditRequest(
            file="datamimic.xml",
            expected_revision=_sha256_file(entry),
            line=1,
            tag="key",
            set_attributes={"constant": "9"},
        )
    )
    assert result.outcome == ElementEditOutcome.REJECTED
    assert "Ambiguous" in result.diagnostics[0].message
    assert _snapshot(tmp_path) == before


def test_field_impact_reports_dynamic_python_constructs_as_unresolved(tmp_path: Path) -> None:
    (tmp_path / "lib").mkdir()
    (tmp_path / "lib" / "helper.py").write_text(
        "import builtins\n"
        "def read_dynamic(row, key, extra):\n"
        "    a = getattr(row, key)\n"
        "    b = row[key]\n"
        "    c = row.get(key)\n"
        "    d = row.pop(key)\n"
        "    e = builtins.getattr(row, key)\n"
        "    f = {**extra}\n"
        "    return a, b, c, d, e, f\n",
        encoding="utf-8",
    )
    (tmp_path / "datamimic.xml").write_text(
        '<setup rngSeed="1">\n'
        '    <execute uri="lib/helper.py"/>\n'
        '    <generate name="items" count="2">\n'
        '        <key name="amount" constant="10"/>\n'
        "    </generate>\n"
        "</setup>\n",
        encoding="utf-8",
    )
    result = open_model_inspection(tmp_path).field_impact("items", "amount")
    assert result.outcome == FieldImpactOutcome.PARTIAL
    kinds = {(item.file, item.line, item.kind) for item in result.unresolved}
    assert ("lib/helper.py", 3, "dynamic_builtin") in kinds
    assert ("lib/helper.py", 4, "dynamic_subscript") in kinds
    assert ("lib/helper.py", 5, "dynamic_subscript") in kinds
    assert ("lib/helper.py", 6, "dynamic_subscript") in kinds
    assert ("lib/helper.py", 7, "dynamic_builtin") in kinds
    assert ("lib/helper.py", 8, "dynamic_dict_key") in kinds


def test_field_impact_detects_dict_and_get_reads_and_syntax_errors(tmp_path: Path) -> None:
    from datamimic_ce.authoring.domain.script_semantics import referenced_field_names

    assert "company_id" in referenced_field_names("other['company_id'] == 'C1'")
    assert "seats" in referenced_field_names("other.get('seats') == 1")

    s12_company = open_model_inspection(S12_DIR).field_impact("positions", "company_id")
    s12_plan_check = next(
        item
        for item in s12_company.memstore_passthroughs
        if item.consumer_product == "plan_check" and item.source_product == "suitability"
    )
    assert any(
        ref.file == "delivery/90_validate_output.xml" and ref.line == 30 for ref in s12_plan_check.direct_references
    )

    s12_approval = open_model_inspection(S12_DIR).field_impact("positions", "approval_id")
    s12_approval_pc = next(
        item
        for item in s12_approval.memstore_passthroughs
        if item.consumer_product == "plan_check" and item.source_product == "suitability"
    )
    assert any(
        ref.file == "delivery/90_validate_output.xml" and ref.line == 29 for ref in s12_approval_pc.direct_references
    )

    (tmp_path / "datamimic.xml").write_text(
        '<setup rngSeed="1">\n'
        '    <generate name="items" count="2">\n'
        '        <key name="seats" constant="1"/>\n'
        '        <assert condition="1 &lt;= this.seats and (" message="bad"/>\n'
        "    </generate>\n"
        "</setup>\n",
        encoding="utf-8",
    )
    bad = open_model_inspection(tmp_path).field_impact("items", "seats")
    assert bad.outcome == FieldImpactOutcome.PARTIAL
    assert any(
        item.file == "datamimic.xml" and item.line == 4 and item.kind == "opaque_expression" for item in bad.unresolved
    )


@pytest.mark.anyio
async def test_mcp_field_impact_and_gated_edit_element(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    Client = pytest.importorskip("fastmcp.client").Client
    from fastmcp import Context

    from datamimic_ce.interfaces.mcp.server import create_server

    monkeypatch.setattr(Context, "transport", property(lambda _: "stdio"))
    project = tmp_path / "s12"
    shutil.copytree(S12_DIR, project)
    target = project / "model/10_prepare.xml"
    revision = _sha256_file(target)

    async with Client(create_server()) as default_client:
        names = {tool.name for tool in await default_client.list_tools()}
        assert "datamimic_field_impact" in names
        assert "datamimic_edit_element" not in names
        resp = await default_client.call_tool(
            "datamimic_field_impact",
            {"project": str(project), "product": "positions", "field_path": "seats"},
        )
        payload = json.loads(resp.content[0].text)
        assert payload["outcome"] == "partial"
        assert payload["declaration"]["location"] == {"file": "model/10_prepare.xml", "line": 67}

        resp = await default_client.call_tool(
            "datamimic_field_lineage", {"project": str(project), "product": "positions", "field_path": "seats"}
        )
        payload = json.loads(resp.content[0].text)
        assert payload["outcome"] == "complete"
        assert any(origin["source"] == "data/entity/demand.ent.csv" for origin in payload["origins"])
        resp = await default_client.call_tool(
            "datamimic_field_lineage", {"project": str(project), "product": "positions", "field_path": "unproven"}
        )
        payload = json.loads(resp.content[0].text)
        assert payload["outcome"] == "partial"
        assert payload["unresolved"]
        assert not any(origin["kind"] == "file_source" for origin in payload["origins"])

    async with Client(create_server(workspace_root=project, enable_descriptor_editing=True)) as edit_client:
        names = {tool.name for tool in await edit_client.list_tools()}
        assert "datamimic_edit_element" in names
        resp = await edit_client.call_tool(
            "datamimic_edit_element",
            {
                "project": str(project),
                "request": {
                    "file": "model/10_prepare.xml",
                    "expected_revision": revision,
                    "line": 67,
                    "tag": "key",
                    "name": "seats",
                    "set_attributes": {"script": "int(str(this.seats))"},
                    "dry_run": True,
                },
            },
        )
        payload = json.loads(resp.content[0].text)
        assert payload["outcome"] == "dry_run"
        assert '+        <key name="seats" script="int(str(this.seats))"/>' in payload["diff"]


def test_s12_lineage_is_located_compact_and_does_not_write(tmp_path: Path) -> None:
    project = tmp_path / "s12"
    shutil.copytree(S12_DIR, project)
    before = _snapshot(project)
    inspection = open_model_inspection(project)
    seats = inspection.field_lineage("positions", "seats")
    assert seats.outcome == "complete"
    assert any(origin.source == "data/entity/demand.ent.csv" for origin in seats.origins)
    assert any(origin.location.line == 67 and origin.kind == "field" for origin in seats.origins)
    company = inspection.field_lineage("positions", "company_id")
    assert company.outcome == "partial"
    assert any(origin.source == "approvals" for origin in company.origins)
    assert any(origin.source == "data/entity/approvals.ent.csv" for origin in company.origins)
    assert company.unresolved
    policy = inspection.field_lineage("policy", "max_seats")
    assert any(origin.source == "conf/policy.properties" for origin in policy.origins)
    assert policy.unresolved
    assert inspection.field_lineage("missing", "id").outcome == "not_found"
    assert inspection.field_lineage("positions", "").outcome == "not_found"
    assert len(company.model_dump_json()) // 4 < RAW_S12_CORE_TOKENS
    cli = CliRunner().invoke(
        app, ["authoring", "field-lineage", str(project), "--product", "positions", "--field-path", "seats"]
    )
    assert cli.exit_code == 0, cli.stdout
    assert json.loads(cli.stdout) == json.loads(seats.model_dump_json())
    assert _snapshot(project) == before


def test_lineage_and_impact_review_controls(tmp_path: Path) -> None:
    entry = tmp_path / "datamimic.xml"
    entry.write_text("""<setup>
    <include uri="missing.xml"/>
    <execute uri="other.py"/>
    <execute uri="absent.py"/>
    <generate name="file" source="data.csv" columns="id"/>
    <generate name="p" count="1">
        <nestedKey name="address"><key name="city" script="'Berlin'"/></nestedKey>
        <key name="city_copy" script="this.address.city"/>
        <key name="external" script="other()"/>
        <key name="duplicate" script="1"/>
        <key name="duplicate" script="2"/>
    </generate>
    <generate name="repeated" count="1"><variable name="v" script="1"/><key name="x" script="v"/></generate>
    <generate name="repeated" count="1"><key name="x" script="v"/></generate>
</setup>""")
    (tmp_path / "other.py").write_text("def other():\n    return 7\n")
    inspection = open_model_inspection(tmp_path)
    unknown = inspection.field_lineage("file", "x")
    assert unknown.outcome == "partial"
    assert not any(origin.kind == "file_source" for origin in unknown.origins)
    assert unknown.unresolved
    external = inspection.field_lineage("p", "external")
    assert external.outcome == "partial"
    assert {origin.source for origin in external.origins if origin.kind == "python_helper"} == {"other.py"}
    city = inspection.field_lineage("p", "city_copy")
    assert any(origin.name == "address.city" for origin in city.origins)
    assert city.outcome == "partial"
    assert any(ref.name == "city_copy" for ref in inspection.field_impact("p", "address.city").direct_xml_references)
    for path in (".city", "city.", "address..city"):
        assert inspection.field_impact("p", path).outcome == "not_found"
        assert inspection.field_lineage("p", path).outcome == "not_found"
    assert inspection.field_impact("p", "duplicate").declaration is None
    assert inspection.field_lineage("p", "duplicate").outcome == "partial"
    repeated = inspection.model_overview("repeated", identify=True)
    second = repeated.products[1].declaration_id
    assert second is not None
    lineage = inspection.field_lineage("repeated", "x", declaration_id=second)
    assert lineage.outcome == "partial"
    assert not any(origin.kind == "variable" for origin in lineage.origins)
    impact = inspection.field_impact("repeated", "x", declaration_id=second)
    assert impact.outcome == "partial"
    assert impact.declaration is not None
    assert impact.declaration.field_id is not None
    assert not impact.direct_xml_references
    assert inspection.field_impact("missing", "x").outcome == "partial"


def test_lineage_limits_deep_and_repeated_dependencies(tmp_path: Path) -> None:
    fields = "\n".join(f'<key name="x{i}" script="this.x{i + 1}"/>' for i in range(500))
    variables = "\n".join(f'<variable name="v{i}" script="v{i - 1}+v{i - 1}"/>' for i in range(1, 25))
    (tmp_path / "datamimic.xml").write_text(
        f'<setup><generate name="p" count="1">{fields}<key name="x500" script="1"/>'
        f'<variable name="v0" script="1"/>{variables}<key name="result" script="v24"/></generate></setup>'
    )
    inspection = open_model_inspection(tmp_path)
    deep = inspection.field_lineage("p", "x0")
    assert deep.outcome == "partial"
    assert any("depth limit" in (gap.message or "") for gap in deep.unresolved)
    repeated = inspection.field_lineage("p", "result")
    assert len(repeated.origins) < 60


def test_field_evidence_is_scoped_to_the_element_even_on_one_line(tmp_path: Path) -> None:
    descriptor = tmp_path / "datamimic.xml"
    shutil.copyfile(Path(__file__).with_name("fixtures") / "query_same_line_fields.xml", descriptor)
    inspection = open_model_inspection(tmp_path)
    address = inspection.field_lineage("p", "address.city")
    assert [origin.expression for origin in address.origins if origin.expression] == ["1"]
    billing = inspection.field_lineage("p", "billing.city")
    assert [origin.expression for origin in billing.origins if origin.expression] == ["this.address.city", "1"]
    impact = inspection.field_impact("p", "address.city")
    assert [ref.expression for ref in impact.direct_xml_references] == ["this.address.city"]
    descriptor.write_text(descriptor.read_text().replace('script="1"', 'constant="1"'))
    literal = inspection.field_lineage("p", "address.city")
    assert not any(origin.expression for origin in literal.origins)


def test_properties_on_same_line_do_not_resolve_a_dynamic_include(tmp_path: Path) -> None:
    shutil.copyfile(Path(__file__).with_name("fixtures") / "query_same_line_includes.xml", tmp_path / "datamimic.xml")
    (tmp_path / "conf.properties").write_text("answer=42\n")
    result = open_model_inspection(tmp_path).field_lineage("p", "x")
    assert result.outcome == "partial"
    assert any(gap.code == "unknown_include" and gap.location and gap.location.line == 2 for gap in result.unresolved)


def test_missing_properties_and_inline_script_remain_located(tmp_path: Path) -> None:
    shutil.copyfile(Path(__file__).with_name("fixtures") / "query_unavailable.xml", tmp_path / "datamimic.xml")
    model = open_model_inspection(tmp_path)
    for product in ("p", "unknown"):
        lineage = model.field_lineage(product, "x")
        assert lineage.outcome == "partial"
        assert any(
            gap.code == "unreadable_properties" and gap.location and gap.location.line == 2
            for gap in lineage.unresolved
        )
    impact = model.field_impact("p", "x")
    assert any(gap.kind == "opaque_script" and gap.line == 3 for gap in impact.unresolved)


def test_impact_and_lineage_reject_stale_declaration_id(tmp_path: Path) -> None:
    from datamimic_ce.authoring.domain.model_overview import STALE_DECLARATION

    entry = tmp_path / "datamimic.xml"
    entry.write_text('<setup><generate name="orders" count="1"><key name="price" script="1"/></generate></setup>')
    inspection = open_model_inspection(tmp_path)
    declaration_id = inspection.model_overview("orders", identify=True).products[0].declaration_id
    assert declaration_id is not None
    assert inspection.field_impact("orders", "price", declaration_id=declaration_id).declaration is not None
    assert inspection.field_lineage("orders", "price", declaration_id=declaration_id).origins

    entry.write_text(entry.read_text().replace('script="1"', 'script="2"'))
    for query in (inspection.field_impact, inspection.field_lineage):
        stale = query("orders", "price", declaration_id=declaration_id)
        assert stale.outcome == "not_found"
        assert stale.diagnostics[0].code == "input"
        assert stale.diagnostics[0].message == STALE_DECLARATION

    entry.write_text("<setup>")
    for query in (inspection.field_impact, inspection.field_lineage):
        incomplete = query("orders", "price", declaration_id=declaration_id)
        assert incomplete.outcome == "partial"
        assert incomplete.diagnostics
        assert all(item.message != STALE_DECLARATION for item in incomplete.diagnostics)
