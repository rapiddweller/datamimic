from __future__ import annotations

import csv
import json
import os
import subprocess
import sys
import traceback
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier, Event

import pytest

from datamimic_ce.engine.io.api import cleanup_exporter_chunks, create_exporter_buffer_root
from datamimic_ce.engine.io.exporters.core.unified_buffered_exporter import UnifiedBufferedExporter
from datamimic_ce.engine.io.exporters.formats.csv_exporter import CSVExporter
from datamimic_ce.engine.io.exporters.formats.json_exporter import JsonExporter
from datamimic_ce.engine.runtime.api import create_run_session
from datamimic_ce.engine.runtime.contracts import RunRequest
from datamimic_ce.engine.runtime.tasks.setup import setup_task as setup_task_module
from datamimic_ce.errors import ExportConfigError, IssueCode
from datamimic_ce.interfaces.python.data_mimic_test import DataMimicTest

REPO = Path(__file__).resolve().parents[2]


def _write_descriptor(directory: Path, *, multiprocessing: bool) -> None:
    directory.mkdir()
    setup = 'multiprocessing="True" numProcess="2"' if multiprocessing else 'multiprocessing="0"'
    (directory / "rows.xml").write_text(
        f'<setup {setup}><generate name="rows" count="5" target="JSON(chunk_size=2)" '
        'exportUri="results"><key name="id" generator="IncrementGenerator"/>'
        "</generate></setup>",
        encoding="utf-8",
    )


def _read_exported_ids(directory: Path) -> tuple[list[Path], list[int]]:
    files = sorted((directory / "output" / "results").glob("rows*.json"))
    ids = [row["id"] for path in files for row in json.loads(path.read_text(encoding="utf-8"))]
    return files, ids


@pytest.mark.parametrize("multiprocessing", [False, True], ids=["single", "multi"])
def test_generate_finalizes_all_buffered_json_chunks(tmp_path: Path, multiprocessing: bool) -> None:
    directory = tmp_path / ("multi" if multiprocessing else "single")
    _write_descriptor(directory, multiprocessing=multiprocessing)

    DataMimicTest(test_dir=directory, filename="rows.xml").test_with_timer()

    files, ids = _read_exported_ids(directory)
    assert len(files) == 3
    assert len(ids) == 5
    assert sorted(ids) == [1, 2, 3, 4, 5]
    if not multiprocessing:
        assert [path.name for path in files] == ["rows_0.json", "rows_1.json", "rows_2.json"]
        assert [path.read_text(encoding="utf-8").rstrip("\n") for path in files] == [
            '[\n{"id": 1},\n{"id": 2}]',
            '[\n{"id": 3},\n{"id": 4}]',
            '[\n{"id": 5}]',
        ]


def test_single_process_export_session_does_not_leak_into_later_mp_workers(tmp_path: Path) -> None:
    descriptor = tmp_path / "mixed_workers.xml"
    descriptor.write_text(
        '<setup multiprocessing="0">'
        '<generate name="warmup" count="1" target="">'
        '<key name="id" generator="IncrementGenerator"/>'
        "</generate>"
        '<generate name="rows" count="4" numProcess="2" target="JSON(chunk_size=2)" '
        'exportUri="results"><key name="id" generator="IncrementGenerator"/>'
        "</generate></setup>",
        encoding="utf-8",
    )
    run = (
        "import sys; from pathlib import Path; "
        "from datamimic_ce.interfaces.python.data_mimic_test import DataMimicTest; "
        "DataMimicTest(test_dir=Path(sys.argv[1]), filename='mixed_workers.xml').test_with_timer()"
    )

    completed = subprocess.run(
        [sys.executable, "-c", run, str(tmp_path)],
        cwd=tmp_path,
        env={**os.environ, "PYTHONPATH": str(REPO)},
        capture_output=True,
        text=True,
        timeout=15,
    )

    assert completed.returncode == 0, completed.stderr
    files = sorted((tmp_path / "output" / "results").glob("rows*.json"))
    ids = [row["id"] for path in files for row in json.loads(path.read_text(encoding="utf-8"))]
    assert len(files) == 2
    assert len(ids) == 4
    assert sorted(ids) == [1, 2, 3, 4]


