# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

"""Static validation of coherent project edits, including nested XML steps."""

import shutil
from hashlib import sha256
from pathlib import Path

import pytest

from datamimic_ce.authoring import create_authoring_application
from datamimic_ce.authoring.contracts import CandidateFileEdit, RelationshipEvidence
from datamimic_ce.authoring.domain.common import MAX_AUTHORING_XML_LENGTH
from datamimic_ce.authoring.domain.diagnostics import DiagnosticPhase

BUILDING_ROOMS = Path(__file__).parent / "fixtures" / "building_rooms"
ROOMS = "model/rooms.xml"
ACCEPTANCE = "acceptance/build.json"


def _snapshot(root: Path) -> dict[Path, bytes]:
    return {path: path.read_bytes() for path in root.rglob("*") if path.is_file()}


def test_change_the_parent_key_and_its_copy_together(tmp_path: Path) -> None:
    root = shutil.copytree(BUILDING_ROOMS, tmp_path / "project")
    candidate_xml = (
        (root / ROOMS)
        .read_text()
        .replace("building_code", "building_id")
        .replace('<key name="code"', '<key name="id" generator="UUIDGenerator"/>\n        <key name="code"')
    )
    candidate_json = (root / ACCEPTANCE).read_text().replace("building_code", "building_id")
    (root / ROOMS).write_text(candidate_xml.replace("parent.code", "parent.id"))
    (root / ACCEPTANCE).write_text(candidate_json.replace('"code"', '"id"'))
    before = _snapshot(root)
    app = create_authoring_application(workspace_root=root)
    (original,) = app.inspect_relationships().relationships
    assert original.parent_field == "id" and original.evidence.resolved

    roles = CandidateFileEdit(path=ACCEPTANCE, content=candidate_json)
    incomplete = app.validate_candidate([roles])
    assert incomplete.outcome == "rejected"
    assert any(
        d.phase is DiagnosticPhase.EXPECTATION and "exact parent field" in d.message for d in incomplete.diagnostics
    )
    assert _snapshot(root) == before

    rooms = CandidateFileEdit(
        path=ROOMS, content=candidate_xml, expected_revision=sha256(before[root / ROOMS]).hexdigest()
    )
    result = app.validate_candidate([rooms, roles], product="rooms", identify=True)
    assert result.outcome == "ready"
    assert set(result.files_checked) == {"datamimic.xml", "model/site.xml", ROOMS, ACCEPTANCE}
    assert result.relationships is not None
    (relation,) = result.relationships.relationships
    assert (relation.child_product, relation.child_field) == ("rooms", "building_id")
    assert (relation.parent_product, relation.parent_field) == ("buildings", "code")
    assert relation.parent_field_id and relation.child_field_id
    assert relation.evidence == RelationshipEvidence(
        declared=True, resolved=True, required=True, observed=False, unresolved=()
    )
    assert _snapshot(root) == before


def test_empty_candidate_checks_the_current_project() -> None:
    before = _snapshot(BUILDING_ROOMS)
    app = create_authoring_application(workspace_root=BUILDING_ROOMS)
    result = app.validate_candidate([])
    assert result.outcome == "ready"
    assert result.relationships == app.inspect_relationships()
    assert _snapshot(BUILDING_ROOMS) == before


def test_new_step_must_be_reachable_and_preserves_partial_inspection() -> None:
    app = create_authoring_application(workspace_root=BUILDING_ROOMS)
    xml = (
        (BUILDING_ROOMS / ROOMS)
        .read_text()
        .replace('name="room_no" generator="IncrementGenerator"', 'name="room_no" generator="IncrementGenerator(1,3)"')
    )
    step = CandidateFileEdit(path="model/new.xml", content=xml)
    assert app.validate_candidate([step]).outcome == "rejected"
    site = CandidateFileEdit(path="model/site.xml", content='<setup><include uri="model/new.xml"/></setup>')
    result = app.validate_candidate([site, step])
    assert result.outcome == "partial"
    assert step.path in result.files_checked and ROOMS not in result.files_checked
    assert result.relationships and result.relationships.diagnostics[0].code == "opaque_expression"
    assert not (BUILDING_ROOMS / step.path).exists()


def test_stale_revision_precedes_xml_validation() -> None:
    edit = CandidateFileEdit(path=ROOMS, content="<bad", expected_revision="0" * 64)
    result = create_authoring_application(workspace_root=BUILDING_ROOMS).validate_candidate([edit])
    assert result.outcome == "rejected"
    assert result.diagnostics[0].path == (ROOMS,)
    assert "stale revision" in result.diagnostics[0].message.lower()


@pytest.mark.parametrize(
    "path", ["../escape.xml", "/etc/passwd", "model/../rooms.xml", "C:/rooms.xml", "model//rooms.xml"]
)
def test_unsafe_path(path: str) -> None:
    app = create_authoring_application(workspace_root=BUILDING_ROOMS)
    result = app.validate_candidate([CandidateFileEdit(path=path, content="<setup/>")])
    assert result.outcome == "rejected"
    assert result.diagnostics[0].path == (path,)


@pytest.mark.parametrize(("path", "text"), [(ROOMS, "<setup>"), ("datamimic.xml", "<bad"), (ACCEPTANCE, "{")])
def test_malformed_input_is_located(path: str, text: str) -> None:
    before = _snapshot(BUILDING_ROOMS)
    app = create_authoring_application(workspace_root=BUILDING_ROOMS)
    result = app.validate_candidate([CandidateFileEdit(path=path, content=text)])
    assert result.outcome == "rejected"
    location = result.diagnostics[0].location
    assert location and location.file == path and location.line == 1
    assert _snapshot(BUILDING_ROOMS) == before


def test_duplicate_and_utf8_byte_limit() -> None:
    app = create_authoring_application(workspace_root=BUILDING_ROOMS)
    xml = (BUILDING_ROOMS / ROOMS).read_text()
    text = "<!--é-->" + xml
    edit = CandidateFileEdit(path=ROOMS, content=text.ljust(MAX_AUTHORING_XML_LENGTH - 1))
    assert app.validate_candidate([edit]).outcome == "ready"
    assert app.validate_candidate([edit, edit]).outcome == "rejected"
    oversized = CandidateFileEdit(path=ROOMS, content=edit.content + " ")
    assert app.validate_candidate([oversized]).outcome == "rejected"


def test_overlay_cannot_mask_an_outside_link(tmp_path: Path) -> None:
    root = tmp_path / "project"
    root.mkdir()
    (root / "model").symlink_to(BUILDING_ROOMS / "model", target_is_directory=True)
    shutil.copytree(BUILDING_ROOMS / "acceptance", root / "acceptance")
    shutil.copyfile(BUILDING_ROOMS / "datamimic.xml", root / "datamimic.xml")
    edit = CandidateFileEdit(path=ROOMS, content=(BUILDING_ROOMS / ROOMS).read_text())
    result = create_authoring_application(workspace_root=root).validate_candidate([edit])
    assert result.outcome == "rejected"
    assert result.diagnostics[0].path == (ROOMS,)
