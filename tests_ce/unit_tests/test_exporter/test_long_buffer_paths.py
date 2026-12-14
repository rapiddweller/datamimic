# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

import csv
import json
import logging
import multiprocessing
import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier, Event

import pytest

from datamimic_ce.engine.io.api import ExportSettings, cleanup_exporter_chunks, new_export_settings
from datamimic_ce.engine.io.exporters.core.exporter_state_manager import ExporterStateManager
from datamimic_ce.engine.io.exporters.core.unified_buffered_exporter import FileIdentity, UnifiedBufferedExporter
from datamimic_ce.engine.io.exporters.formats.csv_exporter import CSVExporter
from datamimic_ce.engine.io.exporters.formats.dbunit_exporter import DbUnitExporter
from datamimic_ce.engine.io.exporters.formats.json_exporter import JsonExporter
from datamimic_ce.engine.io.exporters.formats.xlsx_exporter import XLSXExporter
from datamimic_ce.engine.io.exporters.formats.xml_exporter import XMLExporter
from datamimic_ce.interfaces.python.data_mimic_test import DataMimicTest
from tests_ce.unit_tests.test_exporter.exporter_test_util import MockSetupContext, make_exporter

# 34 characters: the staging path exceeds MAX_PATH below a 170-character project; the final path does not.
NAMES = ("a" * 34, "b" * 34)


def _settings(directory: Path) -> ExportSettings:
    return new_export_settings(directory, "utf-8", ",", "\n", False)


def _process_write(root: Path, worker: int, barrier, created, release, delay_first: bool) -> None:
    context = MockSetupContext("task", root.parent)
    exporter = make_exporter(CSVExporter, setup_context=context, product_name="rows", buffer_root=root)
    if delay_first and worker == 1:
        original_mkdir = os.mkdir

        def delayed_mkdir(path, *args, **kwargs) -> None:
            original_mkdir(path, *args, **kwargs)
            if Path(path).name == root.name:
                created.set()
                if not release.wait(timeout=30):
                    raise TimeoutError("second worker did not write")

        os.mkdir = delayed_mkdir
    barrier.wait(timeout=30)
    if delay_first and worker == 2 and not created.wait(timeout=30):
        raise TimeoutError("first worker did not create the root")
    exporter.consume(("rows", [{"id": worker}]), "rows", ExporterStateManager(worker_id=worker))
    if worker == 2:
        release.set()


@pytest.mark.skipif(os.name != "nt", reason="Windows extended-length path conversion")
def test_buffer_io_path_preserves_drive_unc_and_already_extended_paths(tmp_path: Path) -> None:
    with UnifiedBufferedExporter.buffer_io_path(tmp_path) as drive:
        assert str(drive) == "\\\\?\\" + os.path.abspath(tmp_path)
        with UnifiedBufferedExporter.buffer_io_path(drive) as already_extended:
            assert already_extended == drive
    unc = Path(r"\\server\share\folder")
    with UnifiedBufferedExporter.buffer_io_path(unc) as extended_unc:
        assert str(extended_unc) == r"\\?\UNC\server\share\folder"


