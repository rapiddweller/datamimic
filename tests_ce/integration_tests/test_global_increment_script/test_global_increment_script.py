# DATAMIMIC
# Copyright (c) 2023-2025 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License.
# See LICENSE file for the full text of the license.
# For questions and support, contact: info@rapiddweller.com

from pathlib import Path

from datamimic_ce.interfaces.python.factory import DataMimicTestFactory


def test_script_counters_span_orders_and_line_items(project_dir: Path) -> None:
    customer = DataMimicTestFactory(project_dir / "datamimic.xml", "customers").create()
    assert isinstance(customer, dict)
    assert customer["cId"] == "C1"
    orders = customer["orders"]
    assert len(orders) == customer["ordersPerCust"] >= 2

    line_number = 0
    for order_number, order in enumerate(orders, start=1):
        assert order["oId"] == f"O{order_number}"
        assert order["cId"] == customer["cId"]
        assert len(order["line_items"]) == order["LineItemsInOrder"] > 0
        for line in order["line_items"]:
            line_number += 1
            assert line["oId"] == order["oId"]
            assert line["lId"] == f"L{line_number}"