def test_mixed_buffered_targets_publish_all_chunks(tmp_path: Path) -> None:
    descriptor = tmp_path / "mixed_targets.xml"
    descriptor.write_text(
        '<setup multiprocessing="0"><generate name="rows" count="3" '
        'target="JSON(chunk_size=2),CSV(chunk_size=2)" exportUri="results">'
        '<key name="id" generator="IncrementGenerator"/>'
        "</generate></setup>",
        encoding="utf-8",
    )

    DataMimicTest(test_dir=tmp_path, filename=descriptor.name).test_with_timer()

    output = tmp_path / "output" / "results"
    json_files = sorted(output.glob("rows_*.json"))
    csv_files = sorted(output.glob("rows_*.csv"))
    assert [row["id"] for path in json_files for row in json.loads(path.read_text(encoding="utf-8"))] == [1, 2, 3]
    csv_rows = [row for path in csv_files for row in csv.DictReader(path.read_text(encoding="utf-8").splitlines())]
    assert [row["id"] for row in csv_rows] == ["1", "2", "3"]
    assert len(json_files) == len(csv_files) == 2


def test_nested_chunked_and_unchunked_csv_with_same_entity_are_distinct(tmp_path: Path) -> None:
    descriptor = tmp_path / "mixed_chunk_modes.xml"
    descriptor.write_text(
        '<setup multiprocessing="0"><generate name="parents" count="1" target="">'
        '<generate name="first" targetEntity="rows" count="1" target="CSV" exportUri="results">'
        '<key name="id" constant="unchunked"/></generate>'
        '<generate name="second" targetEntity="rows" count="1" target="CSV(chunk_size=1)" exportUri="results">'
        '<key name="id" constant="chunked"/></generate></generate></setup>',
        encoding="utf-8",
    )
    DataMimicTest(test_dir=tmp_path, filename=descriptor.name).test_with_timer()
    output = tmp_path / "output" / "results"
    assert (output / "rows.csv").read_text().splitlines() == ["id", "unchunked"]
    assert (output / "rows_0.csv").read_text().splitlines() == ["id", "chunked"]


def test_same_named_branches_keep_unchunked_rows_in_one_file(tmp_path: Path) -> None:
    descriptor = tmp_path / "shared_state.xml"
    descriptor.write_text(
        '<setup multiprocessing="0"><generate name="parents" count="3" pageSize="1" target="">'
        '<key name="id" generator="IncrementGenerator"/><condition><if condition="id == 2">'
        '<generate name="children" count="3" target="CSV(chunk_size=2)" exportUri="results">'
        '<key name="parent_id" script="parent.id"/></generate></if><else>'
        '<generate name="children" count="1" target="CSV" exportUri="results">'
        '<key name="parent_id" script="parent.id"/></generate></else></condition></generate></setup>',
        encoding="utf-8",
    )
    DataMimicTest(test_dir=tmp_path, filename=descriptor.name).test_with_timer()
    output = tmp_path / "output" / "results"
    assert {path.name for path in output.iterdir()} == {"children.csv", "children_0.csv", "children_1.csv"}
    assert [row["parent_id"] for row in csv.DictReader((output / "children.csv").read_text().splitlines())] == [
        "1",
        "3",
    ]
    assert [row["parent_id"] for row in csv.DictReader((output / "children_0.csv").read_text().splitlines())] == ["2"]
    assert [row["parent_id"] for row in csv.DictReader((output / "children_1.csv").read_text().splitlines())] == [
        "2",
        "2",
    ]


@pytest.mark.parametrize(
    "wrapped",
    [
        pytest.param(False, id="direct-child"),
        pytest.param(
            True,
            id="condition-child",
        ),
    ],
)
def test_nested_buffered_child_is_finalized_and_published(tmp_path: Path, wrapped: bool) -> None:
    descriptor = tmp_path / "nested.xml"
    child = (
        '<generate name="children" count="3" target="JSON(chunk_size=2)" exportUri="results">'
        '<key name="id" generator="IncrementGenerator"/>'
        "</generate>"
    )
    nested = f'<condition><if condition="True">{child}</if></condition>' if wrapped else child
    descriptor.write_text(
        '<setup multiprocessing="0"><generate name="parents" count="1" target="">'
        '<key name="id" generator="IncrementGenerator"/>'
        f"{nested}</generate></setup>",
        encoding="utf-8",
    )

    DataMimicTest(test_dir=tmp_path, filename=descriptor.name).test_with_timer()

    files = sorted((tmp_path / "output" / "results").glob("children_*.json"))
    ids = [row["id"] for path in files for row in json.loads(path.read_text(encoding="utf-8"))]
    assert len(files) == 2
    assert ids == [1, 2, 3]


