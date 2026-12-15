"""Dispatch XML elements to built-in or registered extension parsers."""

import copy
import re
from collections.abc import Callable
from pathlib import Path
from typing import Literal, Protocol, runtime_checkable

from datamimic_ce.engine.dsl.parsers.base.client_config import ConnectionProfileLoader
from datamimic_ce.engine.dsl.parsers.input import XmlElement, parse_properties, xml_tag
from datamimic_ce.engine.dsl.statements.base.composite_statement import CompositeStatement
from datamimic_ce.engine.dsl.statements.base.statement import Statement
from datamimic_ce.engine.dsl.statements.flow.branches.condition_statement import ConditionStatement
from datamimic_ce.engine.dsl.statements.flow.loops.while_statement import WhileStatement
from datamimic_ce.engine.dsl.statements.generation.generate_statement import GenerateStatement
from datamimic_ce.engine.dsl.statements.setup.include_statement import IncludeStatement
from datamimic_ce.engine.dsl.statements.setup.setup_statement import SetupStatement
from datamimic_ce.engine.dsl.statements.values.structured.array_statement import ArrayStatement
from datamimic_ce.engine.dsl.statements.values.structured.nested_key_statement import NestedKeyStatement
from datamimic_ce.engine.dsl.vocabulary.constants import element_constants as tags
from datamimic_ce.engine.dsl.vocabulary.constants.element_constants import (
    EL_ARRAY,
    EL_COMMENT,
    EL_CONDITION,
    EL_DATABASE,
    EL_GENERATE,
    EL_MONGODB,
    EL_NESTED_KEY,
    EL_SETUP,
    EL_WHILE,
)
from datamimic_ce.errors import DescriptorLocation, IssueCode, include_error

BUILTIN_PARSERS: dict[str, Callable[..., object]] = {}


@runtime_checkable
class _Parser(Protocol):
    def parse(self, *args: object, **kwargs: object) -> Statement: ...

    def set_runtime_environment(self, value: Literal["development", "production"]) -> None: ...


def get_element_tag_by_statement(stmt: Statement) -> str:
    if isinstance(stmt, ArrayStatement):
        return EL_ARRAY
    elif isinstance(stmt, ConditionStatement):
        return EL_CONDITION
    elif isinstance(stmt, SetupStatement):
        return EL_SETUP
    elif isinstance(stmt, NestedKeyStatement):
        return EL_NESTED_KEY
    elif isinstance(stmt, GenerateStatement):
        return EL_GENERATE
    elif isinstance(stmt, WhileStatement):
        return EL_WHILE
    raise ValueError(f"Cannot get element tag for statement {stmt.__class__.__name__}")


def get_valid_sub_elements_set_by_tag(ele_tag: str) -> set[str] | None:
    from datamimic_ce.engine.dsl.model.registry import get_valid_children

    return get_valid_children(ele_tag)


def get_parser_by_element(
    element: XmlElement,
    properties: dict[str, str] | dict[str, object],
    runtime_environment: Literal["development", "production"] = "production",
) -> _Parser:
    from datamimic_ce.engine.dsl.model.registry import canonical_tag, get_element_definition

    tag = xml_tag(element)
    definition = get_element_definition(tag)
    canonical = canonical_tag(tag)
    parser_class = None if definition is None else definition.parser or BUILTIN_PARSERS.get(canonical)
    if parser_class is None:
        raise ValueError(f"Cannot get parser for element <{tag}>")
    parser = parser_class(element, properties)
    if not isinstance(parser, _Parser):
        raise TypeError(f"Parser for element <{tag}> does not implement the parser contract")
    if tag in {EL_DATABASE, EL_MONGODB}:
        parser.set_runtime_environment(runtime_environment)
    return parser


