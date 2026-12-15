# DATAMIMIC
# Copyright (c) 2023-2025 Rapiddweller Asia Co., Ltd.
# See LICENSE file for the full text of the license.

"""SQL dot-notation targets: target="db.update|upsert|delete" keyed on the table's primary key —
the SQL counterpart of the existing mongodb.update/upsert/delete targets."""

from __future__ import annotations

import json
import sqlite3
import xml.etree.ElementTree as ET
from contextlib import closing
from pathlib import Path

import pytest

from datamimic_ce.errors import IssueCode, OperationError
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


def test_create_table_preserves_composite_key_and_typed_null_across_pages(project_dir: Path) -> None:
    captured = _run(project_dir, "create_composite.xml")
    expected = [{"tenant": "east", "entry_id": i, "memo": None, "amount": i * 10} for i in range(1, 6)]
    assert captured["batch"] == captured["readback"] == expected
    with closing(sqlite3.connect(project_dir / "db" / "composite.sqlite")) as db:
        columns = db.execute("PRAGMA table_info(entries)").fetchall()
    assert [(col[1], col[5]) for col in columns] == [("tenant", 1), ("entry_id", 2), ("memo", 0), ("amount", 0)]
    assert columns[2][2] == "TEXT"


def test_create_table_rejects_late_column_before_writing_second_page(project_dir: Path) -> None:
    with pytest.raises(OperationError) as caught:
        _run(project_dir, "create_drift.xml")
    assert caught.value.issue_code is IssueCode.OPERATION_TABLE_DRIFT
    assert "entries" in str(caught.value) and "late" in str(caught.value)
    assert "never written" not in str(caught.value)
    with closing(sqlite3.connect(project_dir / "db" / "drift.sqlite")) as db:
        assert db.execute("SELECT entry_id FROM entries ORDER BY entry_id").fetchall() == [(1,), (2,)]
