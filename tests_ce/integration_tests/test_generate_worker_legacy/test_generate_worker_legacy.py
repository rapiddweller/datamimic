# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

import json
import os
import shutil
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import patch

import pytest

from datamimic_ce.domains.api import RunSeed
from datamimic_ce.engine.runtime import process_titles
from datamimic_ce.engine.runtime.contracts import RunRequest
from datamimic_ce.engine.runtime.lifecycle.runner import create_run_session
from datamimic_ce.engine.runtime.tasks.generate.task import GenerateTask
from datamimic_ce.engine.runtime.tasks.generate.workers.multiprocessing_generate_worker import (
    MultiprocessingGenerateWorker,
)
from datamimic_ce.engine.runtime.tasks.generate.workers.worker_protocol import Invocation
from datamimic_ce.errors import ErrorCode, IssueCode, MissingMemstoreProductError, TaskConfigError

MODELS = Path(__file__).parent
TASK_ID = "baseline-task"
_legacy_chunk = MultiprocessingGenerateWorker.mp_wrapper
ORDERS = [
    {"id": 1, "draw": 6730},
    {"id": 2, "draw": 2030},
    {"id": 3, "draw": 3975},
    {"id": 4, "draw": 6730},
    {"id": 5, "draw": 2030},
]
ARTIFACTS = {
    "orders.json": b'[\n{"id": 1, "draw": 6730},\n{"id": 2, "draw": 2030}\n,\n{"id": 3, "draw": 3975}]',
    "orders_1.json": b'[\n{"id": 4, "draw": 6730},\n{"id": 5, "draw": 2030}]',
    "lines.json": b'[\n{"order_id": 1}\n,\n{"order_id": 2}\n,\n{"order_id": 3}]',
    "lines_1.json": b'[\n{"order_id": 4}\n,\n{"order_id": 5}]',
}


def _record_legacy_chunk(args):
    """In the actual spawned child, observe the native title call and user stdout."""
    _, stmt, worker, start, stop, page_size, _ = args
    titles = []
    stdout = StringIO()
    probe = {"pid": os.getpid(), "range": [start, stop], "page_size": page_size, "titles": titles}
    try:
        with patch.object(process_titles, "set_process_title", titles.append), redirect_stdout(stdout):
            result = _legacy_chunk(args)
        probe.update(
            count=result.produced_rows,
            rows=list(result.items()),
            exports=[
                [receipt.product_name, receipt.export_uri, list(receipt.targets), sorted(workers)]
                for receipt, workers in result.exports.items()
            ],
            nested=len(result.nested_exports),
        )
        return result
    finally:
        probe["stdout"] = stdout.getvalue().splitlines()
        path = Path(os.environ["DM_TEST_LEGACY_PROBES"]) / f"{stmt.name}-{worker}.json"
        path.write_text(json.dumps(probe), encoding="utf-8")


@pytest.fixture
def legacy_run(tmp_path, monkeypatch):
    for model in MODELS.glob("*.xml"):
        shutil.copyfile(model, tmp_path / model.name)
    probes = tmp_path / "probes"
    probes.mkdir()
    monkeypatch.setenv("DM_TEST_LEGACY_PROBES", str(probes))
    monkeypatch.setattr(MultiprocessingGenerateWorker, "mp_wrapper", staticmethod(_record_legacy_chunk))

    def run(name):
        return create_run_session(RunRequest(tmp_path / f"{name}.xml", task_id=TASK_ID, test_mode=True))

    return run, probes


def _probe(probes, name, worker):
    result = json.loads((probes / f"{name}-{worker}.json").read_text(encoding="utf-8"))
    assert result["pid"] != os.getpid(), "the fixture must run in a fresh child"
    start, stop = result["range"]
    assert result["titles"] == [
        f"datamimic-ce: worker gen[w{worker}] pid={result['pid']} task=baseline stmt={name} chunk={start}-{stop}"
    ]
    return result


def _invocation(probe, worker, total, workers):
    start, stop = probe["range"]
    plan = Invocation.model_validate(
        {
            "chunk": {"task_id": TASK_ID, "plan_id": "observed-plan", "worker_id": worker},
            "total_count": total,
            "worker_count": workers,
            "start": start,
            "stop": stop,
            "page_size": probe["page_size"],
        }
    )
    assert (plan.start, plan.stop) == (start, stop)


