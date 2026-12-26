# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

import json
from pathlib import Path

import pytest

from benchmarks.generation import run


def test_same_row_count_does_not_hide_changed_output(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys) -> None:
    fixtures = Path(__file__).parent
    reference = tmp_path / "reference.json"
    current = tmp_path / "current.json"
    args = ["--iterations", "1", "--warmup", "0"]
    monkeypatch.setattr(run, "DEFAULT_WORKLOADS_DIR", fixtures / "reference")
    assert run.main([*args, "--output", str(reference)]) == 0
    compare = [*args, "--compare-output", str(reference), "--output", str(current)]
    assert run.main(compare) == 0
    assert "Output matches" in capsys.readouterr().out

    monkeypatch.setattr(run, "DEFAULT_WORKLOADS_DIR", fixtures / "changed")
    assert run.main(compare) == 1
    assert "orders: row count or output digest differs" in capsys.readouterr().err
    before, after = (json.loads(path.read_text(encoding="utf-8"))["results"][0] for path in (reference, current))
    assert before["rows"] == after["rows"] == 3
    assert before["digest_sha256"] != after["digest_sha256"]


def test_reference_must_be_unambiguous_and_complete(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys) -> None:
    monkeypatch.setattr(run, "DEFAULT_WORKLOADS_DIR", Path(__file__).parent / "reference")
    reference = tmp_path / "reference.json"
    args = ["--iterations", "1", "--warmup", "0"]
    assert run.main([*args, "--output", str(reference)]) == 0
    assert "n/a" in capsys.readouterr().out
    report = json.loads(reference.read_text(encoding="utf-8"))
    (entry,) = report["results"]
    compare = [*args, "--compare-output", str(reference)]
    alias = tmp_path / "alias.json"
    alias.hardlink_to(reference)
    for output in (reference, alias):
        with pytest.raises(SystemExit, match="2"):
            run.main([*compare, "--output", str(output)])
    assert json.loads(reference.read_text(encoding="utf-8")) == report

    for changes, reason in [
        ({"scale": 0.5}, "scale differs"),
        ({"results": []}, "orders: missing from reference"),
        ({"results": [entry, dict(entry, name="extra")]}, "extra: missing from current run"),
        ({"results": [entry, entry]}, "duplicate"),
        ({"results": [dict(entry, digest_match=False)]}, "non-deterministic"),
        ({"results": [dict(entry, rows=2)]}, "row count"),
    ]:
        reference.write_text(json.dumps(report | changes), encoding="utf-8")
        assert run.main(compare) == 1
        assert reason in capsys.readouterr().err
