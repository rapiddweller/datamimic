# DATAMIMIC
# Copyright (c) 2023-2025 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License.
# See LICENSE file for the full text of the license.
# For questions and support: info@rapiddweller.com

"""Builtin generator inventory and capability metadata."""

from __future__ import annotations

import inspect
import re
from enum import Enum

from datamimic_ce.domains.domain_core.contracts.generation import GeneratorCapability

_REGISTRY: dict[str, type] = {}
_LOADED = False


def _ensure_loaded() -> None:
    global _LOADED
    if not _LOADED:
        auto_register_generators()
        _LOADED = True


def auto_register_generators() -> None:
    """Register the built-in generator classes used by DSL expressions."""
    for generator in _builtin_generators():
        _REGISTRY.setdefault(generator.__name__, generator)


def _builtin_generators() -> tuple[type, ...]:
    # Keep module order and class names explicit: this is the complete built-in DSL inventory.
    from datamimic_ce.domains.shared.generators.phone_number_generator import PhoneNumberGenerator
    from datamimic_ce.domains.shared.literal_generators.business.company_name_generator import CompanyNameGenerator
    from datamimic_ce.domains.shared.literal_generators.business.department_name_generator import (
        DepartmentNameGenerator,
    )
    from datamimic_ce.domains.shared.literal_generators.business.sector_generator import SectorGenerator
    from datamimic_ce.domains.shared.literal_generators.contact.domain_generator import DomainGenerator
    from datamimic_ce.domains.shared.literal_generators.contact.email_address_generator import EmailAddressGenerator
    from datamimic_ce.domains.shared.literal_generators.contact.street_name_generator import StreetNameGenerator
    from datamimic_ce.domains.shared.literal_generators.contact.url_generator import UrlGenerator
    from datamimic_ce.domains.shared.literal_generators.identity.codes.cnpj_generator import CNPJGenerator
    from datamimic_ce.domains.shared.literal_generators.identity.codes.cpf_generator import CPFGenerator
    from datamimic_ce.domains.shared.literal_generators.identity.codes.ean_generator import EANGenerator
    from datamimic_ce.domains.shared.literal_generators.identity.codes.ssn_generator import SSNGenerator
    from datamimic_ce.domains.shared.literal_generators.identity.keys.prefixed_id_generator import PrefixedIdGenerator
    from datamimic_ce.domains.shared.literal_generators.identity.keys.uuid_generator import UUIDGenerator
    from datamimic_ce.domains.shared.literal_generators.identity.security.hash_generator import HashGenerator
    from datamimic_ce.domains.shared.literal_generators.identity.security.password_generator import PasswordGenerator
    from datamimic_ce.domains.shared.literal_generators.identity.security.token_generator import TokenGenerator
    from datamimic_ce.domains.shared.literal_generators.numeric.float_generator import FloatGenerator
    from datamimic_ce.domains.shared.literal_generators.numeric.increment_generator import IncrementGenerator
    from datamimic_ce.domains.shared.literal_generators.numeric.integer_generator import IntegerGenerator
    from datamimic_ce.domains.shared.literal_generators.person.academic_title_generator import AcademicTitleGenerator
    from datamimic_ce.domains.shared.literal_generators.person.family_name_generator import FamilyNameGenerator
    from datamimic_ce.domains.shared.literal_generators.person.gender_generator import GenderGenerator
    from datamimic_ce.domains.shared.literal_generators.person.given_name_generator import GivenNameGenerator
    from datamimic_ce.domains.shared.literal_generators.person.nobility_title_generator import NobilityTitleGenerator
    from datamimic_ce.domains.shared.literal_generators.primitives.binary_generator import BinaryGenerator
    from datamimic_ce.domains.shared.literal_generators.primitives.boolean_generator import BooleanGenerator
    from datamimic_ce.domains.shared.literal_generators.primitives.color_generators import ColorGenerator
    from datamimic_ce.domains.shared.literal_generators.primitives.data_faker_generator import DataFakerGenerator
    from datamimic_ce.domains.shared.literal_generators.primitives.state_transition_generator import (
        StateTransitionGenerator,
    )
    from datamimic_ce.domains.shared.literal_generators.primitives.string_generator import StringGenerator
    from datamimic_ce.domains.shared.literal_generators.temporal.birthdate_generator import BirthdateGenerator
    from datamimic_ce.domains.shared.literal_generators.temporal.datetime_generator import DateTimeGenerator

    return (
        AcademicTitleGenerator,
        BinaryGenerator,
        BirthdateGenerator,
        BooleanGenerator,
        CNPJGenerator,
        ColorGenerator,
        CompanyNameGenerator,
        CPFGenerator,
        DataFakerGenerator,
        DateTimeGenerator,
        DepartmentNameGenerator,
        DomainGenerator,
        EANGenerator,
        EmailAddressGenerator,
        FamilyNameGenerator,
        FloatGenerator,
        GenderGenerator,
        GivenNameGenerator,
        HashGenerator,
        IncrementGenerator,
        IntegerGenerator,
        NobilityTitleGenerator,
        PasswordGenerator,
        PhoneNumberGenerator,
        PrefixedIdGenerator,
        SectorGenerator,
        SSNGenerator,
        StateTransitionGenerator,
        StreetNameGenerator,
        StringGenerator,
        TokenGenerator,
        UrlGenerator,
        UUIDGenerator,
    )