@pytest.mark.parametrize("wrapped", [False, True], ids=["direct", "condition-child"])
def test_finalization_failure_does_not_publish_buffered_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, wrapped: bool
) -> None:
    descriptor = tmp_path / "failed_finalize.xml"
    descriptor.write_text(
        '<setup multiprocessing="0">'
        + ('<generate name="parents" count="1" target=""><condition><if condition="True">' if wrapped else "")
        + '<generate name="rows" count="2" '
        'target="JSON(chunk_size=2)" exportUri="results">'
        '<key name="id" generator="IncrementGenerator"/>'
        "</generate>" + ("</if></condition></generate>" if wrapped else "") + "</setup>",
        encoding="utf-8",
    )

    failure = RuntimeError("finalization failed")

    def fail_finalize(_self: JsonExporter, _worker_id: int) -> None:
        raise failure

    monkeypatch.setattr(JsonExporter, "finalize_chunks", fail_finalize)
    with pytest.raises(ExportConfigError) as raised:
        DataMimicTest(test_dir=tmp_path, filename=descriptor.name).test_with_timer()

    assert raised.value.issue_code is IssueCode.EXPORT_FLUSH_FAILED
    assert raised.value.__cause__ is failure
    assert not (tmp_path / "output" / "results").exists()
    assert not list(tmp_path.glob("b????????????"))


def test_public_cleanup_removes_only_this_tasks_exporter_chunks(tmp_path: Path) -> None:
    task_chunks = create_exporter_buffer_root(tmp_path)
    unrelated_chunks = create_exporter_buffer_root(tmp_path)
    task_chunks.mkdir()
    unrelated_chunks.mkdir()
    (task_chunks / "rows_0.json").write_text("[]", encoding="utf-8")
    unrelated_file = unrelated_chunks / "rows_0.json"
    unrelated_file.write_text("[]", encoding="utf-8")

    cleanup_exporter_chunks(task_chunks)

    assert not task_chunks.exists()
    assert unrelated_file.read_text(encoding="utf-8") == "[]"


@pytest.mark.parametrize("target", ["ConsoleExporter", "JSON"])
def test_read_only_project_only_needs_writes_for_file_exports(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, target: str
) -> None:
    (tmp_path / "model.xml").write_text(
        f'<setup multiprocessing="0"><generate name="rows" count="1" target="{target}">'
        '<key name="id" constant="1"/></generate></setup>'
    )
    original_mkdir = os.mkdir
    with UnifiedBufferedExporter.buffer_io_path(tmp_path) as io_project:
        protected_parents = {tmp_path, io_project}

    def deny_project_children(path, *args, **kwargs) -> None:
        if Path(path).parent in protected_parents:
            raise PermissionError("read-only project")
        original_mkdir(path, *args, **kwargs)

    monkeypatch.setattr(os, "mkdir", deny_project_children)
    runner = DataMimicTest(test_dir=tmp_path, filename="model.xml")
    if target == "ConsoleExporter":
        runner.test_with_timer()
    else:
        with pytest.raises(ValueError, match="read-only project"):
            runner.test_with_timer()
    assert not list(tmp_path.glob("b????????????"))


