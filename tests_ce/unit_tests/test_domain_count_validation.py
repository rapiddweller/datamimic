# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.
"""Count-validation equivalence classes for the four Python domain use-case APIs.

No DSL descriptor covers these classes: a ``datamimic.xml`` setup/generate tree has no element
that constructs a domain use-case request or calls these ``generate()`` functions. The changed
check lives at that Python API boundary, so the checked-in unit tests are the evidence that
preserves the exact exception fields, messages and generated rows.
"""

from collections.abc import Callable
from typing import Any

import pytest

from datamimic_ce.domains.domain_core.count_validation import validate_count
from datamimic_ce.domains.domain_core.contracts.json_types import JsonObject
from datamimic_ce.domains.facade import generate_domain
from datamimic_ce.domains.healthcare.use_cases.doctor_api import DoctorRequest
from datamimic_ce.domains.healthcare.use_cases.doctor_api import generate as generate_doctor
from datamimic_ce.domains.healthcare.use_cases.patient_api import PatientRequest
from datamimic_ce.domains.healthcare.use_cases.patient_api import generate as generate_patient
from datamimic_ce.domains.shared.use_cases.address_api import AddressRequest
from datamimic_ce.domains.shared.use_cases.address_api import generate as generate_address
from datamimic_ce.domains.shared.use_cases.person_api import PersonRequest
from datamimic_ce.domains.shared.use_cases.person_api import generate as generate_person
from datamimic_ce.errors import DomainErrorCode
from datamimic_ce.errors.base import DomainError

Generate = Callable[..., dict[str, object]]
APIS = (
    ("person", PersonRequest, generate_person),
    ("address", AddressRequest, generate_address),
    ("patient", PatientRequest, generate_patient),
    ("doctor", DoctorRequest, generate_doctor),
)

INVALID_COUNT_DICT = {
    "code": "invalid_count",
    "message": "Count must be non-negative",
    "hint": "Provide a count >= 0",
    "path": "/count",
    "request_hash": "count-hash",
}


def test_shared_validator_raises_the_original_domain_error() -> None:
    with pytest.raises(DomainError) as error:
        validate_count(-1, "count-hash")
    assert error.value.code is DomainErrorCode.INVALID_COUNT
    assert error.value.to_dict() == INVALID_COUNT_DICT
    assert str(error.value) == "Count must be non-negative"


@pytest.mark.parametrize(("domain", "request_cls", "generate"), APIS)
def test_each_domain_api_raises_the_same_negative_count_error(
    domain: str, request_cls: type[Any], generate: Generate
) -> None:
    with pytest.raises(DomainError) as error:
        generate(request_cls(count=-1, request_hash="count-hash"))
    assert error.value.code is DomainErrorCode.INVALID_COUNT
    assert error.value.to_dict() == INVALID_COUNT_DICT
    assert str(error.value) == "Count must be non-negative"


@pytest.mark.parametrize(("domain", "request_cls", "generate"), APIS)
@pytest.mark.parametrize("count", ["2", None])
def test_each_domain_api_keeps_the_comparison_type_error(
    domain: str, request_cls: type[Any], generate: Generate, count: object
) -> None:
    with pytest.raises(TypeError) as error:
        generate(request_cls(count=count, request_hash="count-hash"))
    expected = f"'<' not supported between instances of '{type(count).__name__}' and 'int'"
    assert str(error.value) == expected


@pytest.mark.parametrize(("domain", "request_cls", "generate"), APIS)
@pytest.mark.parametrize("count", [0, 2, 1000])
def test_each_domain_api_accepts_zero_valid_and_max_counts(
    domain: str, request_cls: type[Any], generate: Generate, count: int
) -> None:
    result = generate(request_cls(count=count, request_hash="count-hash"))
    items = result["items"]
    assert isinstance(items, list)
    assert len(items) == count
    proof = result["determinism_proof"]
    assert isinstance(proof, dict)
    assert proof["content_hash"]  # type: ignore[index]


@pytest.mark.parametrize(("domain", "request_cls", "generate"), APIS)
@pytest.mark.parametrize("count", [False, True])
def test_each_domain_api_treats_bool_counts_as_ints(
    domain: str, request_cls: type[Any], generate: Generate, count: bool
) -> None:
    result = generate(request_cls(count=count, request_hash="count-hash"))
    items = result["items"]
    assert isinstance(items, list)
    assert len(items) == int(count)


@pytest.mark.parametrize(("domain", "request_cls", "generate"), APIS)
def test_each_domain_api_keeps_the_default_count_when_omitted(
    domain: str, request_cls: type[Any], generate: Generate
) -> None:
    result = generate(request_cls(request_hash="count-hash"))
    items = result["items"]
    assert isinstance(items, list)
    assert len(items) == 1


@pytest.mark.parametrize("domain", ["person", "address", "patient", "doctor"])
def test_facade_keeps_the_schema_maximum_for_every_domain(domain: str) -> None:
    payload: JsonObject = {
        "domain": domain,
        "version": "v1",
        "count": 1001,
        "seed": 0,
        "locale": "en_US",
        "clock": "2025-01-01T00:00:00Z",
    }
    with pytest.raises(DomainError) as error:
        generate_domain(payload)
    assert error.value.code is DomainErrorCode.SCHEMA_VALIDATION_FAILED
    assert error.value.path == "/count"
    assert error.value.details is not None
    messages = [item["message"] for item in error.value.details["errors"]]  # type: ignore[index]
    assert "1001 is greater than the maximum of 1000" in messages


@pytest.mark.parametrize("domain", ["person", "address", "patient", "doctor"])
def test_facade_requires_count_for_every_domain(domain: str) -> None:
    payload: JsonObject = {
        "domain": domain,
        "version": "v1",
        "seed": 0,
        "locale": "en_US",
        "clock": "2025-01-01T00:00:00Z",
    }
    with pytest.raises(DomainError) as error:
        generate_domain(payload)
    assert error.value.code is DomainErrorCode.SCHEMA_VALIDATION_FAILED
    assert error.value.path == "/"
    assert error.value.details is not None
    messages = [item["message"] for item in error.value.details["errors"]]  # type: ignore[index]
    assert "'count' is a required property" in messages
