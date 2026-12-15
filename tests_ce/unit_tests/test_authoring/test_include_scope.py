# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

"""An included declaration can participate in several distinct executions."""

from hashlib import sha256
from pathlib import Path

import pytest

from datamimic_ce.authoring import create_authoring_application
from datamimic_ce.authoring.adapters.validator import CeDescriptorValidator
from datamimic_ce.authoring.adapters.workspace import AuthoringWorkspaceContext
from datamimic_ce.authoring.domain.requests import PROJECT_ENTRY_PATH, LintRequest
from datamimic_ce.engine.dsl.api import parse_xml_source

PROJECT = Path(__file__).parent / "fixtures" / "include_scope"


def test_repeated_steps_resolve_targets_in_each_callers_scope() -> None:
    workspace = AuthoringWorkspaceContext(PROJECT, PROJECT_ENTRY_PATH)
    validator = CeDescriptorValidator(workspace, profile_loader=workspace.load_connection_profile)
    _, graph = validator.validate_project((PROJECT / PROJECT_ENTRY_PATH).read_text())
    leaves = [step for step in graph.descriptors if step.uri == "leaf.xml"]
    assert [parse_xml_source(step.xml)[0].get("target") for step in leaves] == ["CSV", "JSON"]
    assert {step.sha256 for step in leaves} == {sha256((PROJECT / "leaf.xml").read_bytes()).hexdigest()}


def test_recursive_edge_stops_without_hiding_sibling_diagnostics(tmp_path: Path) -> None:
    (tmp_path / "outer.xml").write_text('<setup>\n<include uri="inner.xml"/></setup>')
    (tmp_path / "inner.xml").write_text('<setup>\n<include uri="outer.xml"/>\n<include uri="absent.xml"/></setup>')
    result = create_authoring_application(tmp_path, descriptor_path=PROJECT_ENTRY_PATH).lint(
        LintRequest(xml='<setup><include uri="outer.xml"/></setup>')
    )
    assert result.include_analysis_complete is False
    cycle = next(item for item in result.include_analysis_diagnostics if "cyclic" in item.message)
    assert cycle.location is not None
    assert cycle.location.file == "inner.xml"
    assert cycle.location.line == 2
    assert cycle.location.attribute == "uri"
    assert cycle.location.include_chain == ("datamimic.xml", "outer.xml")
    missing = next(item for item in result.include_analysis_diagnostics if item.code == "I201")
    assert missing.location is not None
    assert missing.location.include_chain == cycle.location.include_chain
    assert missing.location.file == "inner.xml"
    assert missing.location.line == 3


def test_lint_reads_each_step_once_per_invocation(monkeypatch: pytest.MonkeyPatch) -> None:
    reads = []
    original = AuthoringWorkspaceContext.read_resource_bytes

    def track(self, path, **kwargs):
        reads.append(path.name)
        return original(self, path, **kwargs)

    monkeypatch.setattr(AuthoringWorkspaceContext, "read_resource_bytes", track)
    app = create_authoring_application(PROJECT, descriptor_path=PROJECT_ENTRY_PATH)
    result = app.lint(LintRequest(xml=(PROJECT / PROJECT_ENTRY_PATH).read_text()))
    assert result.include_analysis_complete
    assert reads == ["a.properties", "middle.xml", "leaf.xml", "b.properties", "middle.xml", "leaf.xml"]


def test_nested_setup_uses_the_same_entry_relative_room_in_inspection_and_build() -> None:
    app = create_authoring_application(PROJECT.parent / "building_rooms", descriptor_path=PROJECT_ENTRY_PATH)
    (room,) = app.model_overview("rooms", identify=True).products
    assert room.location.file == "model/rooms.xml"
    assert room.declaration_id and room.include_sites
    assert [site.location.file for site in room.include_sites] == ["model/site.xml"]
    result = app.field_references("rooms", ("building_code",), declaration_id=room.declaration_id)
    assert result.declaration and result.declaration.location.file == room.location.file
    assert [ref.pointer for ref in result.references] == ["/product_roles/1/field"]
    build = app.build()
    assert build.outcome == "ready", build.diagnostics
    assert {item.name: item.count for item in build.evidence} == {"buildings": 2, "rooms": 4}


def test_per_row_include_stays_visible_to_inspection_but_blocks_build(tmp_path: Path) -> None:
    from shutil import copytree

    copytree(PROJECT.parent / "building_rooms", tmp_path, dirs_exist_ok=True)
    (tmp_path / "model/site.xml").write_text(
        '<setup><generate name="sites" count="2"><include uri="model/rooms.xml"/></generate></setup>',
        encoding="utf-8",
    )
    app = create_authoring_application(tmp_path, descriptor_path=PROJECT_ENTRY_PATH)
    (room,) = app.model_overview("rooms", identify=True).products
    assert room.include_sites and room.include_sites[0].enclosing_product_id
    build = app.build()
    assert build.outcome == "rejected"
    refusal = next(item for item in build.diagnostics if item.code == "include")
    assert refusal.location and refusal.location.file == "model/site.xml"
    assert refusal.location.include_chain == ("datamimic.xml",)


def test_effects_keep_an_external_target_before_a_later_local_override(tmp_path: Path) -> None:
    from shutil import copytree

    from datamimic_ce.authoring.adapters.external_effects import CeExternalEffectsDetector
    from datamimic_ce.authoring.domain.project_run import ExternalEffectKind

    copytree(PROJECT, tmp_path, dirs_exist_ok=True)
    (tmp_path / "a.properties").write_text("destination=warehouse\n", encoding="utf-8")
    workspace = AuthoringWorkspaceContext(tmp_path, PROJECT_ENTRY_PATH)
    effects = CeExternalEffectsDetector(workspace).effects()
    assert [(effect.kind, effect.name, effect.descriptor) for effect in effects] == [
        (ExternalEffectKind.TARGET, "warehouse", "leaf.xml")
    ]


def test_preflight_locates_the_actual_nested_target_relative_to_the_entry(tmp_path: Path) -> None:
    from datamimic_ce.authoring.adapters.bounded_executor import _requires_workspace_snapshot
    from datamimic_ce.authoring.domain.requests import BoundedExecutionRequest
    from datamimic_ce.errors import SourceOutsideProjectError

    (tmp_path / "model").mkdir()
    (tmp_path / "model/site.xml").write_text('<setup><include uri="rows.xml"/></setup>', encoding="utf-8")
    (tmp_path / "model/rows.xml").write_text("<setup/>", encoding="utf-8")
    (tmp_path / "rows.xml").write_text(
        '<setup><generate name="rows" count="1" target="CSV" exportUri="../out.csv"/></setup>', encoding="utf-8"
    )
    request = BoundedExecutionRequest(
        xml='<setup><include uri="model/site.xml"/></setup>', descriptor_path=PROJECT_ENTRY_PATH
    )
    with pytest.raises(SourceOutsideProjectError) as caught:
        _requires_workspace_snapshot(request, AuthoringWorkspaceContext(tmp_path, PROJECT_ENTRY_PATH))
    location = caught.value.location
    assert location and location.descriptor_path == "rows.xml"
    assert location.include_chain == ("datamimic.xml", "model/site.xml")