def test_failed_run_cleans_owned_root_not_neighbor(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    neighbor = tmp_path / "b123456789abc"
    neighbor.mkdir()
    (neighbor / "keep").write_text("project data")
    roots: list[Path] = []

    def create_root(directory: Path) -> Path:
        root = create_exporter_buffer_root(directory)
        roots.append(root)
        return root

    def fail_finalize(_self: JsonExporter, _worker_id: int) -> None:
        raise RuntimeError("failed export")

    monkeypatch.setattr(setup_task_module, "create_exporter_buffer_root", create_root)
    monkeypatch.setattr(JsonExporter, "finalize_chunks", fail_finalize)
    (tmp_path / "bad.xml").write_text(
        '<setup><generate name="rows" count="1" target="JSON"><key name="id" constant="1"/></generate></setup>'
    )
    with pytest.raises(ExportConfigError):
        DataMimicTest(test_dir=tmp_path, filename="bad.xml").test_with_timer()
    assert len(roots) == 1 and not roots[0].exists()
    assert (neighbor / "keep").read_text() == "project data"


def test_concurrent_runs_with_same_task_id_keep_each_others_buffers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in ("first", "second"):
        (tmp_path / f"{name}.xml").write_text(
            f'<setup multiprocessing="0"><generate name="{name}" count="1" target="JSON" exportUri="{name}">'
            '<key name="id" constant="1"/></generate></setup>'
        )
    ready = Barrier(2, timeout=30)
    first_cleaned = Event()
    roots: dict[str, Path] = {}
    original_write = JsonExporter._write_data_to_buffer
    original_cleanup = setup_task_module.cleanup_exporter_chunks

    def write(exporter: JsonExporter, data: list[dict], worker: int, chunk: int) -> None:
        original_write(exporter, data, worker, chunk)
        roots[exporter.product_name] = exporter._buffer_root
        ready.wait()
        if exporter.product_name == "second":
            assert first_cleaned.wait(timeout=30)
            assert exporter._get_buffer_file(worker, chunk).exists()

    def cleanup(root: Path) -> None:
        original_cleanup(root)
        if roots.get("first") == root:
            first_cleaned.set()

    monkeypatch.setattr(JsonExporter, "_write_data_to_buffer", write)
    monkeypatch.setattr(setup_task_module, "cleanup_exporter_chunks", cleanup)
    sessions = [
        create_run_session(RunRequest(descriptor_path=tmp_path / f"{name}.xml", task_id="same-task"))
        for name in ("first", "second")
    ]
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(session.execute) for session in sessions]
        for future in futures:
            future.result()
    assert roots["first"] != roots["second"]
    assert all(not root.exists() for root in roots.values())
    assert (tmp_path / "output/first/first.json").exists()
    assert (tmp_path / "output/second/second.json").exists()


@pytest.mark.parametrize("wrapped", [False, True], ids=["direct", "condition-child"])
def test_publication_failure_preserves_exception_and_cleans_chunks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, wrapped: bool
) -> None:
    descriptor = tmp_path / "failed_publish.xml"
    descriptor.write_text(
        '<setup multiprocessing="0">'
        + ('<generate name="parents" count="1" target=""><condition><if condition="True">' if wrapped else "")
        + '<generate name="rows" count="2" '
        'target="JSON(chunk_size=2)" exportUri="results">'
        '<key name="id" generator="IncrementGenerator"/>'
        "</generate>" + ("</if></condition></generate>" if wrapped else "") + "</setup>",
        encoding="utf-8",
    )
    failure = RuntimeError("publication failed")

    def fail_publish(_self: UnifiedBufferedExporter) -> None:
        raise failure

    monkeypatch.setattr(UnifiedBufferedExporter, "save_exported_result", fail_publish)
    with pytest.raises(RuntimeError, match="publication failed") as raised:
        DataMimicTest(test_dir=tmp_path, filename=descriptor.name).test_with_timer()

    assert raised.value is failure
    assert not list(tmp_path.glob("b????????????"))


