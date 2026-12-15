# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

"""Check the same declaration before isolation and before real SQLite delivery."""

import sqlite3
from contextlib import closing
from pathlib import Path, PurePosixPath

import pytest

from datamimic_ce.authoring import create_authoring_application
from datamimic_ce.authoring.contracts import ReadyBuild, RunRequest
from datamimic_ce.errors import IssueCode, OperationError
from datamimic_ce.interfaces.python.data_mimic_test import DataMimicTest


@pytest.fixture
def ledger(project_dir: Path) -> Path:
    path = project_dir / "db" / "ledger.sqlite"
    path.parent.mkdir()
    with closing(sqlite3.connect(path)) as db:
        db.executescript("CREATE TABLE scratch (id INTEGER PRIMARY KEY); INSERT INTO scratch VALUES(99);")
    return path


def test_build_keeps_the_schema_plan_and_only_runtime_writes(project_dir: Path, ledger: Path) -> None:
    entry = PurePosixPath("datamimic.xml")
    result = create_authoring_application(project_dir, descriptor_path=entry).build()
    assert isinstance(result, ReadyBuild), result.diagnostics
    assert [product.name for product in result.evidence] == ["batch"]
    assert any("reset" in diagnostic.message for diagnostic in result.diagnostics)
    with closing(sqlite3.connect(ledger)) as db:
        assert db.execute("SELECT id FROM scratch").fetchall() == [(99,)]
        assert db.execute("SELECT name FROM sqlite_master WHERE name='entries'").fetchall() == []

    DataMimicTest(test_dir=project_dir, filename=entry.name).test_with_timer()
    with closing(sqlite3.connect(ledger)) as db:
        assert db.execute("SELECT id FROM scratch").fetchall() == []
        assert db.execute("SELECT id,value FROM entries ORDER BY id").fetchall() == [(1, 10), (2, 20), (3, 30)]


@pytest.mark.parametrize(
    ("target", "code", "detail"),
    [
        ("db.delete", IssueCode.OPERATION_INTENT_INVALID, "without a selector"),
        ("db.clear", IssueCode.OPERATION_INTENT_INVALID, "forbidden attributes"),
        ("db.update", IssueCode.OPERATION_CREATE_TABLE_INVALID, "changes existing rows"),
        ("CSV", IssueCode.OPERATION_CREATE_TABLE_INVALID, "no database"),
    ],
)
def test_invalid_effects_fail_before_source_read_or_delivery(
    project_dir: Path, ledger: Path, target: str, code: IssueCode, detail: str
) -> None:
    entry = PurePosixPath("refused.xml")
    path = project_dir / entry
    xml = path.read_text(encoding="utf-8").replace("db.delete", target)
    path.write_text(xml, encoding="utf-8")
    app = create_authoring_application(project_dir, descriptor_path=entry)
    result = app.dry_run(RunRequest(xml=xml, descriptor_path=entry))
    assert not result.ok
    assert any(d.code == code for d in result.diagnostics), result.diagnostics
    assert not result.products

    with pytest.raises(OperationError) as raised:
        DataMimicTest(test_dir=project_dir, filename=entry.name).test_with_timer()
    assert raised.value.issue_code is code
    assert detail in str(raised.value)
    with closing(sqlite3.connect(ledger)) as db:
        assert db.execute("SELECT id FROM scratch").fetchall() == [(99,)]
    assert not list(project_dir.rglob("*.csv"))
