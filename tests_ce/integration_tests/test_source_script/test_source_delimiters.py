# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

from pathlib import Path

from datamimic_ce.interfaces.python.data_mimic_test import DataMimicTest


def test_scripted_rows_and_nested_sources_receive_their_own_delimiters(project_dir: Path) -> None:
    run = DataMimicTest(test_dir=project_dir, filename="delimiters.xml", capture_test_result=True)
    run.test_with_timer()
    assert run.capture_result() == {
        "products": [{"id": i, "label": "active | [[tag!", "late": "row active"} for i in range(1, 5)],
        "batches": [{"selected_label": "active | [[tag!", "items": [{"id": 1, "label": "@tag]] | active"}]}],
    }