@pytest.mark.parametrize("wrapped", [False, True], ids=["direct-child", "condition-child"])
def test_nested_mixed_exporters_finish_globally_before_publishing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, wrapped: bool
) -> None:
    descriptor = tmp_path / "nested_mixed_targets.xml"
    descriptor.write_text(
        '<setup multiprocessing="0"><generate name="parents" count="1" '
        'target="JSON(chunk_size=2),CSV(chunk_size=2)" exportUri="results">'
        '<key name="id" generator="IncrementGenerator"/>'
        + ('<condition><if condition="True">' if wrapped else "")
        + '<generate name="children" count="3" '
        'target="JSON(chunk_size=2),CSV(chunk_size=2)" exportUri="results">'
        '<key name="id" generator="IncrementGenerator"/>'
        "</generate>" + ("</if></condition>" if wrapped else "") + "</generate></setup>",
        encoding="utf-8",
    )
    events: list[tuple[str, str, str]] = []
    finalize_chunks = UnifiedBufferedExporter.finalize_chunks
    save_exported_result = UnifiedBufferedExporter.save_exported_result

    def record_finalize(self: UnifiedBufferedExporter, worker_id: int) -> None:
        events.append(("finalize", self._exporter_type, self.product_name))
        finalize_chunks(self, worker_id)

    def record_publish(self: UnifiedBufferedExporter) -> None:
        events.append(("publish", self._exporter_type, self.product_name))
        save_exported_result(self)

    monkeypatch.setattr(UnifiedBufferedExporter, "finalize_chunks", record_finalize)
    monkeypatch.setattr(UnifiedBufferedExporter, "save_exported_result", record_publish)
    DataMimicTest(test_dir=tmp_path, filename=descriptor.name).test_with_timer()

    assert [phase for phase, _, _ in events] == ["finalize"] * 4 + ["publish"] * 4
    assert {(format_name, product) for _, format_name, product in events} == {
        ("json", "parents"),
        ("csv", "parents"),
        ("json", "children"),
        ("csv", "children"),
    }
    output = tmp_path / "output" / "results"
    assert sorted(path.name for path in output.glob("parents*.json")) == ["parents_0.json"]
    assert sorted(path.name for path in output.glob("children*.json")) == ["children_0.json", "children_1.json"]
    parent_csv_rows = [
        row
        for path in sorted(output.glob("parents*.csv"))
        for row in csv.DictReader(path.read_text(encoding="utf-8").splitlines())
    ]
    child_csv_rows = [
        row
        for path in sorted(output.glob("children*.csv"))
        for row in csv.DictReader(path.read_text(encoding="utf-8").splitlines())
    ]
    assert [row["id"] for row in parent_csv_rows] == ["1"]
    assert [row["id"] for row in child_csv_rows] == ["1", "2", "3"]


@pytest.mark.parametrize("multiprocessing", [False, True], ids=["single", "multi"])
def test_lazy_capture_preserves_generated_rows_in_sp_and_mp(tmp_path: Path, multiprocessing: bool) -> None:
    directory = tmp_path / ("capture_multi" if multiprocessing else "capture_single")
    directory.mkdir()
    setup = 'multiprocessing="True" numProcess="2"' if multiprocessing else 'multiprocessing="0"'
    (directory / "capture.xml").write_text(
        f'<setup {setup}><generate name="rows" count="5" target="">'
        '<key name="id" generator="IncrementGenerator"/>'
        "</generate></setup>",
        encoding="utf-8",
    )

    engine = DataMimicTest(test_dir=directory, filename="capture.xml", capture_test_result=True)
    engine.test_with_timer()

    assert engine.capture_result() == {"rows": [{"id": value} for value in range(1, 6)]}


def test_lazy_capture_registers_zero_count_product(tmp_path: Path) -> None:
    descriptor = tmp_path / "zero_capture.xml"
    descriptor.write_text(
        '<setup multiprocessing="0"><generate name="rows" count="0" target="">'
        '<key name="id" generator="IncrementGenerator"/>'
        "</generate></setup>",
        encoding="utf-8",
    )

    engine = DataMimicTest(test_dir=tmp_path, filename=descriptor.name, capture_test_result=True)
    engine.test_with_timer()

    assert engine.capture_result() == {"rows": []}


@pytest.mark.parametrize("wrapped", [False, True], ids=["direct-child", "condition-child"])
def test_lazy_capture_includes_nested_product_rows(tmp_path: Path, wrapped: bool) -> None:
    descriptor = tmp_path / "nested_capture.xml"
    child = (
        '<generate name="children" count="1" target="">'
        '<key name="parent_id" script="parent.id"/>'
        '<key name="id" generator="IncrementGenerator"/>'
        "</generate>"
    )
    nested = f'<condition><if condition="True">{child}</if></condition>' if wrapped else child
    descriptor.write_text(
        '<setup multiprocessing="0"><generate name="parents" count="2" target="">'
        '<key name="id" generator="IncrementGenerator"/>'
        f"{nested}</generate></setup>",
        encoding="utf-8",
    )

    engine = DataMimicTest(test_dir=tmp_path, filename=descriptor.name, capture_test_result=True)
    engine.test_with_timer()

    result = engine.capture_result()
    assert len(result["parents"]) == 2
    assert len(result["children"]) == 2
    assert [row["parent_id"] for row in result["children"]] == [1, 2]


