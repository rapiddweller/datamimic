# DATAMIMIC
# Copyright (c) 2023-2025 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License.
# See LICENSE file for the full text of the license.
# For questions and support, contact: info@rapiddweller.com


from datamimic_ce.engine.dsl.vocabulary.product_identity import capture_product_name
from datamimic_ce.engine.io.contracts import Exporter


class TestResultExporter(Exporter):
    """Accumulate the run's native rows without copying earlier batches on every delivery."""

    __test__ = False

    def __init__(self) -> None:
        self._storage: dict[str, list[object]] = {}
        self._exposed = False

    def consume(self, product: tuple) -> None:
        name, data, *_ = product
        name = capture_product_name(name)
        # Once the live mapping escapes, a caller can retain any current list.
        # Preserve these snapshots and the original error for non-list input.
        if self._exposed or not isinstance(data, list):
            self._storage[name] = self._storage.get(name, []) + data
        else:
            self._storage.setdefault(name, []).extend(data)

    def get_result(self) -> dict[str, list[object]]:
        self._exposed = True
        return self._storage
