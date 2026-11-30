# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

import csv
import json
import os
from pathlib import Path

import pytest

from datamimic_ce.engine.io.exporters.core.exporter_state_manager import ExporterStateManager
from datamimic_ce.engine.io.exporters.formats.csv_exporter import CSVExporter
from datamimic_ce.engine.io.exporters.formats.json_exporter import JsonExporter
from datamimic_ce.engine.io.exporters.lifecycle import cleanup_exporter_chunks
from tests_ce.unit_tests.test_exporter.exporter_test_util import MockSetupContext, make_exporter


@pytest.mark.parametrize("exporter_type", [CSVExporter, JsonExporter])
def test_long_project_path_and_distinct_buffers(tmp_path: Path, exporter_type) -> None:
    # The former layout adds over 100 characters. Keep the new path and the
    # published path below Windows' limit, while the former buffer exceeded it.
    project = tmp_path / ("x" * max(1, 170 - len(str(tmp_path))))
    project.mkdir()
    task_id = "01234567-89ab-cdef-0123-456789abcdef"
    context = MockSetupContext(task_id, project)
    exporters = [
        make_exporter(exporter_type, setup_context=context, product_name=name, chunk_size=1)
        for name in ("customers_alpha", "customers_beta")
    ]
    old_path = project / (f"temp_result_{task_id}_pid_1_exporter_csv_product_customers_alpha") / "customers_alpha_0.csv"
    assert len(str(old_path)) > 260

    paths = set()
    for exporter in exporters:
        for worker in (1, 2):
            for chunk in (0, 1):
                paths.add(exporter._get_buffer_file(worker, chunk))
            exporter.consume(
                (exporter.product_name, [{"id": worker}, {"id": worker + 10}]),
                exporter.product_name,
                ExporterStateManager(worker_id=worker),
            )
            exporter.finalize_chunks(worker)
        exporter.save_exported_result()
    assert len(paths) == 8
    extension = exporters[0].get_file_extension()
    outputs = project / "output" / task_id
    assert {p.name for p in outputs.glob(f"*.{extension}")} == {
        f"{name}_{chunk}{version}.{extension}"
        for name in ("customers_alpha", "customers_beta")
        for chunk in (0, 1)
        for version in ("", "_1")
    }
    for name in ("customers_alpha", "customers_beta"):
        for chunk, expected in ((0, {1, 2}), (1, {11, 12})):
            values = set()
            for version in ("", "_1"):
                path = outputs / f"{name}_{chunk}{version}.{extension}"
                with path.open(encoding="utf-8", newline="") as stream:
                    if extension == "csv":
                        values.add(int(next(csv.DictReader(stream))["id"]))
                    else:
                        values.add(json.load(stream)["id"])
            assert values == expected
    cleanup_exporter_chunks(project, task_id)
    assert not any(p.is_dir() and p != project / "output" for p in project.iterdir())


def test_export_identity_includes_task_format_and_uri(tmp_path: Path) -> None:
    first = MockSetupContext("task-1", tmp_path)
    second = MockSetupContext("task-2", tmp_path)
    exporters = [
        make_exporter(CSVExporter, setup_context=first, product_name="rows", export_uri="a"),
        make_exporter(CSVExporter, setup_context=first, product_name="rows", export_uri="b"),
        make_exporter(JsonExporter, setup_context=first, product_name="rows", export_uri="a"),
        make_exporter(CSVExporter, setup_context=second, product_name="rows", export_uri="a"),
    ]
    paths = {exporter._get_buffer_file(1, 0) for exporter in exporters}
    assert len(paths) == 4
    cleanup_exporter_chunks(tmp_path, first.task_id)
    assert exporters[-1]._get_buffer_file(1, 0).parent.exists()
    assert all(not path.parent.exists() for path in list(paths) if path != exporters[-1]._get_buffer_file(1, 0))


@pytest.mark.skipif(os.name != "nt", reason="Windows MAX_PATH negative control")
def test_old_buffer_layout_hits_windows_path_limit(tmp_path: Path) -> None:
    project = tmp_path / ("x" * max(1, 170 - len(str(tmp_path))))
    project.mkdir()
    old_dir = project / ("temp_result_01234567-89ab-cdef-0123-456789abcdef_pid_1_exporter_csv_product_customers_alpha")
    old_file = old_dir / "customers_alpha_0.csv"
    assert len(str(old_file)) > 260
    try:
        old_dir.mkdir()
        old_file.write_text("old layout")
    except OSError as error:
        assert error.winerror in (3, 206)
        return
    pytest.skip("This Windows installation permits legacy long paths")
