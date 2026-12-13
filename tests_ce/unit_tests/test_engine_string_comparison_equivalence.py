# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

"""Engine decision boundaries from 76d771c6, before #915 package D. Do not refresh from head."""

import json
from collections.abc import Callable
from pathlib import Path

import pytest

from datamimic_ce.engine.dsl.targets import parse_export_targets, split_targets
from datamimic_ce.engine.io.clients.sql_dialect import Dbms, require_read_only_query, split_script
from datamimic_ce.engine.io.exporters.formats.json_exporter import JsonExporter
from datamimic_ce.engine.io.exporters.formats.xml_exporter import XMLExporter
from datamimic_ce.errors import OperationError
from tests_ce.scenario_fixtures import run
from tests_ce.unit_tests.test_exporter.exporter_test_util import MockSetupContext, make_exporter

EXPECTED = json.loads(
    (Path(__file__).parent / "fixtures" / "engine_string_outcomes_76d771c6.json").read_text(encoding="utf-8")
)


def _outcome(call: Callable[[], object]) -> str:
    try:
        return repr(call())
    except (ValueError, OperationError) as error:
        return f"{type(error).__name__}: {error}"


@pytest.mark.parametrize(("sql", "expected"), EXPECTED["mysql"].items())
def test_mysql_statement_boundaries(sql, expected):
    assert _outcome(lambda: split_script(sql, Dbms.MYSQL)) == expected


@pytest.mark.parametrize(("sql", "expected"), EXPECTED["oracle"].items())
def test_oracle_sequence_access(sql, expected):
    assert _outcome(lambda: require_read_only_query(sql, Dbms.ORACLE)) == expected


@pytest.mark.parametrize(("text", "expected"), EXPECTED["split"].items())
def test_target_offsets(text, expected):
    assert split_targets(text) == expected


@pytest.mark.parametrize(("text", "expected"), EXPECTED["parse"].items())
def test_target_declarations(text, expected):
    assert _outcome(lambda: parse_export_targets(text)) == expected


@pytest.fixture
def json_exporter(tmp_path):
    return make_exporter(JsonExporter, setup_context=MockSetupContext("test", tmp_path), product_name="rows")


@pytest.mark.parametrize(("tail", "expected"), EXPECTED["append"].items())
def test_json_append(json_exporter, tail, expected):
    buffer = json_exporter._get_buffer_file(1, 1)
    buffer.write_bytes(tail.encode())
    json_exporter._write_data_to_buffer([{"x": 1}], 1, 1)
    assert buffer.read_bytes() == expected.encode()


@pytest.mark.parametrize(("tail", "expected"), EXPECTED["json"].items())
def test_json_tail(tmp_path, json_exporter, tail, expected):
    buffer = tmp_path / "rows.json"
    buffer.write_bytes(tail.encode())
    json_exporter._finalize_buffer_file(buffer)
    assert buffer.read_bytes() == expected.encode()


@pytest.mark.parametrize(("encoding", "closing_tag", "expected"), EXPECTED["xml"])
def test_xml_tail(tmp_path, encoding, closing_tag, expected):
    exporter = make_exporter(
        XMLExporter, setup_context=MockSetupContext("test", tmp_path), product_name="rows", encoding=encoding
    )
    buffer = tmp_path / "rows.xml"
    text = f'<?xml version="1.0" encoding="{encoding}"?>\n<list><item><v>é</v></item>\n{closing_tag}'
    buffer.write_bytes(text.encode(encoding))
    exporter._finalize_buffer_file(buffer)
    assert buffer.read_bytes() == expected.encode(encoding)


@pytest.mark.parametrize(("body", "expected"), EXPECTED["rows"].items())
def test_key_and_variable_results(tmp_path, body, expected):
    xml = f'<setup rngSeed="5"><generate name="rows" count="1">{body}</generate></setup>'
    (tmp_path / "datamimic.xml").write_text(xml, encoding="utf-8")
    assert _outcome(lambda: run(tmp_path)) == expected
