# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

import subprocess
import sys

import pytest

from script.check_installed_authoring import STDLIB_PROBE, assert_checkout_excluded, probe


def test_installed_probe_allows_paths_outside_checkout(tmp_path):
    checkout = tmp_path / "checkout"
    assert_checkout_excluded(["", str(tmp_path / "checkout-sibling")], checkout)


@pytest.mark.parametrize("entry", ["", "datamimic_ce"])
def test_installed_probe_rejects_checkout_paths(tmp_path, entry):
    checkout = tmp_path / "checkout"
    with pytest.raises(AssertionError):
        assert_checkout_excluded([str(checkout / entry)], checkout)


def test_stdlib_probe_with_authoring_child_flags_excludes_project_shadow(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("PYTHONPATH", raising=False)
    monkeypatch.delenv("PYTHONSAFEPATH", raising=False)
    (tmp_path / "dataclasses.py").write_text('raise RuntimeError("shadow dataclasses loaded")\n', encoding="utf-8")
    assert probe(STDLIB_PROBE, flags="-P") == probe(STDLIB_PROBE)
    unprotected = subprocess.run(
        [sys.executable, "-c", STDLIB_PROBE], capture_output=True, text=True, timeout=30, check=False
    )
    assert unprotected.returncode != 0 and "shadow dataclasses loaded" in unprotected.stderr
