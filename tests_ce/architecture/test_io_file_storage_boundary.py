"""Keep file storage on the file-specific public IO facade."""

from __future__ import annotations

import pytest

from datamimic_ce.engine.io import api as io_api
from datamimic_ce.engine.io.files import api as files_api


def test_packaged_dataset_surface_hides_readers_and_cache() -> None:
    assert set(files_api.__all__) == {
        "CsvRecords",
        "CsvRows",
        "HeaderedCsv",
        "JsonValue",
        "WeightedCsvRows",
        "WeightedRecords",
        "WeightedValues",
        "read_csv_records",
        "read_csv_rows",
        "read_headered_csv",
        "read_json",
        "read_weighted_frame",
        "read_weighted_records",
        "read_weighted_rows",
        "read_weighted_values",
    }
    for name in ("FileContentStorage", "FileUtil", "packaged_dataset_scope"):
        assert not hasattr(files_api, name)
        assert not hasattr(io_api, name)


def test_io_root_does_not_allow_direct_file_util_import() -> None:
    with pytest.raises(ImportError):
        exec("from datamimic_ce.engine.io.api import FileUtil")


def test_io_root_does_not_allow_aliased_file_util_import() -> None:
    with pytest.raises(ImportError):
        exec("from datamimic_ce.engine.io.api import FileUtil as IOFileUtil")


def test_io_root_does_not_allow_local_module_file_util_access() -> None:
    with pytest.raises(AttributeError):
        exec("from datamimic_ce.engine.io import api as local_api\nlocal_api.FileUtil")


def test_io_root_does_not_allow_parent_package_file_util_access() -> None:
    with pytest.raises(AttributeError):
        exec("from datamimic_ce.engine import io as parent_io\nparent_io.api.FileUtil")
