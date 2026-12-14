# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

from pathlib import Path

import pytest

from datamimic_ce.engine.dsl.parsers.input.resource import resource_reader_scope
from datamimic_ce.engine.io.files import api
from datamimic_ce.engine.io.files.cache import FileContentStorage


def test_packaged_read_and_override_use_their_respective_readers(tmp_path: Path) -> None:
    package = tmp_path / "package"
    package.mkdir()
    bundled = package / "data.csv"
    bundled.write_text("name\ninstalled\n")
    override = tmp_path / "override.csv"
    override.write_text("name\ndisk\n")
    with resource_reader_scope(lambda path: b"name\ncontext\n"):
        assert api.read_csv_records(bundled, package, ",") == [{"name": "installed"}]
        assert api.read_csv_records(override, package, ",") == [{"name": "context"}]


def test_headered_cache_preserves_identity_and_rejects_invalid_shape(tmp_path: Path) -> None:
    path = tmp_path / "data.csv"
    path.write_text("name,weight\na,1\n")
    key = str(tmp_path / "cache-key")
    try:
        first = api.read_headered_csv(path, tmp_path, ",", key)
        assert first == ({"name": 0, "weight": 1}, [("a", "1")])
        assert api.read_headered_csv(path, tmp_path, ",", key) is first
        FileContentStorage._file_data_cache[key] = ["invalid"]
        with pytest.raises(ValueError, match="invalid shape"):
            api.read_headered_csv(path, tmp_path, ",", key)
    finally:
        FileContentStorage._file_data_cache.pop(key, None)
        FileContentStorage._file_signatures.pop(key, None)
        FileContentStorage._file_variants.pop(key, None)


def test_headered_cache_tracks_separator_and_accepts_preloaded_values(tmp_path: Path) -> None:
    path = tmp_path / "data.csv"
    path.write_text("name,weight\na,1\n")
    key = str(path)
    try:
        comma = api.read_headered_csv(path, tmp_path, ",", key)
        assert api.read_headered_csv(path, tmp_path, ",", key) is comma
        assert api.read_headered_csv(path, tmp_path, ";", key) == ({"name,weight": 0}, [("a,1",)])
        assert api.read_headered_csv(path, tmp_path, ",", key) == comma
    finally:
        FileContentStorage._file_data_cache.pop(key, None)
        FileContentStorage._file_signatures.pop(key, None)
        FileContentStorage._file_variants.pop(key, None)

    preload_key = str(tmp_path / "virtual")
    preloaded = ({"name": 0}, [("cached",)])
    try:
        FileContentStorage._file_data_cache[preload_key] = preloaded
        assert api.read_headered_csv(path, tmp_path, ",", preload_key) is preloaded
    finally:
        FileContentStorage._file_data_cache.pop(preload_key, None)
        FileContentStorage._file_signatures.pop(preload_key, None)
        FileContentStorage._file_variants.pop(preload_key, None)
