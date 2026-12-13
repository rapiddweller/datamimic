import shutil
from pathlib import Path
from xml.etree import ElementTree

import pytest

from datamimic_ce.interfaces.python.data_mimic_test import DataMimicTest

_DIR = Path(__file__).resolve().parent


@pytest.mark.parametrize(
    ("page_size", "workers", "options", "expected"),
    [
        (100, 1, "", slice(None)),
        (7, 1, "", slice(None)),
        (2, 1, "", slice(None)),
        (1, 1, "", slice(None)),
        (5, 2, "", slice(None)),
        (5, 1, 'offset="3" columns="id"', slice(3, None)),
        (3, 1, """where="id != 'FOOD'" columns="id" """, slice(1, None)),
        (3, 1, 'offset="24" count="9" cyclic="true"', slice(24, None)),
    ],
)
def test_iterate_reads_a_dbunit_table_via_sourceentity(tmp_path, page_size, workers, options, expected):
    shutil.copytree(_DIR / "data", tmp_path / "data")
    xml = (
        (_DIR / "read_shop.xml")
        .read_text()
        .replace("<setup>", f'<setup multiprocessing="{workers > 1}" numProcess="{workers}">')
    )
    xml = xml.replace("<iterate ", f'<iterate pageSize="{page_size}" {options} ')
    (tmp_path / "read_shop.xml").write_text(xml)
    engine = DataMimicTest(test_dir=tmp_path, filename="read_shop.xml", capture_test_result=True)
    engine.test_with_timer()
    cats = engine.capture_result()["cats"]
    ids = [row.attrib["id"] for row in ElementTree.parse(_DIR / "data/shop.dbunit.xml").findall("db_category")]
    assert len(set(ids)) == 28
    selected = ids[expected]
    assert [row["id"] for row in cats] == ((selected * 3)[:9] if "cyclic" in options else selected)
    if "columns" in options:
        assert all(set(row) == {"id"} for row in cats)
