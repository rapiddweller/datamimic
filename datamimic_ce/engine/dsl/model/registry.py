# DATAMIMIC
# Copyright (c) 2023-2025 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License.
# See LICENSE file for the full text of the license.
# For questions and support, contact: info@rapiddweller.com

"""Canonical CE DSL element facts for parsing and authoring.

Parser implementations are bound by the parsing layer. Extensions register
structure and constraints atomically; built-in definitions remain immutable.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from functools import lru_cache
from typing import TYPE_CHECKING

from pydantic import BaseModel

from datamimic_ce.engine.dsl.vocabulary.constants.element_constants import (
    BRANCH_TAGS,
    DATABASE_TAGS,
    EL_ARRAY,
    EL_ASSERT,
    EL_CONDITION,
    EL_DATABASE,
    EL_DEMOGRAPHICS,
    EL_ECHO,
    EL_ELEMENT,
    EL_ELSE,
    EL_ELSE_IF,
    EL_EXECUTE,
    EL_FIELD,
    EL_GENERATE,
    EL_GENERATOR,
    EL_IF,
    EL_INCLUDE,
    EL_ITEM,
    EL_KEY,
    EL_LIST,
    EL_MEMSTORE,
    EL_MONGODB,
    EL_NESTED_KEY,
    EL_REFERENCE,
    EL_SETUP,
    EL_STATE_MACHINE,
    EL_TRANSITION,
    EL_VALUE,
    EL_VARIABLE,
    EL_WHILE,
    GENERATE_TAGS,
    KEY_TAGS,
)
from datamimic_ce.engine.dsl.vocabulary.contracts.dsl_element import (
    BoundedExecutionProfile,
    BoundedExecutionStrategy,
    ElementContentMode,
    ElementContentModeKind,
)

if TYPE_CHECKING:
    from datamimic_ce.engine.dsl.model.constraints.types import Constraint


@dataclass(frozen=True)
class ElementDefinition:
    """Machine-readable definition of one canonical DSL element."""

    tag: str
    model: type[BaseModel] | None
    parser: Callable[..., object] | None
    allowed_children: frozenset[str] | None = frozenset()
    aliases: frozenset[str] = frozenset()

    client_family: bool = False
    memory_store: bool = False
    content_modes: tuple[ElementContentMode, ...] = ()
    singleton_children: frozenset[str] = frozenset()
    bounded_execution_profile: BoundedExecutionProfile = BoundedExecutionProfile()

    @property
    def content_attributes(self) -> frozenset[str]:
        return frozenset(name for mode in self.content_modes for name in mode.required_attributes)

    def __post_init__(self) -> None:
        if not self.tag:
            raise ValueError("element tag must not be empty")
        if self.tag in self.aliases:
            raise ValueError(f"canonical element tag <{self.tag}> cannot alias itself")
        if self.allowed_children is not None:
            object.__setattr__(self, "allowed_children", frozenset(self.allowed_children))
        object.__setattr__(self, "aliases", frozenset(self.aliases))


@lru_cache(maxsize=1)
def _builtin_definitions() -> dict[str, ElementDefinition]:
    """Build built-in grammar facts without importing parsing implementations."""
    from datamimic_ce.engine.dsl.model.flow.branches.else_if_model import ElseIfModel
    from datamimic_ce.engine.dsl.model.flow.branches.if_model import IfModel
    from datamimic_ce.engine.dsl.model.flow.commands.assert_model import AssertModel
    from datamimic_ce.engine.dsl.model.flow.commands.execute_model import ExecuteModel
    from datamimic_ce.engine.dsl.model.flow.loops.while_model import WhileModel
    from datamimic_ce.engine.dsl.model.generation.generate_model import GenerateModel
    from datamimic_ce.engine.dsl.model.setup.database_model import DatabaseModel
    from datamimic_ce.engine.dsl.model.setup.demographics_model import DemographicsModel
    from datamimic_ce.engine.dsl.model.setup.generators.generator_model import GeneratorModel
    from datamimic_ce.engine.dsl.model.setup.generators.state_machine_model import StateMachineModel
    from datamimic_ce.engine.dsl.model.setup.generators.transition_model import TransitionModel
    from datamimic_ce.engine.dsl.model.setup.include_model import IncludeModel
    from datamimic_ce.engine.dsl.model.setup.memstore_model import MemstoreModel
    from datamimic_ce.engine.dsl.model.setup.mongodb_model import MongoDBModel
    from datamimic_ce.engine.dsl.model.setup.setup_model import SetupModel
    from datamimic_ce.engine.dsl.model.values.references.reference_field_model import ReferenceFieldModel
    from datamimic_ce.engine.dsl.model.values.references.reference_model import ReferenceModel
    from datamimic_ce.engine.dsl.model.values.scalar.element_model import ElementModel
    from datamimic_ce.engine.dsl.model.values.scalar.key_model import KeyModel
    from datamimic_ce.engine.dsl.model.values.scalar.value_model import ValueModel
    from datamimic_ce.engine.dsl.model.values.structured.array_model import ArrayModel
    from datamimic_ce.engine.dsl.model.values.structured.item_model import ItemModel
    from datamimic_ce.engine.dsl.model.values.structured.list_model import ListModel
    from datamimic_ce.engine.dsl.model.values.structured.nested_key_model import NestedKeyModel
    from datamimic_ce.engine.dsl.model.values.variables.variable_model import VariableModel

    counted = BoundedExecutionProfile(BoundedExecutionStrategy.COUNTED, ("count", "minCount", "maxCount"), "source")
    container = BoundedExecutionProfile(BoundedExecutionStrategy.CONTAINER)
    neutral = BoundedExecutionProfile(BoundedExecutionStrategy.NEUTRAL)
    definitions = (
        # <setup> is parsed by DescriptorParser directly, so it has no child-dispatch parser.
        ElementDefinition(
            EL_SETUP,
            SetupModel,
            None,
            frozenset(
                {
                    *DATABASE_TAGS,
                    *GENERATE_TAGS,
                    EL_INCLUDE,
                    EL_MEMSTORE,
                    EL_EXECUTE,
                    EL_ECHO,
                    EL_VARIABLE,
                    EL_GENERATOR,
                    EL_DEMOGRAPHICS,
                    EL_STATE_MACHINE,
                    EL_ASSERT,
                }
            ),
            bounded_execution_profile=container,
        ),
        ElementDefinition(
            EL_GENERATE,
            GenerateModel,
            None,
            frozenset(
                {
                    *GENERATE_TAGS,
                    *KEY_TAGS,
                    EL_VARIABLE,
                    EL_REFERENCE,
                    EL_NESTED_KEY,
                    EL_LIST,
                    EL_ARRAY,
                    EL_ECHO,
                    EL_CONDITION,
                    EL_WHILE,
                    EL_INCLUDE,
                    EL_ASSERT,
                }
            ),
            frozenset(GENERATE_TAGS) - {EL_GENERATE},
            bounded_execution_profile=counted,
        ),
        ElementDefinition(
            EL_KEY,
            KeyModel,
            None,
            frozenset({EL_ELEMENT}),
            frozenset(KEY_TAGS) - {EL_KEY},
            bounded_execution_profile=container,
        ),
        ElementDefinition(EL_VARIABLE, VariableModel, None, bounded_execution_profile=neutral),
        ElementDefinition(
            EL_NESTED_KEY,
            NestedKeyModel,
            None,
            frozenset(
                {
                    *KEY_TAGS,
                    EL_VARIABLE,
                    EL_NESTED_KEY,
                    EL_EXECUTE,
                    EL_LIST,
                    EL_ECHO,
                    EL_ELEMENT,
                    EL_ARRAY,
                    EL_CONDITION,
                    EL_WHILE,
                    EL_ASSERT,
                }
            ),
            bounded_execution_profile=counted,
        ),
        ElementDefinition(
            EL_ARRAY,
            ArrayModel,
            None,
            frozenset({EL_VALUE}),
            bounded_execution_profile=BoundedExecutionProfile(BoundedExecutionStrategy.COUNTED, ("count",)),
        ),
        # Child-only elements have models for authoring but no standalone parser.
        ElementDefinition(EL_VALUE, ValueModel, None, bounded_execution_profile=neutral),
        ElementDefinition(EL_LIST, ListModel, None, frozenset({EL_ITEM}), bounded_execution_profile=container),
        ElementDefinition(
            EL_ITEM,
            ItemModel,
            None,
            frozenset({*KEY_TAGS, EL_NESTED_KEY, EL_LIST, EL_ARRAY, EL_ELEMENT}),
            bounded_execution_profile=container,
        ),
        ElementDefinition(
            EL_REFERENCE, ReferenceModel, None, frozenset({EL_FIELD}), bounded_execution_profile=container
        ),
        ElementDefinition(EL_FIELD, ReferenceFieldModel, None, bounded_execution_profile=neutral),
        ElementDefinition(
            EL_INCLUDE,
            IncludeModel,
            None,
            frozenset({EL_SETUP}),
            singleton_children=frozenset({EL_SETUP}),
            # Build and dry-run resolve the literal include graph from the workspace and check every step.
            bounded_execution_profile=BoundedExecutionProfile(
                BoundedExecutionStrategy.NEUTRAL, dependency_attribute="uri"
            ),
        ),
        ElementDefinition(EL_MEMSTORE, MemstoreModel, None, memory_store=True, bounded_execution_profile=neutral),
        ElementDefinition(
            EL_EXECUTE,
            ExecuteModel,
            None,
            content_modes=(
                ElementContentMode(ElementContentModeKind.URI, ("uri",)),
                ElementContentMode(ElementContentModeKind.SCRIPT, ("script",)),
                ElementContentMode(ElementContentModeKind.INLINE),
            ),
            bounded_execution_profile=BoundedExecutionProfile(BoundedExecutionStrategy.PYTHON_LIBRARY),
        ),
        ElementDefinition(EL_DATABASE, DatabaseModel, None, client_family=True, bounded_execution_profile=neutral),
        ElementDefinition(EL_MONGODB, MongoDBModel, None, client_family=True, bounded_execution_profile=neutral),
        ElementDefinition(EL_IF, IfModel, None, None, bounded_execution_profile=container),
        ElementDefinition(EL_ELSE_IF, ElseIfModel, None, None, bounded_execution_profile=container),
        ElementDefinition(EL_ELSE, None, None, None, bounded_execution_profile=container),
        ElementDefinition(
            EL_CONDITION,
            None,
            None,
            frozenset(BRANCH_TAGS),
            singleton_children=frozenset({EL_IF, EL_ELSE}),
            bounded_execution_profile=container,
        ),
        ElementDefinition(
            EL_ECHO,
            None,
            None,
            content_modes=(ElementContentMode(ElementContentModeKind.TEXT),),
            bounded_execution_profile=neutral,
        ),
        ElementDefinition(EL_ELEMENT, ElementModel, None, bounded_execution_profile=neutral),
        ElementDefinition(EL_GENERATOR, GeneratorModel, None, bounded_execution_profile=neutral),
        ElementDefinition(EL_DEMOGRAPHICS, DemographicsModel, None, bounded_execution_profile=neutral),
        ElementDefinition(
            EL_STATE_MACHINE, StateMachineModel, None, frozenset({EL_TRANSITION}), bounded_execution_profile=neutral
        ),
        ElementDefinition(EL_TRANSITION, TransitionModel, None, bounded_execution_profile=neutral),
        ElementDefinition(EL_WHILE, WhileModel, None, None),
        ElementDefinition(EL_ASSERT, AssertModel, None, bounded_execution_profile=neutral),
    )
    return {definition.tag: definition for definition in definitions}


_extension_definitions: dict[str, ElementDefinition] = {}
_registry_revision = 0


def _definitions() -> dict[str, ElementDefinition]:
    return {**_builtin_definitions(), **_extension_definitions}


@lru_cache(maxsize=1)
def _alias_map(_revision: int) -> dict[str, str]:
    return {alias: definition.tag for definition in _definitions().values() for alias in definition.aliases}


def registry_revision() -> int:
    """Return a monotonic revision used by derived-schema caches."""
    return _registry_revision


def _register_element_definition(definition: ElementDefinition) -> None:
    """Register the structural half of an extension contract."""
    global _registry_revision

    occupied = set(_definitions()) | set(_alias_map(_registry_revision))
    requested = {definition.tag, *definition.aliases}
    conflicts = occupied & requested
    if conflicts:
        rendered = ", ".join(f"<{tag}>" for tag in sorted(conflicts))
        raise ValueError(f"element tag or alias already registered: {rendered}")
    _extension_definitions[definition.tag] = definition
    _registry_revision += 1


def _unregister_element_definition(tag: str) -> None:
    """Remove the structural half of an extension contract."""
    global _registry_revision

    canonical = canonical_tag(tag)
    if canonical not in _extension_definitions:
        raise KeyError(f"extension element <{tag}> is not registered")
    del _extension_definitions[canonical]
    _registry_revision += 1


def register_element_extension(
    definition: ElementDefinition,
    constraints: tuple[Constraint, ...] = (),
) -> None:
    """Atomically register structure and business rules for one extension element."""
    from datamimic_ce.engine.dsl.model.constraints.registry import (
        register_extension_constraints,
        unregister_extension_constraints,
    )

    _register_element_definition(definition)
    registered_rule_tags: list[str] = []
    try:
        for tag in (definition.tag, *sorted(definition.aliases)):
            register_extension_constraints(tag, constraints)
            registered_rule_tags.append(tag)
    except Exception:
        for tag in reversed(registered_rule_tags):
            unregister_extension_constraints(tag)
        _unregister_element_definition(definition.tag)
        raise


def unregister_element_extension(tag: str) -> None:
    """Atomically remove structure and business rules for one extension element."""
    from datamimic_ce.engine.dsl.model.constraints.registry import (
        element_constraints,
        register_extension_constraints,
        unregister_extension_constraints,
    )

    definition = get_element_definition(tag)
    canonical = canonical_tag(tag)
    if definition is None or canonical not in _extension_definitions:
        raise KeyError(f"extension element <{tag}> is not registered")

    contracts = {
        registered_tag: element_constraints(registered_tag)
        for registered_tag in (definition.tag, *sorted(definition.aliases))
    }
    removed: list[str] = []
    try:
        for registered_tag in contracts:
            unregister_extension_constraints(registered_tag)
            removed.append(registered_tag)
        _unregister_element_definition(canonical)
    except Exception:
        for registered_tag in removed:
            register_extension_constraints(registered_tag, contracts[registered_tag])
        raise


def canonical_tag(tag: str) -> str:
    """Resolve an authoring alias to its canonical runtime tag."""
    return _alias_map(_registry_revision).get(tag, tag)


def element_aliases() -> dict[str, str]:
    """Return a snapshot of alias-to-canonical mappings."""
    return _alias_map(_registry_revision).copy()


def list_element_tags() -> list[str]:
    """List canonical, alias, model-less, and child-only element tags."""
    result: list[str] = []
    for definition in _definitions().values():
        result.append(definition.tag)
        result.extend(sorted(definition.aliases))
    return result


def get_element_definition(tag: str) -> ElementDefinition | None:
    """Return the canonical definition for a tag or alias."""
    canonical = canonical_tag(tag)
    return _extension_definitions.get(canonical, _builtin_definitions().get(canonical))


def get_model_class(tag: str) -> type[BaseModel] | None:
    definition = get_element_definition(tag)
    return definition.model if definition is not None else None


def get_valid_children(tag: str, *, canonical: bool = False) -> set[str] | None:
    """Return declared child spellings or their canonical tags. None permits any child."""
    definition = get_element_definition(tag)
    if definition is None:
        return set()
    children = definition.allowed_children
    if children is None:
        return None
    return {canonical_tag(child) for child in children} if canonical else set(children)
