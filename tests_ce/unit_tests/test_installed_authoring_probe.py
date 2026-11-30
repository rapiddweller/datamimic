# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

import pytest

from script.check_installed_authoring import assert_checkout_excluded


def test_installed_probe_allows_paths_outside_checkout(tmp_path):
    checkout = tmp_path / "checkout"
    assert_checkout_excluded(["", str(tmp_path / "checkout-sibling")], checkout)


@pytest.mark.parametrize("entry", ["", "datamimic_ce"])
def test_installed_probe_rejects_checkout_paths(tmp_path, entry):
    checkout = tmp_path / "checkout"
    with pytest.raises(AssertionError):
        assert_checkout_excluded([str(checkout / entry)], checkout)