@pytest.mark.parametrize("multiprocessing", [False, True], ids=["single", "multi"])
def test_memstore_readback_preserves_rows_in_sp_and_mp(tmp_path: Path, multiprocessing: bool) -> None:
    directory = tmp_path / ("mem_multi" if multiprocessing else "mem_single")
    directory.mkdir()
    setup = 'multiprocessing="True" numProcess="2"' if multiprocessing else 'multiprocessing="0"'
    (directory / "memstore.xml").write_text(
        f'<setup {setup}><memstore id="mem"/>'
        '<generate name="rows" count="5" target="mem">'
        '<key name="id" generator="IncrementGenerator"/>'
        '</generate><generate name="copy" source="mem" type="rows" distribution="ordered" target=""/>'
        "</setup>",
        encoding="utf-8",
    )

    engine = DataMimicTest(test_dir=directory, filename="memstore.xml", capture_test_result=True)
    engine.test_with_timer()

    expected = [{"id": value} for value in range(1, 6)]
    result = engine.capture_result()
    assert result == {"rows": expected, "copy": expected}


def test_zero_count_memstore_product_is_read_back_as_empty(tmp_path: Path) -> None:
    descriptor = tmp_path / "zero_memstore.xml"
    descriptor.write_text(
        '<setup multiprocessing="0"><memstore id="mem"/>'
        '<generate name="rows" count="0" target="mem">'
        '<key name="id" generator="IncrementGenerator"/>'
        '</generate><generate name="copy" source="mem" type="rows" '
        'distribution="ordered" target=""/>'
        "</setup>",
        encoding="utf-8",
    )

    engine = DataMimicTest(test_dir=tmp_path, filename=descriptor.name, capture_test_result=True)
    engine.test_with_timer()

    assert engine.capture_result() == {"rows": [], "copy": []}


@pytest.mark.parametrize("workers", [1, 2])
@pytest.mark.parametrize("active", ["if", "else-if", "else"])
def test_conditional_export_routes_only_the_executed_same_named_child(
    tmp_path: Path, workers: int, active: str
) -> None:
    def child(uri: str) -> str:
        return (
            '<generate name="children" count="3" target="JSON(chunk_size=2)" '
            f'exportUri="{uri}"><key name="id" generator="IncrementGenerator"/></generate>'
        )

    descriptor = tmp_path / "same_name.xml"
    descriptor.write_text(
        f'<setup numProcess="{workers}"><generate name="parents" count="{workers}" target=""><condition>'
        f'<if condition="{active == "if"}">{child("right" if active == "if" else "wrong_if")}</if>'
        f'<else-if condition="{active == "else-if"}">'
        f"{child('right' if active == 'else-if' else 'wrong_else_if')}</else-if>"
        f"<else>{child('right' if active == 'else' else 'wrong_else')}</else>"
        "</condition></generate></setup>",
        encoding="utf-8",
    )
    DataMimicTest(tmp_path, descriptor.name).test_with_timer()
    output = tmp_path / "output"
    assert sorted(path.name for path in output.iterdir()) == ["right"]
    files = sorted((output / "right").glob("children*.json"))
    assert len(files) == 2 * workers
    assert sorted(row["id"] for path in files for row in json.loads(path.read_text())) == sorted([1, 2, 3] * workers)


@pytest.mark.parametrize("workers", [1, 2])
def test_inactive_conditional_export_does_not_initialize_target(tmp_path: Path, workers: int) -> None:
    descriptor = tmp_path / "inactive.xml"
    descriptor.write_text(
        f'<setup numProcess="{workers}"><generate name="parents" count="2" target="">'
        '<condition><if condition="False">'
        '<generate name="children" count="3" target="unused_db" exportUri="inactive">'
        '<key name="id" generator="IncrementGenerator"/></generate>'
        "</if></condition></generate></setup>",
        encoding="utf-8",
    )
    DataMimicTest(tmp_path, descriptor.name).test_with_timer()
    assert not (tmp_path / "output").exists()
    assert not list(tmp_path.glob("b????????????"))