def parse_sub_elements(
    descriptor_dir: Path,
    element: XmlElement,
    properties: dict[str, str] | dict[str, object] | None,
    parent_stmt: Statement,
    runtime_environment: Literal["development", "production"] = "production",
    *,
    profile_loader: ConnectionProfileLoader,
) -> list[Statement]:
    """Parse child elements, populate ``parent_stmt.sub_statements`` for composite parents, and return them."""
    from datamimic_ce.engine.dsl.model.registry import canonical_tag

    result: list[Statement] = []
    copied_props = copy.deepcopy(properties) if properties else {}

    for child_ele in element:
        child_tag = xml_tag(child_ele)
        if child_tag == EL_COMMENT:
            continue
        canonical = canonical_tag(child_tag)
        # A client parser writes the connection profile into the properties it gets. A copy keeps the profile of one
        # client from reaching the next one (an environment name with a typo must not read the profile before it).
        parser = get_parser_by_element(
            child_ele,
            dict(copied_props) if canonical in {EL_DATABASE, EL_MONGODB} else copied_props,
            runtime_environment,
        )
        profile_kwargs: dict[str, object] = (
            {"profile_loader": profile_loader}
            if canonical
            in {
                EL_GENERATE,
                EL_NESTED_KEY,
                tags.EL_KEY,
                tags.EL_ITEM,
                tags.EL_LIST,
                EL_CONDITION,
                EL_WHILE,
                tags.EL_IF,
                tags.EL_ELSE_IF,
                tags.EL_ELSE,
                EL_DATABASE,
                EL_MONGODB,
            }
            else {}
        )
        if canonical in {EL_GENERATE, EL_NESTED_KEY, tags.EL_VARIABLE, tags.EL_ELEMENT}:
            if canonical == tags.EL_VARIABLE and xml_tag(element) == EL_SETUP:
                stmt = parser.parse(parent_stmt=parent_stmt, has_parent_setup=True)
            elif canonical in {EL_GENERATE, EL_NESTED_KEY}:
                stmt = parser.parse(descriptor_dir=descriptor_dir, parent_stmt=parent_stmt, **profile_kwargs)
            else:
                stmt = parser.parse(parent_stmt=parent_stmt)
        elif canonical in {
            tags.EL_MEMSTORE,
            tags.EL_EXECUTE,
            tags.EL_INCLUDE,
            EL_ARRAY,
            tags.EL_ECHO,
            tags.EL_GENERATOR,
            tags.EL_STATE_MACHINE,
            tags.EL_ASSERT,
        }:
            stmt = parser.parse()
        elif canonical == tags.EL_REFERENCE:
            stmt = parser.parse(parent_stmt=parent_stmt)
        elif canonical == tags.EL_KEY:
            stmt = parser.parse(descriptor_dir=descriptor_dir, parent_stmt=parent_stmt, **profile_kwargs)
        elif canonical in {tags.EL_ITEM, tags.EL_LIST}:
            stmt = parser.parse(descriptor_dir=descriptor_dir, **profile_kwargs)
        elif canonical in {EL_CONDITION, EL_WHILE}:
            if not isinstance(parent_stmt, CompositeStatement):
                raise TypeError(f"<{child_tag}> requires a composite parent statement")
            stmt = parser.parse(descriptor_dir=descriptor_dir, parent_stmt=parent_stmt, **profile_kwargs)
        elif canonical in {tags.EL_IF, tags.EL_ELSE_IF, tags.EL_ELSE}:
            if not isinstance(parent_stmt, ConditionStatement):
                raise TypeError(f"<{child_tag}> requires a condition parent statement")
            stmt = parser.parse(descriptor_dir=descriptor_dir, parent_stmt=parent_stmt, **profile_kwargs)
        elif canonical in {EL_DATABASE, EL_MONGODB}:
            stmt = parser.parse(descriptor_dir=descriptor_dir, **profile_kwargs)
        else:
            stmt = parser.parse(descriptor_dir=descriptor_dir)

        if stmt is None:
            raise ValueError(f"Cannot parse element <{child_tag}>")
        stmt.bind_source(child_ele.sourceline, child_tag)

        if isinstance(stmt, IncludeStatement):
            uri: str = stmt.uri
            if not uri.partition("{")[1] and uri.endswith(".properties"):
                try:
                    copied_props.update(parse_properties(descriptor_dir / uri))
                except FileNotFoundError as error:
                    raise include_error(
                        code=IssueCode.INCLUDE_FILE_NOT_FOUND,
                        uri=Path(uri).name,
                        location=DescriptorLocation("include", attribute="uri"),
                    ) from error

        result.append(stmt)

    if isinstance(parent_stmt, CompositeStatement):
        parent_stmt.sub_statements = result
    return result


def is_property_reference(value: str) -> bool:
    """Return whether the DSL treats the whole attribute as a property reference."""
    return re.match(r"^\{[a-zA-Z_][a-zA-Z0-9_]*(?:\.[a-zA-Z0-9_]+)*\}$", value) is not None


def property_reference_path(value: str) -> list[str] | None:
    """Return the segments of a whole attribute reference, or no segments for literal text."""
    return value[1:-1].split(".") if is_property_reference(value) else None


def retrieve_element_attributes(
    attributes: dict[str, object], properties: dict[str, str] | dict[str, object] | None
) -> dict[str, object]:
    if properties is None:
        return attributes

    for key, value in attributes.items():
        if type(value) is str and (parts := property_reference_path(value)):
            if len(parts) == 1:
                attributes[key] = properties.get(parts[0], value)
            else:
                temp_value: dict | None = properties
                for key_part in parts:
                    if not isinstance(temp_value, dict) or key_part not in temp_value:
                        temp_value = None
                        break
                    temp_value = temp_value[key_part]
                # A found value stays, also a falsy one (0, "", False); only a missing path keeps the text.
                attributes[key] = value if temp_value is None else temp_value

    return attributes
