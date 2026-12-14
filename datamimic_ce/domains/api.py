"""Domain services, generator types and capability projection."""

import inspect
from collections.abc import Callable, Iterator, Mapping
from functools import partial
from random import Random
from types import MappingProxyType
from typing import TypeAlias

from datamimic_ce.domains.domain_core.base_domain_generator import BaseDomainGenerator
from datamimic_ce.domains.domain_core.base_domain_service import BaseDomainService
from datamimic_ce.domains.domain_core.base_entity import IdentifierRegistry
from datamimic_ce.domains.domain_core.base_literal_generator import BaseLiteralGenerator
from datamimic_ce.domains.domain_core.contracts.attribute_catalog import FieldSpec
from datamimic_ce.domains.domain_core.contracts.generation import GeneratorCapability, StateMachineDef
from datamimic_ce.domains.domain_core.datasets.path import configured_dataset_overrides
from datamimic_ce.domains.domain_core.runtime.clock import from_epoch_utc, resolve_clock, to_epoch_utc
from datamimic_ce.domains.domain_core.runtime.determinism import UNKNOWN_VERSION, get_datamimic_lib_version
from datamimic_ce.domains.domain_core.runtime.rng import derive_child_seed, spawn_rng
from datamimic_ce.domains.domain_core.runtime.rng_uuid import uuid4_from_random
from datamimic_ce.domains.domain_core.runtime.run_seed import RunSeed
from datamimic_ce.domains.finance.generators.transaction_generator import TransactionGenerator
from datamimic_ce.domains.finance.models.bank_account import BankAccount
from datamimic_ce.domains.finance.models.transaction import Transaction
from datamimic_ce.domains.healthcare.services.patient_service import PatientService
from datamimic_ce.domains.registry.entities import (
    EntitySpec,
    entity_uses_identifiers,
    get_entity_service_factory,
    get_entity_spec,
    list_entity_specs,
)
from datamimic_ce.domains.registry.generators import describe_generator_type, generator_namespace
from datamimic_ce.domains.shared.converters.base.converter import Converter
from datamimic_ce.domains.shared.converters.privacy.hash_converter import HashConverter
from datamimic_ce.domains.shared.converters.privacy.java_hash_converter import JavaHashConverter
from datamimic_ce.domains.shared.converters.privacy.mask_converter import MaskConverter
from datamimic_ce.domains.shared.converters.privacy.middle_mask_converter import MiddleMaskConverter
from datamimic_ce.domains.shared.converters.structural.custom_converter import CustomConverter
from datamimic_ce.domains.shared.converters.structural.remove_none_or_empty_element_converter import (
    RemoveNoneOrEmptyElementConverter,
)
from datamimic_ce.domains.shared.converters.temporal.date2timestamp_converter import Date2TimestampConverter
from datamimic_ce.domains.shared.converters.temporal.date_format_converter import DateFormatConverter
from datamimic_ce.domains.shared.converters.temporal.timestamp2date_converter import Timestamp2DateConverter
from datamimic_ce.domains.shared.converters.text.append_converter import AppendConverter
from datamimic_ce.domains.shared.converters.text.cut_length_converter import CutLengthConverter
from datamimic_ce.domains.shared.converters.text.lower_case_converter import LowerCaseConverter
from datamimic_ce.domains.shared.converters.text.substring_converter import SubstringConverter
from datamimic_ce.domains.shared.converters.text.upper_case_converter import UpperCaseConverter
from datamimic_ce.domains.shared.demographics.config import DemographicConfig
from datamimic_ce.domains.shared.demographics.loader import load_demographic_profile
from datamimic_ce.domains.shared.demographics.profile import DemographicProfileId
from datamimic_ce.domains.shared.demographics.sampler import DemographicSampler
from datamimic_ce.domains.shared.literal_generators.numeric.increment_generator import IncrementGenerator
from datamimic_ce.domains.shared.literal_generators.numeric.number_sequences import finite_number_sequence_capacity
from datamimic_ce.domains.shared.literal_generators.primitives.state_transition_generator import (
    StateTransitionGenerator,
)
from datamimic_ce.domains.shared.literal_generators.primitives.string_generator import StringGenerator
from datamimic_ce.domains.shared.services.address_service import AddressService
from datamimic_ce.domains.shared.services.city_service import CityService
from datamimic_ce.domains.shared.services.company_service import CompanyService
from datamimic_ce.domains.shared.services.country_service import CountryService
from datamimic_ce.domains.shared.services.person_service import PersonService
from datamimic_ce.engine.dsl.vocabulary.enums.converter_enums import ConverterEnum

