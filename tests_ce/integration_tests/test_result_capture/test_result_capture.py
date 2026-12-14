import csv
import subprocess
import sys
from pathlib import Path

import pytest

from datamimic_ce.interfaces.python.data_mimic_test import DataMimicTest
from datamimic_ce.interfaces.python.factory import DataMimicTestFactory


@pytest.mark.parametrize("descriptor", ["explicit_1.xml", "explicit_2.xml"])
def test_explicit_capture_preserves_equal_rows_and_csv(project_dir: Path, descriptor: str) -> None:
    engine = DataMimicTest(project_dir, descriptor, capture_test_result=True)
    engine.test_with_timer()
    expected = [{"id": "same"}] * 4
    assert engine.capture_result()["entity"] == expected
    exported = []
    for output in (project_dir / "output" / engine.task_id).glob("*.csv"):
        with output.open(encoding="utf-8-sig", newline="") as stream:
            exported.extend(csv.DictReader(stream))
    assert exported == expected
    factory = DataMimicTestFactory(project_dir / descriptor, "entity")
    assert factory.create_batch(4) == expected


def test_factory_overlay_and_optimized_capture(project_dir: Path) -> None:
    descriptor = project_dir / "explicit_1.xml"
    factory = DataMimicTestFactory(descriptor, "entity")
    assert factory.create({"id": "overlay"}) == {"id": "overlay"}
    optimized = """
import sys
from datamimic_ce.interfaces.python.factory import DataMimicTestFactory

factory = DataMimicTestFactory(sys.argv[1], "entity")
if factory.create_batch(4) != [{"id": "same"}] * 4:
    raise AssertionError("Unexpected capture under optimized Python")
"""
    subprocess.run([sys.executable, "-O", "-c", optimized, str(descriptor)], check=True)
