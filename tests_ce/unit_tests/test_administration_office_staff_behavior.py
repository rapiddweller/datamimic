# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

from random import Random
from unittest.mock import patch

import pytest

from datamimic_ce.domains.public_sector.generators.administration_office_generator import AdministrationOfficeGenerator


@pytest.mark.parametrize(
    ("office_type", "low", "high"),
    [
        ("City County State Federal", 50, 500),
        ("Municipal County State", 30, 300),
        ("City County", 20, 150),
        ("Municipal", 10, 100),
        ("City", 10, 100),
        ("federal", 5, 75),
        ("", 5, 75),
    ],
)
def test_staff_range_uses_highest_matching_level(office_type: str, low: int, high: int) -> None:
    rng = Random(42)
    generator = AdministrationOfficeGenerator(dataset="US", rng=rng)
    with patch.object(rng, "randint", return_value=high) as draw:
        assert generator.pick_staff_count(office_type) == high
        draw.assert_called_once_with(low, high)


def test_staff_retries_only_once_even_if_the_second_draw_repeats() -> None:
    rng = Random(42)
    generator = AdministrationOfficeGenerator(dataset="US", rng=rng)
    with patch.object(rng, "randint", side_effect=[50, 50, 50, 50, 75]) as draw:
        assert generator.pick_staff_count("Federal") == 50
        assert generator.pick_staff_count("City") == 50
        assert draw.call_count == 3
        assert generator.pick_staff_count("City") == 75
        assert draw.call_count == 5
