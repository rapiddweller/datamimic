from __future__ import annotations

import csv
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from datamimic_ce.engine.io.api import ExportSettings, cleanup_exporter_chunks, new_export_settings
from datamimic_ce.engine.io.exporters.core.unified_buffered_exporter import FileIdentity, UnifiedBufferedExporter
from datamimic_ce.engine.io.exporters.formats.csv_exporter import CSVExporter
from datamimic_ce.engine.io.exporters.formats.json_exporter import JsonExporter
from datamimic_ce.errors import ExportConfigError, IssueCode
from datamimic_ce.interfaces.python.data_mimic_test import DataMimicTest
from datamimic_ce.interfaces.python.datamimic import DataMimic

REPO = Path(__file__).resolve().parents[2]
# A run stages below "b" and 48 random bits; stale directories from earlier layouts keep the old prefix.
STAGING = "b" + "?" * 12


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
    assert not list(tmp_path.glob(STAGING))


@pytest.mark.parametrize(
    "target",
    [
        "JSON(chunk_size=1),JSON(chunk_size=2)",
        "JSON,JSON(encoding='latin-1')",
        "CSV(delimiter='|'),CSV(delimiter=';')",
    ],
)
def test_conflicting_file_targets_fail_before_writing(tmp_path: Path, target: str) -> None:
    descriptor = tmp_path / "conflicting.xml"
    descriptor.write_text(
        f'<setup rngSeed="7"><generate name="rows" count="2" target="{target}">'
        '<key name="id" generator="IncrementGenerator"/></generate></setup>',
        encoding="utf-8",
    )
    with pytest.raises(ExportConfigError, match="Conflicting"):
        DataMimic(descriptor, task_id="daily").parse_and_execute()
    assert list(tmp_path.iterdir()) == [descriptor]


def test_two_xlsx_spellings_dispatch_twice_but_finalize_once(tmp_path: Path) -> None:
    from openpyxl import load_workbook

    descriptor = tmp_path / "same.xml"
    descriptor.write_text(
        '<setup multiprocessing="0"><generate name="rows" count="2" target="XLSX,XLSX()">'
        '<key name="id" generator="IncrementGenerator"/></generate></setup>',
        encoding="utf-8",
    )
    DataMimic(descriptor, task_id="daily").parse_and_execute()
    (output,) = (tmp_path / "output" / "daily").iterdir()
    workbook = load_workbook(output, read_only=True)
    try:
        assert list(workbook.active.values) == [("id",), (1,), (2,), (1,), (2,)]
    finally:
        workbook.close()


@pytest.mark.parametrize("task_id", ["daily", "daily[2]", "a/b", "a[1]/b[2]"])
@pytest.mark.parametrize("stale_worker", [1, 999])
def test_publish_uses_only_contributing_workers_and_literal_task_id(
    tmp_path: Path, task_id: str, stale_worker: int
) -> None:
    descriptor = tmp_path / "rows.xml"
    descriptor.write_text(
        '<setup multiprocessing="0"><generate name="rows" count="2" target="JSON">'
        '<key name="id" generator="IncrementGenerator"/></generate></setup>',
        encoding="utf-8",
    )
    stale = tmp_path / f"temp_result_{task_id}_pid_{stale_worker}_exporter_json_product_rows"
    stale.mkdir(parents=True)
    (stale / "rows_15.json").write_text('[{"id":999}', encoding="utf-8")
    other = tmp_path / "temp_result_daily2_pid_1_exporter_json_product_rows"
    other.mkdir()
    untouched = other / "rows.json"
    untouched.write_text("other task", encoding="utf-8")

    DataMimic(descriptor, task_id=task_id).parse_and_execute()

    output = tmp_path / "output" / task_id
    assert list(output.iterdir()) == [output / "rows.json"]
    assert json.loads((output / "rows.json").read_text(encoding="utf-8")) == [{"id": 1}, {"id": 2}]
    assert untouched.read_text(encoding="utf-8") == "other task"
    assert (stale / "rows_15.json").read_text(encoding="utf-8") == '[{"id":999}'
    assert set(tmp_path.rglob("*_pid_*_exporter_*")) == {other, stale}