@pytest.mark.skipif(os.name != "nt", reason="Windows extended-length paths")
def test_buffer_paths_do_not_leak_into_results_or_diagnostics(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    context = MockSetupContext("task", tmp_path)
    settings = _settings(tmp_path)
    exporter = make_exporter(CSVExporter, setup_context=context, product_name="rows", buffer_root=settings.buffer_root)
    with caplog.at_level(logging.DEBUG, logger="DATAMIMIC"):
        buffer_file = exporter._get_buffer_file(1, 0)
        exporter.consume(("rows", [{"id": 1}]), "rows", ExporterStateManager(worker_id=1))
        exporter.finalize_chunks(1)
        exporter.save_exported_result(set())
    assert not str(buffer_file).startswith("\\\\?\\")
    assert not str(settings.buffer_root).startswith("\\\\?\\")
    assert all(not str(path).startswith("\\\\?\\") for path in exporter._finalized_buffer_files)
    assert f"Wrote 1 records to buffer file: {buffer_file}" in caplog.messages
    assert "\\\\?\\" not in caplog.text
    assert (tmp_path / "output" / "task" / "rows.csv").is_file()
    with pytest.raises(FileNotFoundError) as raised, exporter.buffer_io_path(buffer_file) as io_file:
        io_file.read_bytes()  # publication has moved the file
    assert raised.value.filename == str(buffer_file)


@pytest.mark.parametrize("exporter_type", [CSVExporter, JsonExporter, XMLExporter, XLSXExporter, DbUnitExporter])
def test_long_buffer_path_library_round_trip(tmp_path: Path, exporter_type) -> None:
    # The project and final output stay within MAX_PATH; only the staging path exceeds it.
    project = tmp_path / ("x" * max(1, 135 - len(str(tmp_path))))
    project.mkdir()
    product = "p" * 60
    context = MockSetupContext("01234567-89ab-cdef-0123-456789abcdef", project)
    settings = _settings(project)
    exporter = make_exporter(
        exporter_type, setup_context=context, product_name=product, buffer_root=settings.buffer_root
    )
    path = exporter._get_buffer_file(1, 0)
    assert len(str(path)) > 260
    exporter.consume((product, [{"id": 1}]), product, ExporterStateManager(worker_id=1))
    exporter.finalize_chunks(1)
    assert exporter.count_buffered_rows(1) == 1
    exporter.save_exported_result(set())
    published = project / "output" / context.task_id / f"{product}.{exporter.get_file_extension()}"
    assert len(str(published)) < 260
    assert published.is_file()
    cleanup_exporter_chunks(settings)
    assert not settings.buffer_root.exists()


@pytest.mark.parametrize("delay_first", [False, True])
def test_processes_share_lazy_root_when_starting_together_or_delayed(tmp_path: Path, delay_first: bool) -> None:
    settings = _settings(tmp_path)
    root = settings.buffer_root
    mp = multiprocessing.get_context("spawn")
    barrier = mp.Barrier(2)
    created = mp.Event()
    release = mp.Event()
    processes = [
        mp.Process(target=_process_write, args=(root, worker, barrier, created, release, delay_first))
        for worker in (1, 2)
    ]
    for process in processes:
        process.start()
    try:
        for process in processes:
            process.join(timeout=45)
            assert process.exitcode == 0
        assert len(list(root.glob("*/*.csv"))) == 2
    finally:
        for process in processes:
            if process.is_alive():
                process.terminate()
                process.join()
        cleanup_exporter_chunks(settings)


@pytest.mark.parametrize("exporter_type", [CSVExporter, JsonExporter])
def test_long_project_path_and_distinct_buffers(tmp_path: Path, exporter_type) -> None:
    # Keep the project and final output within MAX_PATH while the buffers exceed it.
    project = tmp_path / ("x" * max(1, 170 - len(str(tmp_path))))
    project.mkdir()
    task_id = "01234567-89ab-cdef-0123-456789abcdef"
    context = MockSetupContext(task_id, project)
    settings = _settings(project)
    exporters = [
        make_exporter(
            exporter_type, setup_context=context, product_name=name, chunk_size=1, buffer_root=settings.buffer_root
        )
        for name in NAMES
    ]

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
        exporter.save_exported_result(set())
    assert len(paths) == 8
    assert all(len(str(path)) > 260 for path in paths)
    extension = exporters[0].get_file_extension()
    outputs = project / "output" / task_id
    assert {p.name for p in outputs.glob(f"*.{extension}")} == {
        f"{name}_{chunk}{version}.{extension}" for name in NAMES for chunk in (0, 1) for version in ("", "_1")
    }
    assert all(len(str(path)) < 260 for path in outputs.iterdir())
    for name in NAMES:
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
    cleanup_exporter_chunks(settings)
    assert not any(p.is_dir() and p != project / "output" for p in project.iterdir())


def test_export_identity_includes_task_format_and_uri(tmp_path: Path) -> None:
    first = MockSetupContext("task-1", tmp_path)
    second = MockSetupContext("task-2", tmp_path)
    first_settings, second_settings = _settings(tmp_path), _settings(tmp_path)
    root = first_settings.buffer_root
    exporters = [
        make_exporter(CSVExporter, setup_context=first, product_name="rows", export_uri="a", buffer_root=root),
        make_exporter(CSVExporter, setup_context=first, product_name="rows", export_uri="b", buffer_root=root),
        make_exporter(JsonExporter, setup_context=first, product_name="rows", export_uri="a", buffer_root=root),
        make_exporter(
            CSVExporter,
            setup_context=second,
            product_name="rows",
            export_uri="a",
            buffer_root=second_settings.buffer_root,
        ),
    ]
    paths = {exporter._get_buffer_file(1, 0) for exporter in exporters}
    assert len(paths) == 4
    second_path = exporters[-1]._get_buffer_file(1, 0)
    cleanup_exporter_chunks(first_settings)
    assert second_path.parent.exists()
    assert all(not path.parent.exists() for path in paths if path != second_path)
    cleanup_exporter_chunks(second_settings)


def test_same_task_concurrent_roots_are_independent(tmp_path: Path) -> None:
    unrelated = tmp_path / "b123456789abc"
    unrelated.mkdir()
    (unrelated / "keep").write_text("project data")
    ready = Barrier(2, timeout=10)
    first_cleaned = Event()

    def run(first: bool) -> None:
        context = MockSetupContext("shared-task", tmp_path)
        settings = _settings(tmp_path)
        exporter = make_exporter(
            JsonExporter, setup_context=context, product_name="rows", buffer_root=settings.buffer_root
        )
        exporter.consume(("rows", [{"id": 1}]), "rows", ExporterStateManager(worker_id=1))
        buffer_file = exporter._get_buffer_file(1, 0)
        ready.wait()
        if first:
            cleanup_exporter_chunks(settings)
            first_cleaned.set()
        else:
            assert first_cleaned.wait(timeout=10)
            assert buffer_file.read_text(encoding="utf-8")
            cleanup_exporter_chunks(settings)

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(run, first) for first in (True, False)]
        for future in futures:
            future.result()
    assert (unrelated / "keep").read_text() == "project data"


