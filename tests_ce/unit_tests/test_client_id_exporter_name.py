# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

import sqlite3
from pathlib import Path

import pytest

from datamimic_ce.authoring.adapters.linter import lint_source
from datamimic_ce.engine.dsl.api import DIAGNOSTIC_EXPORTERS
from datamimic_ce.engine.io.api import buffered_exporter_names
from datamimic_ce.errors import ClientConfigError, IssueCode
from datamimic_ce.interfaces.python.data_mimic_test import DataMimicTest

_RESERVED_IDS = sorted(buffered_exporter_names().union(DIAGNOSTIC_EXPORTERS))
_GENERATE = (
    '<generate name="items" count="2" target="{target}" createTable="true">'
    '<id name="id" generator="IncrementGenerator"/></generate>'
)


def _run(tmp_path: Path, client: str, target: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)  # the sqlite file is created under ./db
    (tmp_path / "m.xml").write_text(
        f'<setup multiprocessing="0" rngSeed="1"><database id="{client}" dbms="sqlite" database="t"/>'
        + _GENERATE.format(target=target)
        + "</setup>",
        encoding="utf-8",
    )
    DataMimicTest(tmp_path, "m.xml").test_with_timer()


@pytest.mark.parametrize("client", _RESERVED_IDS)
def test_run_rejects_client_id_equal_to_builtin_exporter(
    tmp_path: Path, client: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """#730: the bare target wrote the exporter and createTable made no table, without an error."""
    with pytest.raises(ClientConfigError, match="built-in exporter name") as error:
        _run(tmp_path, client, client, monkeypatch)
    assert error.value.issue_code is IssueCode.CLIENT_PREFLIGHT_INVALID_CONFIGURATION
    assert not list(tmp_path.rglob("t.sqlite"))


def test_run_creates_the_table_for_a_distinct_client_id(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _run(tmp_path, "csvdb", "csvdb", monkeypatch)
    with sqlite3.connect(next(tmp_path.rglob("t.sqlite"))) as connection:
        assert connection.execute("select count(*) from items").fetchone() == (2,)


@pytest.mark.parametrize("client", _RESERVED_IDS)
def test_lint_rejects_the_same_reserved_ids_as_runtime(client: str) -> None:
    result = lint_source(f'<setup rngSeed="1"><database id="{client}" dbms="sqlite" database="a"/></setup>')
    assert any(d.rule == "DM409" and client in d.message for d in result.diagnostics)


def test_diagnostic_exporters_are_reserved_separately_from_file_formats() -> None:
    assert set(DIAGNOSTIC_EXPORTERS) == {"ConsoleExporter", "LogExporter", "TestResultExporter"}
    assert buffered_exporter_names().isdisjoint(DIAGNOSTIC_EXPORTERS)


def test_reserved_mongodb_id_is_rejected_at_declaration(tmp_path: Path) -> None:
    (tmp_path / "m.xml").write_text(
        '<setup><mongodb id="CSV" host="localhost" port="27017" database="sample"/></setup>',
        encoding="utf-8",
    )
    with pytest.raises(ClientConfigError, match="built-in exporter name") as error:
        DataMimicTest(tmp_path, "m.xml").test_with_timer()
    assert error.value.issue_code is IssueCode.CLIENT_PREFLIGHT_INVALID_CONFIGURATION
    assert "mongodb" in str(error.value)
