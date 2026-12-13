# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

from random import Random

import pytest

from datamimic_ce.domains.healthcare.generators.hospital_generator import HospitalGenerator
from datamimic_ce.domains.shared.datasets import loader


def test_sampling_removes_the_selected_row_when_labels_repeat() -> None:
    # Only the second A can be drawn. Removing the first A leaves its namesake eligible twice.
    assert loader.sample_weighted_no_replacement(Random(4), ["A", "A", "B"], [0.0, 1.0, 1.0], 2) == ["A", "B"]


@pytest.mark.parametrize("count", [0, 1, 18, 19, 20])
def test_explicit_department_count_preserves_draws_at_the_pool_boundary(count: int) -> None:
    generator = HospitalGenerator(dataset="US", rng=Random(81))
    expected_rng = Random()
    expected_rng.setstate(generator.rng.getstate())
    departments = generator.generate_departments("General", count)
    assert len(departments) == min(count, 19)
    assert departments == sorted(set(departments))
    # A full selection requires no draws. Each partial pick consumes exactly one.
    if count < 19:
        for _ in range(count):
            expected_rng.random()
    assert generator.rng.getstate() == expected_rng.getstate()


def test_missing_hospital_catalog_uses_the_general_catalog_with_the_same_draws() -> None:
    def selection(kind: str) -> tuple[list[str], list[str], list[str], float]:
        generator = HospitalGenerator(dataset="US", rng=Random(81))
        departments = generator.generate_departments(kind)
        services = generator.generate_services(kind, departments, count=3)
        return departments, services, generator.generate_accreditation(kind), generator.rng.random()

    assert selection("Unlisted") == selection("General")


def test_missing_general_catalog_fails_once_before_any_draw(monkeypatch: pytest.MonkeyPatch) -> None:
    generator = HospitalGenerator(dataset="US", rng=Random(81))
    state = generator.rng.getstate()
    reads: list[tuple[str, str, str]] = []

    def missing(domain: str, entity: str, filename: str, **kwargs: object) -> None:
        reads.append((domain, entity, filename))
        raise FileNotFoundError(filename)

    monkeypatch.setattr(loader, "load_weighted_values_try_dataset", missing)
    with pytest.raises(FileNotFoundError, match="services_general"):
        generator.generate_services("General", [])
    assert reads == [("healthcare", "hospital", "services_general.csv")]
    assert generator.rng.getstate() == state