ConverterBindings: TypeAlias = Mapping[str, Callable[..., Converter]]
EntityArguments: TypeAlias = Mapping[str, object]


def converter_bindings(seed: RunSeed) -> ConverterBindings:
    """Bind the DSL's built-in constructors to this run. Scripts and expression evaluation stay in Runtime."""
    return MappingProxyType(
        {
            ConverterEnum.LowerCase.value: LowerCaseConverter,
            ConverterEnum.UpperCase.value: UpperCaseConverter,
            ConverterEnum.DateFormat.value: DateFormatConverter,
            ConverterEnum.Mask.value: MaskConverter,
            ConverterEnum.MiddleMask.value: MiddleMaskConverter,
            ConverterEnum.CutLength.value: CutLengthConverter,
            ConverterEnum.Substring.value: SubstringConverter,
            ConverterEnum.Append.value: AppendConverter,
            ConverterEnum.Hash.value: partial(HashConverter, key=seed.key_for("hash-converter")),
            ConverterEnum.JavaHash.value: JavaHashConverter,
            ConverterEnum.Timestamp2Date.value: Timestamp2DateConverter,
            ConverterEnum.Date2Timestamp.value: Date2TimestampConverter,
            ConverterEnum.RemoveNoneOrEmptyElement.value: RemoveNoneOrEmptyElementConverter,
        }
    )


def create_entity_service(
    name: str,
    arguments: EntityArguments,
    *,
    registry: IdentifierRegistry,
    demographic_config: DemographicConfig | None,
    demographic_sampler: DemographicSampler | None,
    rng: Random | None,
) -> BaseDomainService | None:
    """Bind the run registry and inject only options supported by this service."""
    factory = get_entity_service_factory(name)
    if factory is None:
        return None

    kwargs = dict(arguments)
    try:
        accepted: Mapping[str, inspect.Parameter] = inspect.signature(factory).parameters
    except (TypeError, ValueError):
        # An opaque constructor still receives all explicit DSL arguments.
        accepted = {}
    if demographic_config is not None and accepted.get("demographic_config") is not None:
        kwargs.setdefault("demographic_config", demographic_config)
    if demographic_sampler is not None and accepted.get("demographic_sampler") is not None:
        kwargs.setdefault("demographic_sampler", demographic_sampler)
    if rng is not None and accepted.get("rng") is not None:
        kwargs["rng"] = rng
    service = factory(**kwargs)
    service.set_identifier_registry(registry)
    return service


def iter_generator_types() -> Iterator[type]:
    """Iterate the literal-generator classes available to runtime orchestration."""
    yield from generator_namespace().values()


def iter_generator_capabilities() -> Iterator[GeneratorCapability]:
    for generator_type in iter_generator_types():
        yield describe_generator_type(generator_type)


__all__ = [
    "UNKNOWN_VERSION",
    "configured_dataset_overrides",
    "AppendConverter",
    "AddressService",
    "BaseDomainGenerator",
    "BaseLiteralGenerator",
    "BaseDomainService",
    "BankAccount",
    "Converter",
    "ConverterBindings",
    "CustomConverter",
    "CityService",
    "CompanyService",
    "CountryService",
    "CutLengthConverter",
    "Date2TimestampConverter",
    "DateFormatConverter",
    "DemographicConfig",
    "DemographicProfileId",
    "DemographicSampler",
    "EntitySpec",
    "FieldSpec",
    "GeneratorCapability",
    "HashConverter",
    "IdentifierRegistry",
    "JavaHashConverter",
    "LowerCaseConverter",
    "MaskConverter",
    "MiddleMaskConverter",
    "PatientService",
    "PersonService",
    "RemoveNoneOrEmptyElementConverter",
    "RunSeed",
    "StateMachineDef",
    "StateTransitionGenerator",
    "StringGenerator",
    "SubstringConverter",
    "Timestamp2DateConverter",
    "Transaction",
    "TransactionGenerator",
    "UpperCaseConverter",
    "converter_bindings",
    "create_entity_service",
    "derive_child_seed",
    "describe_generator_type",
    "entity_uses_identifiers",
    "finite_number_sequence_capacity",
    "from_epoch_utc",
    "get_datamimic_lib_version",
    "get_entity_service_factory",
    "get_entity_spec",
    "iter_generator_capabilities",
    "iter_generator_types",
    "list_entity_specs",
    "load_demographic_profile",
    "resolve_clock",
    "spawn_rng",
    "to_epoch_utc",
    "uuid4_from_random",
    "IncrementGenerator",
]