def test_seeded_fixed_schedule_legacy_worker_baseline(legacy_run, monkeypatch, tmp_path):
    run, probes = legacy_run
    resolve_workers = GenerateTask._determine_num_workers

    def fixed_schedule(context, statement):
        chosen = resolve_workers(context, statement)
        if statement.name in {"orders", "readback"}:
            assert chosen == 1  # Production seed policy continues to refuse parallelism.
            return 2
        return chosen

    monkeypatch.setattr(GenerateTask, "_determine_num_workers", staticmethod(fixed_schedule))
    session = run("seeded")
    captured = session.execute().captured
    assert list(captured) == ["lines", "orders", "readback"]
    assert [list(row) for row in captured["orders"]] == [["id", "draw"]] * 5
    assert captured["orders"] == captured["readback"] == ORDERS
    assert list(session.memstore_rows("cache", "orders")) == ORDERS
    lines = [{"order_id": number} for number in range(1, 6)]
    assert captured["lines"] == lines
    artifacts = tmp_path / "output" / TASK_ID
    expected = ARTIFACTS
    if os.name == "nt":
        # Legacy Windows chunks use CRLF, then publication appends one LF.
        expected = {name: content.replace(b"\n", b"\r\n") + b"\n" for name, content in ARTIFACTS.items()}
    actual = {path.name: path.read_bytes() for path in artifacts.glob("*.json")}
    assert actual.keys() == expected.keys()
    # Legacy publication can assign the suffixed name to either chunk.
    for product in ("orders", "lines"):
        names = (f"{product}.json", f"{product}_1.json")
        assert sorted(actual[name] for name in names) == sorted(expected[name] for name in names)

    for worker, start, stop in [(1, 0, 3), (2, 3, 5)]:
        produced = _probe(probes, "orders", worker)
        readback = _probe(probes, "readback", worker)
        for result in (produced, readback):
            assert result["range"] == [start, stop]
            assert result["page_size"] == 2
            assert result["count"] == stop - start
            assert result["nested"] == 0  # Statements do not appear in top-level replies.
            _invocation(result, worker, 5, 2)
        assert produced["rows"] == [["orders|lines", lines[start:stop]], ["orders", ORDERS[start:stop]]]
        assert readback["rows"] == [["readback", ORDERS[start:stop]]]
        assert [line for line in produced["stdout"] if line.startswith("orders:")] == [
            f"orders: {row}" for row in ORDERS[start:stop]
        ]
        assert produced["exports"] == [
            ["orders", None, ["ConsoleExporter", "JSON", "cache"], [worker]],
            ["lines", None, ["JSON"], [worker]],
        ]


def test_unseeded_surplus_workers_and_zero_count(legacy_run, monkeypatch):
    run, probes = legacy_run
    monkeypatch.setattr(RunSeed, "create", classmethod(lambda cls, seed: cls(seed, b"\x07" * 32)))
    captured = run("tails").execute().captured
    assert list(captured) == ["tiny", "zero"]
    assert captured["tiny"] == [{"digest": "d4fb60b7af6a38fdf5cae02482a3f066028edb23260833705717d06e3e4d7a1d"}]
    assert captured["zero"] == []
    for worker, span in enumerate(([0, 1], [1, 1], [2, 1]), 1):
        observed = _probe(probes, "tiny", worker)
        assert observed["range"] == span
        assert observed["count"] == int(worker == 1)
        assert observed["exports"] == [["tiny", None, [], [worker]]]
        assert observed["rows"] == ([["tiny", captured["tiny"]]] if worker == 1 else [])
        _invocation(observed, worker, 1, 3)
    assert not list(probes.glob("zero-*.json"))


@pytest.mark.parametrize(
    "model, error_type", [("failure", MissingMemstoreProductError), ("assertion", TaskConfigError)]
)
def test_nested_include_failures_cross_real_worker(legacy_run, model, error_type):
    run, probes = legacy_run
    with pytest.raises(error_type) as failed:
        run(model).execute()
    error = failed.value
    assert type(error) is error_type
    assert _probe(probes, "outer", 1)["range"] == [0, 1]
    if isinstance(error, MissingMemstoreProductError):
        assert isinstance(error, KeyError)
        assert error.product_type == "not_written"
        assert error.code is ErrorCode.INVALID_SOURCE
        assert error.args == ("Data naming 'not_written' is empty in memstore",)
    else:
        assert error.code is ErrorCode.TASK_CONFIG
        assert error.issue_code is IssueCode.TASK_ASSERT_FAILED
        assert error.location.element_tag == "assert"
        assert error.location.attribute == "condition"
        assert error.location.descriptor_path == "assertion-step.xml"
        assert error.location.include_chain == ("assertion.xml",)
        assert "Legacy worker assertion" in str(error)
