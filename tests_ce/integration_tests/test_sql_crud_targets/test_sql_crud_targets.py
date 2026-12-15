# DATAMIMIC
# Copyright (c) 2023-2025 Rapiddweller Asia Co., Ltd.
# See LICENSE file for the full text of the license.

"""SQL dot-notation targets: target="db.update|upsert|delete" keyed on the table's primary key —
the SQL counterpart of the existing mongodb.update/upsert/delete targets."""

from __future__ import annotations

import json
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from datamimic_ce.interfaces.python.data_mimic_test import DataMimicTest


def _run(project_dir: Path, filename: str) -> dict:
    engine = DataMimicTest(test_dir=project_dir, filename=filename, capture_test_result=True)
    engine.test_with_timer()
    return engine.capture_result()


def test_db_update_changes_rows_count_constant(project_dir):
    check = _run(project_dir, "sql_update.xml")["check"]
    assert len(check) == 3  # UPDATE, not insert: row count unchanged
    assert [r["tier"] for r in check] == ["gold", "gold", "gold"]
    assert [r["name"] for r in check] == ["a", "b", "c"]  # untouched column preserved


def test_db_upsert_updates_existing_and_inserts_new(project_dir):
    check = _run(project_dir, "sql_upsert.xml")["check"]
    assert [r["id"] for r in check] == [1, 2, 3, 4, 5]
    assert all(r["tier"] == "upserted" for r in check)
    assert [r["name"] for r in check] == ["n1", "n2", "n3", "n4", "n5"]


def test_db_delete_removes_rows_by_pk(project_dir):
    check = _run(project_dir, "sql_delete.xml")["check"]
    assert [r["id"] for r in check] == [3, 4, 5]  # bronze rows (1, 2) deleted


def test_db_update_without_primary_key_raises(project_dir):
    with pytest.raises(Exception, match=r"no primary key"):
        _run(project_dir, "sql_update_no_pk.xml")


def test_routed_pages_use_the_target_entity_for_table_and_files_and_keep_the_capture_name(project_dir: Path) -> None:
    captured = _run(project_dir, "routed_page.xml")
    expected = [{"id": i, "label": f"row-{i}"} for i in range(1, 4)]
    assert captured["readback"] == expected
    assert captured["batch"] == expected
    output = project_dir / "output" / "delivery"
    assert json.loads((output / "customers.json").read_text(encoding="utf-8")) == expected
    root = ET.parse(output / "customers.xml").getroot()
    assert [(row.findtext("id"), row.findtext("label")) for row in root.iter("item")] == [
        (str(row["id"]), row["label"]) for row in expected
    ]
