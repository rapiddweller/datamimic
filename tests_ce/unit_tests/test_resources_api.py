# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

"""Resource API contract tests."""

import os
import subprocess
import sys
from importlib.resources.abc import Traversable
from pathlib import Path
from zipfile import ZipFile

import datamimic_ce.resources as resources
from datamimic_ce.resources import api


def test_demo_root_passes_package_object(monkeypatch):
    calls = []
    original = api._resource_files

    def check_anchor(anchor):
        assert anchor is resources
        calls.append(anchor)
        return original(anchor)

    monkeypatch.setattr(api, "_resource_files", check_anchor)
    assert isinstance(api.demo_root(), Traversable)
    assert calls == [resources]
    assert "demo-ecommerce" in set(api.demo_names())
    assert "not-a-packaged-demo" not in set(api.demo_names())


def test_demo_resources_in_zip(tmp_path):
    root = Path(__file__).resolve().parents[2]
    archive = tmp_path / "resources.zip"
    with ZipFile(archive, "w") as bundle:
        bundle.writestr("datamimic_ce/__init__.py", "")
        for path in (root / "datamimic_ce" / "resources").rglob("*"):
            if path.is_file() and "__pycache__" not in path.parts:
                bundle.write(path, path.relative_to(root).as_posix())
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            (
                "from datamimic_ce.resources.api import demo_root, demo_names; "
                "assert 'demo-ecommerce' in set(demo_names()); "
                "assert b'<setup' in demo_root().joinpath('demo-ecommerce', 'datamimic.xml').read_bytes()\n"
                "try:\n"
                "    demo_root().joinpath('missing-descriptor.xml').read_bytes()\n"
                "except FileNotFoundError:\n"
                "    pass\n"
                "else:\n"
                "    raise AssertionError('missing resource did not raise FileNotFoundError')\n"
            ),
        ],
        cwd=tmp_path,
        env=dict(os.environ, PYTHONPATH=str(archive)),
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 0, result.stderr