def test_retry_excludes_unfinished_chunks_from_the_same_worker(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from datamimic_ce.engine.runtime.tasks.generate import task

    descriptors = Path(__file__).parent / "test_exporter" / "descriptors"
    descriptor = tmp_path / "rows.xml"
    descriptor.write_bytes((descriptors / "interrupted.xml").read_bytes())

    def interrupt(*args: object) -> None:
        raise InterruptedError("before finalization")

    def fail_cleanup(settings: ExportSettings) -> None:
        raise PermissionError(settings.buffer_root)

    with monkeypatch.context() as patch:
        patch.setattr(task, "complete_exports", interrupt)
        patch.setattr(task, "cleanup_exporter_chunks", fail_cleanup)
        with pytest.raises(InterruptedError, match="before finalization"):
            DataMimic(descriptor, task_id="daily").parse_and_execute()

    stale = {path: path.read_bytes() for path in tmp_path.glob(f"{STAGING}/*/rows_*.json")}
    assert {path.name for path in stale} == {"rows_0.json", "rows_1.json"}
    assert not (tmp_path / "output").exists()

    descriptor.write_bytes((descriptors / "retry.xml").read_bytes())
    DataMimic(descriptor, task_id="daily").parse_and_execute()

    output = tmp_path / "output" / "daily"
    assert list(output.iterdir()) == [output / "rows_0.json"]
    assert json.loads((output / "rows_0.json").read_bytes()) == [{"id": 1}]
    assert all(path.read_bytes() == data for path, data in stale.items())


def test_missing_finalized_file_fails_publication(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    descriptor = tmp_path / "rows.xml"
    descriptor.write_text(
        '<setup multiprocessing="0"><generate name="rows" count="1" target="JSON">'
        '<key name="id" constant="1"/></generate></setup>',
        encoding="utf-8",
    )
    finalize = JsonExporter.finalize_chunks

    def displace_chunk(exporter: JsonExporter, worker_id: int) -> None:
        finalize(exporter, worker_id)
        chunk = next(tmp_path.glob(f"{STAGING}/*/rows.json"))
        chunk.rename(tmp_path / chunk.name)

    monkeypatch.setattr(JsonExporter, "finalize_chunks", displace_chunk)
    with pytest.raises(FileNotFoundError) as caught:
        DataMimicTest(tmp_path, descriptor.name).test_with_timer()

    assert Path(caught.value.filename).name == "rows.json"
    assert not list(tmp_path.glob(STAGING))


def test_distinct_target_spellings_share_one_completed_file(tmp_path: Path) -> None:
    descriptor = tmp_path / "same.xml"
    descriptor.write_text(
        '<setup multiprocessing="0"><generate name="rows" count="2" target="JSON,JSON()">'
        '<key name="id" generator="IncrementGenerator"/></generate></setup>',
        encoding="utf-8",
    )
    engine = DataMimicTest(tmp_path, descriptor.name)
    engine.test_with_timer()

    (output,) = (tmp_path / "output" / engine.task_id).iterdir()
    assert output.name == "rows.json"
    assert json.loads(output.read_text(encoding="utf-8")) == [{"id": 1}, {"id": 2}] * 2


def test_cleanup_removes_only_the_current_invocations_files(tmp_path: Path) -> None:
    first = new_export_settings(tmp_path, "utf-8", ",", "\n", False)
    second = new_export_settings(tmp_path, "utf-8", ",", "\n", False)
    assert not list(tmp_path.iterdir())
    first.buffer_root.mkdir()
    second.buffer_root.mkdir()
    other = second.buffer_root / "rows.json"
    other.write_text("[]", encoding="utf-8")
    cleanup_exporter_chunks(first)
    assert not first.buffer_root.exists()
    assert other.read_text(encoding="utf-8") == "[]"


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

    def fail_publish(_self: UnifiedBufferedExporter, _moved: set[FileIdentity]) -> None:
        raise failure

    monkeypatch.setattr(UnifiedBufferedExporter, "save_exported_result", fail_publish)
    with pytest.raises(RuntimeError, match="publication failed") as raised:
        DataMimicTest(test_dir=tmp_path, filename=descriptor.name).test_with_timer()

    assert raised.value is failure
    assert not list(tmp_path.glob(STAGING))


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

    def record_publish(self: UnifiedBufferedExporter, moved: set[FileIdentity]) -> None:
        events.append(("publish", self._exporter_type, self.product_name))
        save_exported_result(self, moved)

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
@pytest.mark.parametrize("target", ["mem", "mem()", "'mem'"])
def test_memstore_readback_preserves_rows_in_sp_and_mp(tmp_path: Path, multiprocessing: bool, target: str) -> None:
    directory = tmp_path / ("mem_multi" if multiprocessing else "mem_single")
    directory.mkdir()
    setup = 'multiprocessing="True" numProcess="2"' if multiprocessing else 'multiprocessing="0"'
    (directory / "memstore.xml").write_text(
        f'<setup {setup}><memstore id="mem"/>'
        f'<generate name="rows" count="5" target="{target}">'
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
    assert not list(tmp_path.glob(STAGING))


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


def test_single_product_csv_json_run_constructs_each_file_exporter_once_per_owner(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Equivalent spellings and completion reuse the same writer."""
    constructed: list[str] = []

    def record_construction(exporter_class: type[UnifiedBufferedExporter]) -> None:
        original_init = exporter_class.__init__

        def counting_init(self: UnifiedBufferedExporter, *args: object, **kwargs: object) -> None:
            constructed.append(exporter_class.__name__)
            original_init(self, *args, **kwargs)  # type: ignore[arg-type]

        monkeypatch.setattr(exporter_class, "__init__", counting_init)

    record_construction(CSVExporter)
    record_construction(JsonExporter)
    (tmp_path / "one.xml").write_text(
        '<setup multiprocessing="0"><generate name="one" count="3" target="CSV,CSV(),JSON,JSON()">'
        '<key name="id" generator="IncrementGenerator"/></generate></setup>',
        encoding="utf-8",
    )

    DataMimicTest(test_dir=tmp_path, filename="one.xml").test_with_timer()

    assert sorted(constructed) == ["CSVExporter", "JsonExporter"]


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


@pytest.mark.parametrize("workers", [1, 2])
@pytest.mark.parametrize("shared_store", [False, True], ids=["separate-store", "shared-store"])
def test_same_named_memstore_producers_export_only_their_executed_rows(
    tmp_path: Path, workers: int, shared_store: bool
) -> None:
    second_store = "mem" if shared_store else "other"
    descriptor = tmp_path / "conditional_memstore.xml"
    descriptor.write_text(
        f'<setup multiprocessing="True" numProcess="{workers}">'
        '<memstore id="mem"/><memstore id="other"/>'
        '<generate name="parents" count="4" pageSize="1" target="">'
        '<key name="id" generator="IncrementGenerator"/>'
        '<condition><if condition="this.id % 2 == 1"><generate name="rows" count="1" target="mem">'
        '<key name="branch" constant="odd"/></generate></if>'
        f'<else><generate name="rows" count="1" target="{second_store}">'
        '<key name="branch" constant="even"/></generate></else></condition></generate>'
        '<generate name="first_copy" source="mem" type="rows" distribution="ordered" target=""/>'
        + (
            '<generate name="second_copy" source="other" type="rows" distribution="ordered" target=""/>'
            if not shared_store
            else ""
        )
        + "</setup>",
        encoding="utf-8",
    )
    engine = DataMimicTest(test_dir=tmp_path, filename=descriptor.name, capture_test_result=True)
    engine.test_with_timer()

    result = engine.capture_result()
    odd = [{"branch": "odd"}] * 2
    even = [{"branch": "even"}] * 2
    assert result["first_copy"] == (odd + even if shared_store else odd)
    if not shared_store:
        assert result["second_copy"] == even
    assert len(result["rows"]) == 4


@pytest.mark.parametrize("targets", ["JSON(chunk_size=2)", "JSON,CSV"])
def test_failed_second_move_reports_the_exact_published_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, targets: str
) -> None:
    import shutil

    from datamimic_ce.engine.io.exporters.core.unified_buffered_exporter import ExporterError

    (tmp_path / "rows.xml").write_text(
        f'<setup multiprocessing="0"><generate name="rows" count="3" target="{targets}" exportUri="results">'
        '<key name="id" generator="IncrementGenerator"/></generate></setup>',
        encoding="utf-8",
    )
    output = tmp_path / "output" / "results"
    output.mkdir(parents=True)
    for name in ("rows_0.json", "rows_1.json", "rows.json", "rows.csv"):
        (output / name).write_text("prior", encoding="utf-8")
    before = set(output.iterdir())
    move = shutil.move
    moved = []
    failure = OSError(28, "simulated full disk")

    def fail_second(source: Path, destination: Path) -> str:
        if moved:
            raise failure
        actual = move(source, destination)
        moved.append(Path(actual))
        return actual

    monkeypatch.setattr(shutil, "move", fail_second)
    with pytest.raises(ExporterError) as caught:
        DataMimicTest(test_dir=tmp_path, filename="rows.xml").test_with_timer()
    assert caught.value.__cause__ is failure
    assert len(moved) == 1
    assert caught.value.published_files == tuple(moved)
    assert set(output.iterdir()) - before == set(moved)
    assert all(path.read_text(encoding="utf-8") == "prior" for path in before)
    assert str(tmp_path) not in str(caught.value)
    assert not list(tmp_path.glob(STAGING))


@pytest.mark.parametrize("publish_fails", [False, True])
def test_cleanup_failure_never_replaces_publication_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, publish_fails: bool
) -> None:
    from datamimic_ce.engine.runtime.tasks.generate import task

    directory = tmp_path / "work"
    _write_descriptor(directory, multiprocessing=False)
    publish_failure = OSError("publication failed")
    cleanup_failure = PermissionError("cleanup failed")

    def fail_cleanup(*args: object) -> None:
        raise cleanup_failure

    def fail_publish(self: UnifiedBufferedExporter, _moved: set[FileIdentity]) -> None:
        raise publish_failure

    monkeypatch.setattr(task, "cleanup_exporter_chunks", fail_cleanup)
    if publish_fails:
        monkeypatch.setattr(UnifiedBufferedExporter, "save_exported_result", fail_publish)
    with pytest.raises(OSError) as caught:
        DataMimicTest(test_dir=directory, filename="rows.xml").test_with_timer()
    assert caught.value is (publish_failure if publish_fails else cleanup_failure)
    if publish_fails:
        assert any("PermissionError" in note for note in caught.value.__notes__)


def test_one_product_can_use_distinct_json_formats_and_version_dbunit(tmp_path: Path) -> None:
    descriptor = tmp_path / "formats.xml"
    descriptor.write_text(
        '<setup multiprocessing="0"><generate name="rows" count="2" pageSize="1" '
        'target="JSON,JSON(use_ndjson=True),DbUnit" exportUri="results">'
        '<key name="id" generator="IncrementGenerator"/></generate></setup>',
        encoding="utf-8",
    )
    output = tmp_path / "output" / "results"
    output.mkdir(parents=True)
    original = output / "rows.dbunit.xml"
    original.write_text("existing", encoding="utf-8")
    DataMimic(descriptor).parse_and_execute()

    expected = [{"id": 1}, {"id": 2}]
    assert json.loads((output / "rows.json").read_text(encoding="utf-8")) == expected
    assert [json.loads(line) for line in (output / "rows.ndjson").read_text(encoding="utf-8").splitlines()] == expected
    assert original.read_text(encoding="utf-8") == "existing"
    assert (output / "rows.dbunit_1.xml").read_text(encoding="utf-8").count("<rows ") == 2
    assert not list(tmp_path.glob(STAGING))
