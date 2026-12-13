# DATAMIMIC
# Copyright (c) 2023-2025 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License.
# See LICENSE file for the full text of the license.
# For questions and support, contact: info@rapiddweller.com

from __future__ import annotations

import operator
from abc import abstractmethod
from collections.abc import Callable, Iterator, Mapping
from functools import cache
from typing import TYPE_CHECKING

from datamimic_ce.domains.domain_core.base_domain_generator import BaseDomainGenerator
from datamimic_ce.engine.io.contracts import EntityValue

if TYPE_CHECKING:
    from datamimic_ce.domains.domain_core.contracts.attribute_catalog import EntitySchema, FieldSpec


class IdentifierRegistry:
    """Allocate IDs per entity type and field within one service instance or descriptor run.

    Same-process includes share the run registry. Separate runs, existing target data
    and entities constructed without a service are outside this allocation scope.
    """

    def __init__(self) -> None:
        self._seen: dict[tuple[str, str], set[str]] = {}

    def claim(
        self,
        entity_name: str,
        name: str,
        candidate: str,
        identifier_format: str,
    ) -> str:
        key = (entity_name, name)
        seen = self._seen.setdefault(key, set())
        if candidate not in seen:
            seen |= {candidate}
            return candidate

        for alternative in _identifier_alternatives(identifier_format, candidate, len(seen)):
            if alternative not in seen:
                seen |= {alternative}
                return alternative

        raise ValueError(f"Unique identifier space exhausted for {entity_name}.{name}")


FieldAccessor = Callable[["BaseEntity"], object]
_UUID4_FORMAT = "uuid4"


class BaseEntity(EntityValue):
    """
    Base class for all domain entities.

    This class provides common functionality for all entity objects used in domain models,
    including property access and validation.
    """

    def __init__(self, generator: BaseDomainGenerator | None = None):
        # Cache for generated values
        self._field_cache: dict[str, object] = {}
        self._identifier_registry: IdentifierRegistry | None = None
        self._entity_name = type(self).__name__
        self._unique_identifier_formats: dict[str, str] = {}
        self._nested_identifier_schemas: dict[str, EntitySchema] = {}
        # self._generator = generator

    @property
    def field_cache(self) -> dict[str, object]:
        return self._field_cache

    @classmethod
    @cache
    def _canonical_fields(cls) -> dict[str, tuple[str, FieldAccessor]]:
        """Map each normalized public name to its declared name and one typed accessor. Cached per class.

        The accessor map is built from the class's finite public surface; a descriptor can only select
        one of those entries, never an arbitrary attribute of the instance.
        """
        return {
            name.replace("_", "").lower(): (name, operator.attrgetter(name))
            for name in dir(cls)
            if not name.startswith("_")
        }

    def __getattr__(self, name: str) -> object:
        # Only runs when normal lookup misses: resolve a non-canonical field name (e.g. a legacy descriptor's camelCase
        # ``person.givenName``) to the entity's real snake_case field. Zero cost on the canonical path.
        if name.startswith("_"):
            raise AttributeError(name)
        fields = type(self)._canonical_fields()
        field = fields.get(name.replace("_", "").lower())
        if field is not None and field[0] != name:
            return field[1](self)
        avail = sorted(real for real, _ in fields.values())
        raise AttributeError(f"'{type(self).__name__}' entity has no field '{name}'. Available: {avail}")

    def _bind_identifier_registry(
        self,
        registry: IdentifierRegistry,
        entity_name: str,
        attributes: tuple[FieldSpec, ...],
        nested_schemas: dict[str, EntitySchema],
    ) -> None:
        self._identifier_registry = registry
        self._entity_name = entity_name
        self._nested_identifier_schemas = nested_schemas
        self._unique_identifier_formats = {
            field.name: field.unique_identifier_format
            for field in attributes
            if field.unique_identifier_format is not None
        }

    def _claim_identifier(self, name: str, candidate: str) -> str:
        identifier_format = self._unique_identifier_formats.get(name)
        registry = self._identifier_registry
        if identifier_format is None or registry is None:
            return candidate
        return registry.claim(self._entity_name, name, candidate, identifier_format)

    def _bind_nested_identifier(self, name: str, entity: BaseEntity) -> None:
        schema = self._nested_identifier_schemas.get(name)
        if self._identifier_registry is not None and schema is not None:
            entity._bind_identifier_registry(self._identifier_registry, schema.entity, schema.fields, {})

    @abstractmethod
    def to_dict(self) -> Mapping[str, object]:
        """Convert the entity to a dictionary."""
        raise NotImplementedError("Subclasses must implement this method.")


def _identifier_alternatives(identifier_format: str, candidate: str, seen_count: int) -> Iterator[str]:
    if identifier_format == _UUID4_FORMAT:
        import uuid

        fixed_mask = (0xF << 76) | (0b11 << 62)
        bit_positions = tuple(bit for bit in range(128) if not (fixed_mask >> bit) & 1)
        capacity = 1 << len(bit_positions)
        if seen_count >= capacity:
            return
        try:
            value = uuid.UUID(candidate)
        except ValueError as error:
            raise ValueError(f"Unique identifier {candidate!r} does not match uuid4 format") from error
        if value.version != 4 or value.variant != uuid.RFC_4122:
            raise ValueError(f"Unique identifier {candidate!r} does not match uuid4 format")
        rank = sum(((value.int >> bit) & 1) << index for index, bit in enumerate(bit_positions))
        for offset in range(1, capacity + 1):
            next_rank = (rank + offset) % capacity
            next_value = 0x4 << 76 | 0b10 << 62
            for index, bit in enumerate(bit_positions):
                next_value |= ((next_rank >> index) & 1) << bit
            yield str(uuid.UUID(int=next_value))
        return

    import re

    match = re.fullmatch(r"([^[]*)\[([^]]+)\]\{(\d+)\}", identifier_format)
    if match is None:
        raise ValueError(f"Unsupported unique identifier format: {identifier_format!r}")
    prefix, charset, raw_length = match[1], match[2], match[3]
    alphabet: list[str] = []
    index = 0
    while index < len(charset):
        if index + 2 < len(charset) and charset[index + 1] == "-":
            alphabet.extend(chr(code) for code in range(ord(charset[index]), ord(charset[index + 2]) + 1))
            index += 3
        else:
            alphabet.append(charset[index])
            index += 1
    length = int(raw_length)
    capacity = len(alphabet) ** length
    if seen_count >= capacity:
        return
    if not candidate.startswith(prefix) or len(candidate) != len(prefix) + length:
        raise ValueError(f"Unique identifier {candidate!r} does not match {identifier_format!r}")
    suffix = candidate[len(prefix) :]
    try:
        rank = 0
        for character in suffix:
            rank = rank * len(alphabet) + alphabet.index(character)
    except ValueError as error:
        raise ValueError(f"Unique identifier {candidate!r} does not match {identifier_format!r}") from error
    for offset in range(1, capacity + 1):
        next_rank = (rank + offset) % capacity
        digits = [alphabet[0]] * length
        for position in range(length - 1, -1, -1):
            next_rank, digit = divmod(next_rank, len(alphabet))
            digits[position] = alphabet[digit]
        yield prefix + "".join(digits)
