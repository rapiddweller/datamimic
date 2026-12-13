# DATAMIMIC
# Copyright (c) 2023-2025 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License.
# See LICENSE file for the full text of the license.
# For questions and support, contact: info@rapiddweller.com

"""Machine-readable DSL schema, derived from the engine's own sources of truth.

- Attributes: Pydantic ``model_fields`` (name/alias/type/default/required)
- Elements:   ``model.element_registry`` (tag/model/parser/aliases/nesting)
"""

from collections.abc import Mapping
from functools import lru_cache

from pydantic import BaseModel, JsonValue, TypeAdapter
from pydantic.fields import FieldInfo

from datamimic_ce.authoring.domain.rules.schema_facts import AttributeSpec, ElementSchema, SchemaIndex
from datamimic_ce.engine.dsl.api import (
    canonical_tag,
    element_constraints,
    get_model_class,
    get_valid_children,
    list_element_tags,
    registry_revision,
    rule_registry_revision,
    serialize_constraints,
)


def element_attribute_fields(tag: str) -> Mapping[str, FieldInfo]:
    """A registered element without an attribute model has no declared fields."""
    model = get_model_class(tag)
    return model.model_fields if model is not None else {}


def content_property_names(fields: Mapping[str, FieldInfo], content_attributes: frozenset[str]) -> frozenset[str]:
    """DM JSON reserves the model name even when XML names the content through an alias."""
    if not content_attributes:
        return content_attributes
    return frozenset(
        name for name, field in fields.items() if name in content_attributes or field.alias in content_attributes
    )


def _attribute_specs(model: type[BaseModel]) -> dict[str, AttributeSpec]:
    specs: dict[str, AttributeSpec] = {}
    for field_name, field in model.model_fields.items():
        xml_name = field.alias or field_name
        annotation_value = field.annotation
        annotation = annotation_value.__name__ if isinstance(annotation_value, type) else str(annotation_value)
        specs[xml_name] = AttributeSpec(
            name=xml_name,
            required=field.is_required(),
            annotation=annotation.replace("typing.", ""),
            default=None if field.is_required() else field.default,
            description=field.description,
        )
    return specs


@lru_cache(maxsize=8)
def _build_schema_index(_element_revision: int, _rule_revision: int) -> SchemaIndex:
    # Invert the nesting table once: parent -> children becomes child -> parents.
    tags = list_element_tags()
    parents: dict[str, set[str]] = {tag: set() for tag in tags}
    children_map: dict[str, set[str] | None] = {}
    for tag in tags:
        allowed = get_valid_children(tag)
        children_map[tag] = set(allowed) if allowed is not None else None
        if allowed:
            for child in allowed:
                parents.setdefault(child, set()).add(tag)

    elements: dict[str, ElementSchema] = {}
    for tag in tags:
        model = get_model_class(tag)
        open_attrs = bool(model is not None and model.model_config.get("extra") == "allow")
        elements[tag] = ElementSchema(
            tag=tag,
            model=model,
            attributes=_attribute_specs(model) if model is not None else {},
            allowed_children=children_map.get(tag),
            allowed_parents=parents.get(tag, set()),
            open_attrs=open_attrs,
            constraints=element_constraints(tag),
        )
    return SchemaIndex(elements)


def build_schema_index() -> SchemaIndex:
    return _build_schema_index(registry_revision(), rule_registry_revision())


def element_json_schema(tag: str) -> dict[str, JsonValue]:
    """The real Pydantic-derived JSON schema for an element's attribute model
    (BaseModel.model_json_schema()), including Field descriptions and examples.
    Schema consumers reflect this owner instead of maintaining a parallel DSL catalog.
    """
    schema = build_schema_index().get(canonical_tag(tag))
    if schema is None or schema.model is None:
        raise ValueError(f"'{tag}' has no attribute model to reflect a JSON schema from")
    result = TypeAdapter(dict[str, JsonValue]).validate_python(schema.model.model_json_schema())
    constraints = element_constraints(tag)
    if constraints:
        result["constraints"] = TypeAdapter(JsonValue).validate_python(serialize_constraints(constraints))
    else:
        result.pop("constraints", None)
    return result
