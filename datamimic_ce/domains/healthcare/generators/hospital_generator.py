# DATAMIMIC
# Copyright (c) 2023-2025 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License.
# See LICENSE file for the full text of the license.
# For questions and support, contact: info@rapiddweller.com

"""
Hospital generator utilities.

This module provides utility functions for generating hospital data.
"""

import datetime
import random
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from datamimic_ce.domains.domain_core.base_domain_generator import ClockAnchoredDomainGenerator
from datamimic_ce.domains.shared.generators.address_generator import AddressGenerator
from datamimic_ce.domains.shared.generators.phone_number_generator import PhoneNumberGenerator


@dataclass(frozen=True, slots=True, kw_only=True)
class _HospitalProfile:
    beds: tuple[int, int] = (100, 500)
    departments: tuple[int, int] = (10, 20)
    services: tuple[int, int] = (20, 40)
    accreditations: tuple[int, int] = (3, 5)
    emergency_probability: float = 0.9
    teaching_probability: float = 0.1


_DEFAULT = _HospitalProfile()
_PROFILES = {
    "Specialty": _HospitalProfile(
        beds=(50, 200), departments=(5, 10), services=(10, 20), accreditations=(2, 4), emergency_probability=0.3
    ),
    "Community": _HospitalProfile(beds=(100, 300), departments=(8, 15), services=(15, 25), accreditations=(1, 3)),
    "Teaching": _HospitalProfile(beds=(300, 1000), teaching_probability=1.0),
    "General": _HospitalProfile(teaching_probability=0.3),
}


class HospitalGenerator(ClockAnchoredDomainGenerator):
    def __init__(
        self,
        dataset: str | None = None,
        rng: random.Random | None = None,
        reference_now: datetime.datetime | None = None,
    ) -> None:
        super().__init__(dataset=dataset, rng=rng, reference_now=reference_now)
        self._address_generator = AddressGenerator(
            dataset=self._dataset,
            rng=self._derive_rng(),
        )
        self._phone_number_generator = PhoneNumberGenerator(
            dataset=self._dataset,
            rng=self._derive_rng(),
        )

    @property
    def address_generator(self) -> AddressGenerator:
        """Get the address generator.

        Returns:
            The address generator.
        """
        return self._address_generator

    @property
    def phone_number_generator(self) -> PhoneNumberGenerator:
        """Get the phone number generator.

        Returns:
            The phone number generator.
        """
        return self._phone_number_generator

    def generate_hospital_name(self, city: str, state: str) -> str:
        """Generate a hospital name based on location.

        Args:
            city: The city where the hospital is located.
            state: The state where the hospital is located.

        Returns:
            A hospital name.
        """
        # Load name patterns from dataset
        from datamimic_ce.domains.shared.datasets.loader import load_weighted_values_try_dataset

        patterns, w = load_weighted_values_try_dataset(
            "healthcare", "hospital", "name_patterns.csv", dataset=self._dataset, start=Path(__file__)
        )
        pattern = self._rng.choices(patterns, weights=w, k=1)[0]

        # Fill in the pattern with the city and state
        return pattern.format(city=city, state=state)

    def get_hospital_type(self) -> str:
        from datamimic_ce.domains.shared.datasets.loader import (
            load_weighted_values_try_dataset,
            pick_one_weighted,
        )

        values, w = load_weighted_values_try_dataset(
            "healthcare", "hospital", "hospital_types.csv", dataset=self._dataset, start=Path(__file__)
        )
        choice = pick_one_weighted(self._rng, values, w)
        return choice

    def generate_hospital_id_candidate(self) -> str:
        rng = self.rng
        suffix = "".join(rng.choice("0123456789ABCDEF") for _ in range(8))
        return f"HOSP-{suffix}"

    def generate_bed_count(self, hospital_type: str) -> int:
        return self.rng.randint(*_PROFILES.get(hospital_type, _DEFAULT).beds)

    def generate_staff_count(self, bed_count: int) -> int:
        staff_ratio = self.rng.uniform(2.0, 4.0)
        return int(bed_count * staff_ratio)

    def generate_founding_year(self) -> int:
        current_year = self.reference_now.year
        return self.rng.randint(current_year - 150, current_year - 5)

    def generate_emergency_services(self, hospital_type: str) -> bool:
        return self.rng.random() < _PROFILES.get(hospital_type, _DEFAULT).emergency_probability

    def generate_teaching_status(self, hospital_type: str) -> bool:
        probability = _PROFILES.get(hospital_type, _DEFAULT).teaching_probability
        # A teaching hospital needs no draw. Keep the next seeded attribute aligned.
        return probability == 1.0 or self.rng.random() < probability

    def generate_departments(self, hospital_type: str, count: int | None = None) -> list[str]:
        bounds = _PROFILES.get(hospital_type, _DEFAULT).departments
        return self._sample_catalog(hospital_type, "departments", bounds, count)

    def generate_services(self, hospital_type: str, departments: list[str], count: int | None = None) -> list[str]:
        """Services depend on the hospital type. The public signature also accepts departments."""
        bounds = _PROFILES.get(hospital_type, _DEFAULT).services
        return self._sample_catalog(hospital_type, "services", bounds, count)

    def generate_accreditation(self, hospital_type: str) -> list[str]:
        bounds = _PROFILES.get(hospital_type, _DEFAULT).accreditations
        return self._sample_catalog(hospital_type, "accreditations", bounds)

    def _sample_catalog(
        self,
        hospital_type: str,
        catalog: Literal["departments", "services", "accreditations"],
        bounds: tuple[int, int],
        count: int | None = None,
    ) -> list[str]:
        from datamimic_ce.domains.shared.datasets.loader import (
            load_weighted_values_try_dataset,
            sample_weighted_no_replacement,
        )

        slug = hospital_type.lower().replace(" ", "_").replace("'", "")
        filename = f"{catalog}_{slug}.csv"
        try:
            values, weights = load_weighted_values_try_dataset(
                "healthcare", "hospital", filename, dataset=self._dataset, start=Path(__file__)
            )
        except FileNotFoundError:
            # Localized hospital types can share the general catalog for their dataset.
            general = f"{catalog}_general.csv"
            if filename == general:
                raise
            values, weights = load_weighted_values_try_dataset(
                "healthcare", "hospital", general, dataset=self._dataset, start=Path(__file__)
            )
        if count is None:
            count = self._rng.randint(*bounds)
        if count >= len(values):
            return sorted(values)
        return sorted(sample_weighted_no_replacement(self._rng, values, weights, count))
