# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

"""Behavior of the pre-cleanup code for edge inputs (#915, package E). Expected values come from base 76d771c6."""

import random

import pytest

from datamimic_ce.domains.healthcare.generators.patient_generator import PatientGenerator
from datamimic_ce.domains.healthcare.models.patient import Patient
from datamimic_ce.domains.shared.use_cases.address_api import AddressRequest, generate
from datamimic_ce.errors import DomainError


def test_patient_keeps_primary_doctor_key_after_explicit_none() -> None:
    patient = Patient(PatientGenerator(dataset="US", rng=random.Random(1)))
    assert "primary_doctor" not in patient.to_dict()
    patient.primary_doctor = None
    assert patient.to_dict()["primary_doctor"] is None


def test_address_rejects_explicit_none_country() -> None:
    with pytest.raises(DomainError, match="constraints.country must match"):
        generate(AddressRequest(locale="en_US", constraints={"country": None}))  # type: ignore[typeddict-item]


def test_address_reads_country_by_index_not_by_get() -> None:
    class GetLiar(dict):
        def get(self, key, default=None):
            return "US"

    with pytest.raises(DomainError, match="constraints.country must match"):
        generate(AddressRequest(locale="en_US", constraints=GetLiar(country="DE")))  # type: ignore[arg-type]