@pytest.mark.parametrize("page_size", [1, 4])
@pytest.mark.parametrize("workers", [1, 2])
def test_same_named_conditional_exports_keep_rows_with_their_active_destination(
    tmp_path: Path, page_size: int, workers: int
) -> None:
    descriptor = tmp_path / "alternating.xml"
    descriptor.write_text(
        f'<setup numProcess="{workers}"><generate name="parents" count="4" pageSize="{page_size}" target="">'
        '<key name="id" generator="IncrementGenerator"/><condition><if condition="id % 2 == 1">'
        '<generate name="children" count="1" target="JSON(chunk_size=2)" exportUri="odd">'
        '<key name="parent_id" script="parent.id"/></generate></if><else>'
        '<generate name="children" count="1" target="JSON(chunk_size=2)" exportUri="even">'
        '<key name="parent_id" script="parent.id"/></generate>'
        "</else></condition></generate></setup>",
        encoding="utf-8",
    )
    DataMimicTest(tmp_path, descriptor.name).test_with_timer()
    for uri, expected in [("odd", [1, 3]), ("even", [2, 4])]:
        files = sorted((tmp_path / "output" / uri).glob("children*.json"))
        assert sorted(row["parent_id"] for path in files for row in json.loads(path.read_text())) == expected


def test_direct_csv_pages_keep_the_first_learned_columns(tmp_path: Path) -> None:
    descriptor = tmp_path / "csv_pages.xml"
    descriptor.write_text(
        '<setup multiprocessing="0"><generate name="rows" count="2" pageSize="1" '
        'target="CSV(chunk_size=5)" exportUri="results">'
        '<key name="id" generator="IncrementGenerator"/><condition>'
        '<if condition="id == 1"><key name="a" constant="A"/></if>'
        '<else><key name="b" constant="B"/></else></condition></generate></setup>',
        encoding="utf-8",
    )
    DataMimicTest(tmp_path, descriptor.name).test_with_timer()
    assert (tmp_path / "output/results/rows_0.csv").read_text() == "id|a\n1|A\n2|\n"


def test_reactivated_same_named_csv_branches_keep_their_own_learned_columns(tmp_path: Path) -> None:
    def child(uri: str, first_id: int, first_field: str, later_field: str) -> str:
        return (
            f'<generate name="children" count="1" target="CSV(chunk_size=5)" exportUri="{uri}">'
            '<key name="parent_id" script="parent.id"/><condition>'
            f'<if condition="parent.id == {first_id}"><key name="{first_field}" constant="first"/></if>'
            f'<else><key name="{later_field}" constant="later"/></else></condition></generate>'
        )

    descriptor = tmp_path / "csv_branches.xml"
    descriptor.write_text(
        '<setup multiprocessing="0"><generate name="parents" count="4" pageSize="1" target="">'
        '<key name="id" generator="IncrementGenerator"/><condition><if condition="id % 2 == 1">'
        + child("odd", 1, "a", "b")
        + "</if><else>"
        + child("even", 2, "c", "d")
        + "</else></condition></generate></setup>",
        encoding="utf-8",
    )
    DataMimicTest(tmp_path, descriptor.name).test_with_timer()
    assert (tmp_path / "output/odd/children_0.csv").read_text() == "parent_id|a\n1|first\n3|\n"
    assert (tmp_path / "output/even/children_0.csv").read_text() == "parent_id|c\n2|first\n4|\n"