def generator_namespace() -> dict[str, type]:
    """Return the built-in generator namespace for DSL and custom-script use."""
    _ensure_loaded()
    return dict(_REGISTRY)


_INTERNAL_PARAMETERS = frozenset({"self", "context", "stmt", "qualified_key"})
_PARAMETER_HEADING = frozenset({"parameters:", "args:", "arguments:", "keyword args:"})
_OTHER_HEADING = frozenset({"raises:", "returns:", "return:", "yields:", "notes:", "note:", "examples:", "attributes:"})
_PARAMETER_LINE = re.compile(r"^(\*{0,2}[A-Za-z_]\w*)(?:\s+\([^)]*\))?\s*:\s*(.*)$")
_SENTENCE_BREAK = re.compile(r"(?<![A-Za-z]\.[A-Za-z])[.!?](?=\s|$)")
_SUMMARY_LENGTH = 200


def _one_line(text: str) -> str:
    collapsed = " ".join(text.split())
    match = _SENTENCE_BREAK.search(collapsed)
    summary = collapsed[: match.end()] if match else collapsed
    return summary[: _SUMMARY_LENGTH - 3] + "..." if len(summary) > _SUMMARY_LENGTH else summary


def _docstring_summaries(doc: str | None) -> dict[str, str]:
    """Read ``name: meaning`` entries from one Parameters/Args section of a live docstring."""
    summaries: dict[str, str] = {}
    if not doc:
        return summaries
    active = False
    base_indent = 0
    current: str | None = None
    for line in doc.splitlines():
        stripped = line.strip()
        if not stripped:
            active = False  # inspect.getdoc() dedents, so a blank line is the section boundary we can trust
            current = None
            continue
        heading = stripped.lower()
        if heading in _PARAMETER_HEADING or heading in _OTHER_HEADING:
            base_indent = len(line) - len(line.lstrip())
            active = heading in _PARAMETER_HEADING
            current = None
            continue
        if not active or len(line) - len(line.lstrip()) < base_indent:
            active = False
            current = None
            continue
        match = _PARAMETER_LINE.match(stripped)
        if match:
            current = match.group(1).lstrip("*")
            summaries[current] = _one_line(match.group(2))
        elif current and not _SENTENCE_BREAK.search(summaries.get(current, "")):
            summaries[current] = _one_line(f"{summaries[current]} {stripped}")
    return summaries


def _parameter_summaries(generator_type: type) -> dict[str, str]:
    summaries = _docstring_summaries(inspect.getdoc(generator_type))
    # An __init__ docstring is more specific than the class docstring and wins on the same name.
    initializer = next(
        (base.__dict__["__init__"] for base in generator_type.__mro__ if "__init__" in base.__dict__), None
    )
    summaries.update(_docstring_summaries(inspect.getdoc(initializer)))
    return summaries


def _type_name(annotation: object) -> str:
    if annotation is inspect.Parameter.empty:
        return "any"
    return inspect.formatannotation(annotation).strip("'\"")


def _default_value(default: object) -> str | None:
    if default is inspect.Parameter.empty:
        return None
    if isinstance(default, Enum):
        return str(default.value)
    return repr(default)


def describe_generator_type(generator_type: type) -> GeneratorCapability:
    """Project the constructor signature and its live docstring as generator capability metadata."""
    try:
        signature = inspect.signature(generator_type)
    except (TypeError, ValueError):
        return GeneratorCapability(name=generator_type.__name__, parameters=())
    summaries = _parameter_summaries(generator_type)
    parameters = tuple(
        GeneratorCapability.parameter(
            name=name,
            type=_type_name(parameter.annotation),
            default=_default_value(parameter.default),
            summary=summaries.get(name, ""),
        )
        for name, parameter in signature.parameters.items()
        if name not in _INTERNAL_PARAMETERS
    )
    return GeneratorCapability(name=generator_type.__name__, parameters=parameters)
