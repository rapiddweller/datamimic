import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from datamimic_ce.errors import IssueCode, UserErrorBase
from datamimic_ce.interfaces.python.data_mimic_test import DataMimicTest


@pytest.fixture
def inventory(project_dir: Path) -> Path:
    database = project_dir / "db" / "inventory.sqlite"
    database.parent.mkdir()
    with closing(sqlite3.connect(database)) as connection, connection:
        connection.execute("CREATE TABLE items (id INTEGER PRIMARY KEY)")
        connection.executemany("INSERT INTO items VALUES (?)", [(3,), (7,)])
    return database


@pytest.mark.usefixtures("inventory")
def test_variable_reads_the_configured_database(project_dir: Path) -> None:
    engine = DataMimicTest(project_dir, "selector.xml", capture_test_result=True)
    engine.test_with_timer()
    assert [row["item_id"] for row in engine.capture_result()["orders"]] == [7, 3]


@pytest.mark.parametrize(
    ("descriptor", "code"),
    [
        ("operation_as_source.xml", IssueCode.TASK_VARIABLE_SELECTOR_ONLY_DB),
        ("whole_table_delete.xml", IssueCode.OPERATION_INTENT_INVALID),
    ],
)
def test_invalid_source_or_delete_preserves_inventory(
    project_dir: Path, inventory: Path, descriptor: str, code: IssueCode
) -> None:
    engine = DataMimicTest(project_dir, descriptor, capture_test_result=True)
    with pytest.raises(UserErrorBase) as error:
        engine.test_with_timer()
    assert error.value.issue_code is code
    with closing(sqlite3.connect(inventory)) as connection:
        assert connection.execute("SELECT id FROM items ORDER BY id").fetchall() == [(3,), (7,)]
