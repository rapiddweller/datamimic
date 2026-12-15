# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

"""Read the grammar of a written element without handing out models, parsers or registry entries."""

from __future__ import annotations

from collections.abc import Mapping
from copy import deepcopy
from dataclasses import dataclass, field, replace
from functools import cached_property, lru_cache
from types import MappingProxyType

from pydantic import JsonValue, TypeAdapter
from pydantic.fields import FieldInfo
from pydantic.json_schema import JsonSchemaValue

from datamimic_ce.engine.dsl.model.constraints import (
    Constraint,
    element_constraints,
    rule_registry_revision,
    serialize_constraints,
)
from datamimic_ce.engine.dsl.model.registry import (
    ElementDefinition,
    get_element_definition,
    get_valid_children,
    list_element_tags,
    registry_revision,
)
from datamimic_ce.engine.dsl.model.validation import (
    ConstraintViolation,
    ValueDomain,
    check_element_constraints,
    declared_values,
    inspect_constraints,
)
from datamimic_ce.engine.dsl.vocabulary.contracts.dsl_element import (
    BoundedExecutionProfile,
    BoundedExecutionStrategy,
    ElementContentMode,
)


@dataclass(frozen=True)
class AttributeSpec:
    """One XML attribute and its registered scalar conversion."""

    name: str
    required: bool
    description: str | None
    _field: FieldInfo = field(repr=False)

    @cached_property
    def _adapter(self) -> TypeAdapter[object]:
        return TypeAdapter(self._field.rebuild_annotation())

    @property
    def integer(self) -> bool:
        return self._field.annotation in (int, int | None)

    def normalize(self, value: JsonValue) -> JsonValue:
        return self._adapter.dump_python(self._adapter.validate_python(value), mode="json")

    def json_schema(self) -> JsonSchemaValue:
        result = self._adapter.json_schema()
        if self.description:
            result.setdefault("description", self.description)
        if self._field.examples:
            result.setdefault("examples", deepcopy(self._field.examples))
        return result


@dataclass(frozen=True, slots=True)
class ElementSchema:
    """Aliases share structure. Validation always uses the rules of the written tag."""

    _written_tag: str
    canonical: str
    aliases: tuple[str, ...]
    allowed_children: frozenset[str] | None
    canonical_children: tuple[str, ...] | None
    singleton_children: tuple[str, ...]
    content_modes: tuple[ElementContentMode, ...]
    bounded_execution_profile: BoundedExecutionProfile
    client_family: bool
    memory_store: bool
    open_attrs: bool
    attributes: Mapping[str, AttributeSpec]
    properties: Mapping[str, AttributeSpec]
    _property_names: Mapping[str, str] = field(repr=False)
    _constraints: tuple[Constraint, ...] = field(repr=False)

    def resolve_property(self, spelling: str) -> str | None:
        """Resolve XML and model spellings. Only non-content fields belong to properties."""
        return self._property_names.get(spelling)

    def violations(self, attributes: Mapping[str, str]) -> tuple[ConstraintViolation, ...]:
        return inspect_constraints(self._written_tag, attributes, self._constraints)

    def check(self, attributes: Mapping[str, str]) -> None:
        check_element_constraints(attributes, self._constraints)

    def value_domain(self, attribute: str) -> ValueDomain | None:
        return declared_values(self._constraints, attribute)

    def rule_schema(self) -> list[JsonSchemaValue]:
        return serialize_constraints(self._constraints)


@dataclass(frozen=True, slots=True)
class SchemaIndex:
    """One read-only view of the current structural and rule revisions."""

    _elements: Mapping[str, ElementSchema]
    canonical_elements: tuple[ElementSchema, ...]
    tags: tuple[str, ...]

    def get(self, tag: str) -> ElementSchema | None:
        return self._elements.get(tag)

    def canonical_tag(self, tag: str) -> str:
        element = self.get(tag)
        return element.canonical if element is not None else tag

    def bounded_strategy(self, tag: str) -> BoundedExecutionStrategy:
        element = self.get(tag)
        if element is None:
            return BoundedExecutionStrategy.UNSUPPORTED
        return element.bounded_execution_profile.strategy


def _describe(definition: ElementDefinition) -> ElementSchema:
    model = definition.model
    fields = model.model_fields if model is not None else {}
    names: dict[str, str] = {}
    properties: dict[str, AttributeSpec] = {}
    attributes: dict[str, AttributeSpec] = {}
    content = definition.content_attributes
    for name, info in fields.items():
        xml_name = info.alias or name
        names[name] = names[xml_name] = name
        attributes[xml_name] = AttributeSpec(xml_name, info.is_required(), info.description, info)
        if name not in content and xml_name not in content:
            properties[name] = attributes[xml_name]
    children = get_valid_children(definition.tag, canonical=True)
    return ElementSchema(
        _written_tag=definition.tag,
        canonical=definition.tag,
        aliases=tuple(sorted(definition.aliases)),
        allowed_children=definition.allowed_children,
        canonical_children=None if children is None else tuple(sorted(children)),
        singleton_children=tuple(sorted(definition.singleton_children)),
        content_modes=definition.content_modes,
        bounded_execution_profile=definition.bounded_execution_profile,
        client_family=definition.client_family,
        memory_store=definition.memory_store,
        open_attrs=model is None or model.model_config.get("extra") == "allow",
        attributes=MappingProxyType(attributes),
        properties=MappingProxyType(properties),
        _property_names=MappingProxyType(names),
        _constraints=element_constraints(definition.tag),
    )


@lru_cache(maxsize=1)
def _index(_structure: int, _rules: int) -> SchemaIndex:
    elements: dict[str, ElementSchema] = {}
    canonical = []
    for tag in list_element_tags():
        if tag in elements:
            continue
        definition = get_element_definition(tag)
        if definition is None:
            raise LookupError(f"Element <{tag}> disappeared during schema construction")
        schema = _describe(definition)
        canonical.append(schema)
        elements[tag] = schema
        for alias in schema.aliases:
            elements[alias] = replace(schema, _written_tag=alias, _constraints=element_constraints(alias))
    return SchemaIndex(
        MappingProxyType(elements), tuple(sorted(canonical, key=lambda schema: schema.canonical)), tuple(elements)
    )


def element_vocabulary() -> SchemaIndex:
    """Refresh all derived spellings, nesting and validation facts together after extension changes."""
    return _index(registry_revision(), rule_registry_revision())