def test_workers_can_initialize_same_lazy_root_concurrently(tmp_path: Path) -> None:
    context = MockSetupContext("task", tmp_path)
    settings = _settings(tmp_path)
    exporter = make_exporter(CSVExporter, setup_context=context, product_name="rows", buffer_root=settings.buffer_root)
    ready = Barrier(2, timeout=10)

    def write(worker: int) -> Path:
        ready.wait()
        exporter.consume(("rows", [{"id": worker}]), "rows", ExporterStateManager(worker_id=worker))
        return exporter._get_buffer_file(worker, 0)

    with ThreadPoolExecutor(max_workers=2) as pool:
        files = list(pool.map(write, (1, 2)))
    assert all(path.exists() and path.is_relative_to(settings.buffer_root) for path in files)
    cleanup_exporter_chunks(settings)


def test_root_selection_skips_an_existing_directory(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    unrelated = tmp_path / "b111111111111"
    unrelated.mkdir()
    (unrelated / "keep").write_text("project data")
    tokens = iter(["111111111111", "222222222222"])
    monkeypatch.setattr("datamimic_ce.engine.io.exporters.core.exporter_context.token_hex", lambda _: next(tokens))
    settings = _settings(tmp_path)
    assert settings.buffer_root == tmp_path / "b222222222222"
    assert not settings.buffer_root.exists()
    cleanup_exporter_chunks(settings)
    assert (unrelated / "keep").read_text() == "project data"


def test_empty_buffer_reads_and_finalization_do_not_create_directories(tmp_path: Path) -> None:
    context = MockSetupContext("task", tmp_path)
    exporter = make_exporter(
        CSVExporter, setup_context=context, product_name="rows", buffer_root=_settings(tmp_path).buffer_root
    )
    exporter.finalize_chunks(1)
    assert exporter.count_buffered_rows(1) == 0
    exporter.save_exported_result(set())
    assert [path.name for path in tmp_path.iterdir()] == ["output"]


def test_dbunit_preserves_compound_extension_and_versioned_name(tmp_path: Path) -> None:
    exporter = make_exporter(DbUnitExporter, setup_context=MockSetupContext("task", tmp_path), product_name="rows")
    for worker in (1, 2):
        exporter.consume(("rows", [{"id": worker}]), "rows", ExporterStateManager(worker_id=worker))
        exporter.finalize_chunks(worker)
    exporter.save_exported_result(set())
    outputs = tmp_path / "output" / "task"
    assert {path.name for path in outputs.iterdir()} == {"rows.dbunit.xml", "rows.dbunit_1.xml"}
    assert sorted(
        worker
        for path in outputs.iterdir()
        for worker in (1, 2)
        if f'id="{worker}"' in path.read_text(encoding="utf-8")
    ) == [1, 2]


@pytest.mark.parametrize(
    ("upper_name", "lower_name"), [("\u212a", "k"), ("\u00c4", "\u00e4"), ("caf\u00e9", "cafe\u0301")]
)
def test_unicode_product_identity_follows_native_filename_equivalence(
    tmp_path: Path, upper_name: str, lower_name: str
) -> None:
    legacy = tmp_path / "development"
    legacy.mkdir()
    legacy_files = []
    for name in (upper_name, lower_name):
        directory = legacy / f"temp_result_task_pid_1_exporter_csv_product_{name}"
        directory.mkdir(exist_ok=True)
        path = directory / f"{name}.csv"
        path.touch()
        legacy_files.append(path)
    aliases = os.path.samefile(*legacy_files)
    context = MockSetupContext("task", tmp_path)
    root = _settings(tmp_path).buffer_root
    upper = make_exporter(CSVExporter, setup_context=context, product_name=upper_name, buffer_root=root)
    lower = make_exporter(CSVExporter, setup_context=context, product_name=lower_name, buffer_root=root)
    upper_buffer, lower_buffer = upper._get_buffer_file(1, 0), lower._get_buffer_file(1, 0)
    upper_buffer.touch()
    lower_buffer.touch()
    assert os.path.samefile(upper_buffer, lower_buffer) == aliases
    upper.consume((upper_name, [{"val": "first"}]), upper_name, ExporterStateManager(worker_id=1))
    lower.consume((lower_name, [{"val": "second"}]), lower_name, ExporterStateManager(worker_id=1))
    with upper_buffer.open(newline="") as stream:
        upper_rows = list(csv.DictReader(stream))
    with lower_buffer.open(newline="") as stream:
        lower_rows = list(csv.DictReader(stream))
    if aliases:
        assert upper_rows == lower_rows == [{"val": "first"}, {"val": "second"}]
    else:
        assert upper_rows == [{"val": "first"}]
        assert lower_rows == [{"val": "second"}]
    upper.finalize_chunks(1)
    lower.finalize_chunks(1)
    moved: set[FileIdentity] = set()  # complete_exports shares one set so aliased names publish once
    upper.save_exported_result(moved)
    lower.save_exported_result(moved)
    output = tmp_path / "output" / "task"
    published = list(output.glob("*.csv"))
    assert len(published) == (1 if aliases else 2)
    with (output / f"{upper_name}.csv").open(newline="") as stream:
        assert list(csv.DictReader(stream)) == upper_rows
    with (output / f"{lower_name}.csv").open(newline="") as stream:
        assert list(csv.DictReader(stream)) == lower_rows


@pytest.mark.skipif(os.name != "nt", reason="Windows case-insensitive filesystem behavior")
def test_case_variant_products_share_csv_and_read_back_both_rows(tmp_path: Path) -> None:
    (tmp_path / "model.xml").write_text(
        '<setup multiprocessing="0"><generate name="parents" count="1" target="">'
        '<generate name="one" targetEntity="Rows" count="1" target="CSV" exportUri="results">'
        '<key name="val" constant="first"/></generate>'
        '<generate name="two" targetEntity="rows" count="1" target="CSV" exportUri="results">'
        '<key name="val" constant="second"/></generate></generate>'
        '<generate name="readback" source="output/results/Rows.csv" distribution="ordered" target=""/></setup>'
    )
    runner = DataMimicTest(test_dir=tmp_path, filename="model.xml", capture_test_result=True)
    runner.test_with_timer()
    files = list((tmp_path / "output" / "results").glob("*.csv"))
    assert [path.name for path in files] == ["Rows.csv"]
    assert list(csv.DictReader(files[0].read_text().splitlines())) == [{"val": "first"}, {"val": "second"}]
    assert [row["val"] for row in runner.capture_result()["readback"]] == ["first", "second"]


def test_ten_workers_publish_versions_in_worker_order(tmp_path: Path) -> None:
    (tmp_path / "model.xml").write_text(
        '<setup multiprocessing="True" numProcess="10"><generate name="rows" count="10" '
        'target="CSV" exportUri="results"><key name="id" generator="IncrementGenerator"/></generate></setup>'
    )
    DataMimicTest(test_dir=tmp_path, filename="model.xml").test_with_timer()
    output = tmp_path / "output" / "results"
    for version, value in enumerate(range(1, 11)):
        filename = "rows.csv" if version == 0 else f"rows_{version}.csv"
        assert list(csv.DictReader((output / filename).read_text().splitlines())) == [{"id": str(value)}]


@pytest.mark.parametrize(
    ("target", "expected"),
    [
        ("CSV", {"rows.csv": ["existing"], "rows_1.csv": ["plain", "plain"]}),
        ("CSV(chunk_size=1)", {"rows.csv": ["existing"], "rows_0.csv": ["plain"], "rows_1.csv": ["plain"]}),
    ],
)
def test_existing_output_is_kept_and_new_files_take_versions(
    tmp_path: Path, target: str, expected: dict[str, list[str]]
) -> None:
    output = tmp_path / "output" / "results"
    output.mkdir(parents=True)
    (output / "rows.csv").write_text("val\nexisting\n")
    (tmp_path / "model.xml").write_text(
        f'<setup multiprocessing="0"><generate name="rows" count="2" target="{target}" exportUri="results">'
        '<key name="val" constant="plain"/></generate></setup>'
    )
    DataMimicTest(test_dir=tmp_path, filename="model.xml").test_with_timer()
    assert {path.name for path in output.iterdir()} == set(expected)
    for name, values in expected.items():
        assert [row["val"] for row in csv.DictReader((output / name).read_text().splitlines())] == values


@pytest.mark.skipif(os.name != "nt", reason="Windows case-insensitive filesystem behavior")
def test_two_workers_preserve_legacy_spelling_of_versioned_case_variants(tmp_path: Path) -> None:
    (tmp_path / "model.xml").write_text(
        '<setup multiprocessing="True" numProcess="2"><generate name="parents" count="2" target="">'
        '<key name="id" generator="IncrementGenerator"/><condition><if condition="id == 1">'
        '<generate name="one" targetEntity="Rows" count="1" target="CSV" exportUri="results">'
        '<key name="val" constant="first"/></generate></if><else>'
        '<generate name="two" targetEntity="rows" count="1" target="CSV" exportUri="results">'
        '<key name="val" constant="second"/></generate></else></condition></generate></setup>'
    )
    DataMimicTest(test_dir=tmp_path, filename="model.xml").test_with_timer()
    output = tmp_path / "output" / "results"
    assert {path.name for path in output.iterdir()} == {"Rows.csv", "rows_1.csv"}
    assert list(csv.DictReader((output / "Rows.csv").read_text().splitlines())) == [{"val": "first"}]
    assert list(csv.DictReader((output / "rows_1.csv").read_text().splitlines())) == [{"val": "second"}]


@pytest.mark.skipif(os.name != "nt", reason="Windows MAX_PATH negative control")
def test_old_buffer_layout_hits_windows_path_limit(tmp_path: Path) -> None:
    project = tmp_path / ("x" * max(1, 170 - len(str(tmp_path))))
    project.mkdir()
    # Staging layout of development before the short root: one long name for each directory level.
    old_dir = project / "temp_result_0123456789abcdef01234567" / f"1_csv_{NAMES[0]}"
    old_file = old_dir / f"{NAMES[0]}_0.csv"
    assert len(str(old_file)) > 260
    try:
        old_dir.mkdir(parents=True)
        old_file.write_text("old layout")
    except OSError as error:
        assert error.winerror in (3, 206)
        return
    pytest.skip("This Windows installation permits legacy long paths")


def test_files_without_inode_identity_are_all_published(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Some SMB, FUSE and ReFS filesystems report st_ino == 0 for every file.
    real_stat = Path.stat

    def zero_inode_stat(self: Path, *args: object, **kwargs: object) -> os.stat_result:
        status = real_stat(self, *args, **kwargs)  # type: ignore[arg-type]
        fields = list(status)
        fields[1] = 0
        return os.stat_result(fields)

    context = MockSetupContext("task", tmp_path)
    root = _settings(tmp_path).buffer_root
    names = ("first", "second")
    exporters = [make_exporter(CSVExporter, setup_context=context, product_name=n, buffer_root=root) for n in names]
    for exporter, name in zip(exporters, names, strict=True):
        exporter.consume((name, [{"val": name}]), name, ExporterStateManager(worker_id=1))
    monkeypatch.setattr(Path, "stat", zero_inode_stat)
    moved: set[FileIdentity] = set()
    for exporter in exporters:
        exporter.finalize_chunks(1)
        exporter.save_exported_result(moved)
    monkeypatch.undo()
    output = tmp_path / "output" / "task"
    assert sorted(path.name for path in output.glob("*.csv")) == ["first.csv", "second.csv"]