def test_single_product_csv_json_run_constructs_each_file_exporter_three_times(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """#555: three constructions per exporter, one per lifecycle phase, and each one is needed.

    ``register`` builds the instance that captures rows, in the process that generates them (a
    multiprocessing worker is a separate process). ``finalize_exporter_chunks`` and
    ``publish_exported_artifacts`` run later in the parent, which holds no capture instance, and the
    runtime finishes every export before publishing any, so each phase rebuilds from the same
    statement targets. Construction only copies config; rows live in the chunk files, so nothing is
    duplicated in memory or work."""
    phases: list[tuple[str, str]] = []

    def record_construction(exporter_class: type[UnifiedBufferedExporter]) -> None:
        original_init = exporter_class.__init__

        def counting_init(self: UnifiedBufferedExporter, *args: object, **kwargs: object) -> None:
            names = {frame.name for frame in traceback.extract_stack()}
            phase = next(
                name for name in ("register", "finalize_exporter_chunks", "publish_exported_artifacts") if name in names
            )
            phases.append((exporter_class.__name__, phase))
            original_init(self, *args, **kwargs)  # type: ignore[arg-type]

        monkeypatch.setattr(exporter_class, "__init__", counting_init)

    record_construction(CSVExporter)
    record_construction(JsonExporter)
    (tmp_path / "one.xml").write_text(
        '<setup multiprocessing="0"><generate name="one" count="3" target="CSV,JSON">'
        '<key name="id" generator="IncrementGenerator"/></generate></setup>',
        encoding="utf-8",
    )

    DataMimicTest(test_dir=tmp_path, filename="one.xml").test_with_timer()

    assert sorted(phases) == sorted(
        (name, phase)
        for name in ("CSVExporter", "JsonExporter")
        for phase in ("register", "finalize_exporter_chunks", "publish_exported_artifacts")
    )


@pytest.mark.parametrize("include", [False, True])
def test_included_generate_preserves_outer_pages(tmp_path: Path, include: bool) -> None:
    (tmp_path / "step.xml").write_text(
        '<setup><generate name="inner" count="1" target=""><key name="x" constant="x"/></generate></setup>',
        encoding="utf-8",
    )
    (tmp_path / "outer.xml").write_text(
        '<setup multiprocessing="0"><generate name="outer" count="3" pageSize="1" '
        'target="CSV" exportUri="results"><key name="id" generator="IncrementGenerator"/>'
        + ('<include uri="step.xml"/>' if include else "")
        + "</generate></setup>",
        encoding="utf-8",
    )
    DataMimicTest(tmp_path, "outer.xml").test_with_timer()
    assert (tmp_path / "output/results/outer.csv").read_text() == "id\n1\n2\n3\n"


def test_included_generate_publishes_its_own_files_per_parent_row(tmp_path: Path) -> None:
    (tmp_path / "step.xml").write_text(
        '<setup><generate name="inner" count="1" target="CSV" exportUri="inner">'
        '<key name="x" constant="x"/></generate></setup>',
        encoding="utf-8",
    )
    (tmp_path / "outer.xml").write_text(
        '<setup multiprocessing="0"><generate name="outer" count="3" pageSize="1" '
        'target="CSV" exportUri="outer"><key name="id" generator="IncrementGenerator"/>'
        '<include uri="step.xml"/></generate></setup>',
        encoding="utf-8",
    )
    DataMimicTest(tmp_path, "outer.xml").test_with_timer()
    assert (tmp_path / "output/outer/outer.csv").read_text() == "id\n1\n2\n3\n"
    files = list((tmp_path / "output/inner").glob("*.csv"))
    assert len(files) == 3
    assert all(path.read_text() == "x\nx\n" for path in files)


@pytest.mark.parametrize("same_name", [False, True])
def test_top_level_generates_have_independent_chunk_counters(tmp_path: Path, same_name: bool) -> None:
    second = "rows" if same_name else "other"
    (tmp_path / "twice.xml").write_text(
        '<setup multiprocessing="0"><generate name="rows" count="1" target="CSV(chunk_size=2)" exportUri="results">'
        '<key name="id" constant="1"/></generate>'
        f'<generate name="{second}" count="2" target="CSV(chunk_size=2)" exportUri="results">'
        '<key name="id" constant="2"/></generate></setup>',
        encoding="utf-8",
    )
    DataMimicTest(tmp_path, "twice.xml").test_with_timer()
    output = tmp_path / "output/results"
    assert (output / "rows_0.csv").read_text() == "id\n1\n"
    assert (output / ("rows_0_1.csv" if same_name else "other_0.csv")).read_text() == "id\n2\n2\n"
