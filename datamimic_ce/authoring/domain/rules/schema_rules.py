# DATAMIMIC
# Copyright (c) 2023-2025 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License.
# See LICENSE file for the full text of the license.
# For questions and support, contact: info@rapiddweller.com

"""DM1xx — syntax/schema rules, driven entirely by the derived SchemaIndex
(model_fields + nesting table): unknown elements/attributes, nesting, required
attributes, enum values. No hand-copied schema knowledge."""

import difflib
import re
from collections.abc import Iterable

from lxml import etree

from datamimic_ce.authoring.domain.rule_catalog import authoring_rule_definition
from datamimic_ce.authoring.domain.rules.base import LintContext, Rule
from datamimic_ce.authoring.domain.xml_diagnostics import Diagnostic
from datamimic_ce.engine.dsl.api import (
    ATTR_GENERATOR,
    ATTR_SOURCE,
    ATTR_STORAGE,
    ATTR_WHERE,
    DATA_TYPE_DICT,
    DATA_TYPE_LIST,
    EL_COMMENT,
    EL_KEY,
    EL_NESTED_KEY,
    EL_SETUP,
    EL_VARIABLE,
    KEY_DISTRIBUTION_VALUES,
    ValidValues,
    resolved_values,
)
from datamimic_ce.engine.dsl.vocabulary.constants.element_constants import KEY_TAGS
from datamimic_ce.engine.dsl.vocabulary.value_literals import parse_literal_values
from datamimic_ce.errors import GUIDANCE_FILE_LOOKUP

_DATE_TYPE_GUESSES = {"datetime", "date", "timestamp", "time"}
# <key>, <id>, <element> and <variable> take min and max as generator arguments (#456, #460); others take the call.
_GENERATOR_PARAMETERS = 'Pass generator parameters in the call: generator="IntegerGenerator(min=1, max=9)".'
# The generator parameters that agents write as attributes; another unknown attribute keeps the valid list.
_GENERATOR_BOUNDS = frozenset(("min", "max", "granularity"))
# Agents write where= on a value element to look up a row of a second file (campaign b3, e07).
_WHERE_ON_VALUE = f"where= keeps rows of a <generate> or <iterate> file source. {GUIDANCE_FILE_LOOKUP}"
# The run refuses storage= at setup level (I830) only after it starts; lint names the fix first (#442 T3).
_STORAGE_AT_SETUP = (
    f"storage= holds rows for one record: move this <variable> into the <generate> that reads it. "
    f"{GUIDANCE_FILE_LOOKUP}"
)


def _key_id_data_types(ctx: LintContext) -> frozenset[str]:
    """<key>/<id> valid scalar types, read from KeyModel's declared ValidValues(type=) fact
    via the schema index (the registered source — no private model-constant import)."""
    schema = ctx.schemas.get(EL_KEY)
    if schema is not None:
        for fact in schema.constraints:
            if isinstance(fact, ValidValues) and fact.attr == "type":
                return resolved_values(fact)
    return frozenset()


def _distribution_fact(ctx: LintContext, tag: str) -> ValidValues | None:
    """Read a tag's distribution vocabulary from its central model contract."""
    schema = ctx.schemas.get(tag)
    if schema is None:
        return None
    return next(
        (fact for fact in schema.constraints if isinstance(fact, ValidValues) and fact.attr == "distribution"),
        None,
    )


class RootIsSetup(Rule):
    definition = authoring_rule_definition("DM106")

    def check(self, ctx: LintContext) -> Iterable[Diagnostic]:
        root_tag = str(ctx.root.tag)
        if root_tag != EL_SETUP:
            yield ctx.diag(
                type(self),
                ctx.root,
                evidence=f"root is <{root_tag}>",
            )


# Build shows this hint first. At the default 0.6 an unrelated name (table, record, data) got a wrong element; a
# wrong hint costs more than the known-elements list, which is shown when no name is close enough.
_SUGGESTION_CUTOFF = 0.7


class UnknownElement(Rule):
    definition = authoring_rule_definition("DM101")

    def check(self, ctx: LintContext) -> Iterable[Diagnostic]:
        known = ctx.schemas.tags
        for element in ctx.iter():
            tag = str(element.tag)
            if tag not in known:
                suggestion = difflib.get_close_matches(tag, sorted(known), n=1, cutoff=_SUGGESTION_CUTOFF)
                hint = (
                    f"Did you mean <{suggestion[0]}>?" if suggestion else f"Known elements: {', '.join(sorted(known))}."
                )
                yield ctx.diag(
                    type(self),
                    element,
                    evidence=f"element is <{tag}>",
                    fix_context=hint,
                    names_only=True,  # the registry's element names, never an attribute value
                )


class InvalidChild(Rule):
    definition = authoring_rule_definition("DM102")

    def check(self, ctx: LintContext) -> Iterable[Diagnostic]:
        for element in ctx.iter():
            tag = str(element.tag)
            schema = ctx.schemas.get(tag)
            if schema is None or schema.allowed_children is None or not schema.allowed_children:
                continue  # unknown (DM101), free nesting, or leaf (DM107)
            for child in element:
                if not isinstance(child.tag, str) or child.tag == EL_COMMENT:
                    continue
                if child.tag not in schema.allowed_children and child.tag in ctx.schemas.tags:
                    yield ctx.diag(
                        type(self),
                        child,
                        evidence=f"<{child.tag}> appears inside <{tag}>",
                        fix_context=f"<{tag}> accepts: {', '.join(sorted(schema.allowed_children))}.",
                    )
                elif tag == EL_SETUP and child.tag == EL_VARIABLE and child.get(ATTR_STORAGE) is not None:
                    yield ctx.diag(
                        type(self),
                        child,
                        evidence="<variable storage> appears inside <setup>",
                        fix_context=_STORAGE_AT_SETUP,
                        names_only=True,
                    )


class LeafHasChildren(Rule):
    definition = authoring_rule_definition("DM107")

    def check(self, ctx: LintContext) -> Iterable[Diagnostic]:
        for element in ctx.iter():
            tag = str(element.tag)
            schema = ctx.schemas.get(tag)
            if schema is None or schema.allowed_children is None or schema.allowed_children:
                continue
            for child in element:
                if isinstance(child.tag, str) and child.tag != EL_COMMENT:
                    yield ctx.diag(
                        type(self),
                        child,
                        evidence=f"<{tag}> contains <{child.tag}>",
                        fix_context=f"Remove <{child.tag}> or move it to a container element.",
                    )


class UnknownAttribute(Rule):
    definition = authoring_rule_definition("DM103")

    def check(self, ctx: LintContext) -> Iterable[Diagnostic]:
        for element in ctx.iter():
            tag = str(element.tag)
            schema = ctx.schemas.get(tag)
            if schema is None or schema.model is None or schema.open_attrs:
                continue  # unknown element, no attribute schema, or credentials-style open model
            valid = set(schema.attributes)
            for attr in element.attrib:
                if str(attr) not in valid:
                    # lxml names a namespaced attribute {uri}local; the URI is a value and can carry credentials.
                    attr_name = etree.QName(attr).localname
                    suggestion = difflib.get_close_matches(attr_name, sorted(valid), n=1)
                    hint = (
                        "Remove the namespace prefix; DATAMIMIC attributes have no namespace."
                        if attr_name != str(attr)
                        else _WHERE_ON_VALUE
                        if attr_name == ATTR_WHERE and tag in (EL_VARIABLE, EL_NESTED_KEY)
                        else f"Did you mean '{suggestion[0]}'?"
                        if suggestion
                        else _GENERATOR_PARAMETERS
                        if element.get(ATTR_GENERATOR) is not None and attr_name in _GENERATOR_BOUNDS
                        else f"Valid attributes: {', '.join(sorted(valid))}."
                    )
                    yield ctx.diag(
                        type(self),
                        element,
                        evidence=f"attribute '{attr_name}' appears on <{tag}>",
                        fix_context=f"Attribute '{attr_name}' is unknown on <{tag}>. {hint}",
                        names_only=True,
                        attribute=attr_name,
                    )


class MissingRequiredAttribute(Rule):
    definition = authoring_rule_definition("DM104")

    def check(self, ctx: LintContext) -> Iterable[Diagnostic]:
        for element in ctx.iter():
            tag = str(element.tag)
            schema = ctx.schemas.get(tag)
            # open_attrs models (<database>/<mongodb>) get their required credentials
            # fulfilled from conf/{env}.env.properties — not from XML attributes
            if schema is None or schema.model is None or schema.open_attrs:
                continue
            for spec in schema.attributes.values():
                if spec.required and spec.name not in element.attrib:
                    yield ctx.diag(
                        type(self),
                        element,
                        evidence=f"<{tag}> is missing '{spec.name}'",
                        fix_context=f'Add {spec.name}="..." to <{tag}>.',
                        names_only=True,
                        attribute=spec.name,
                    )


def _check_distribution_element(
    ctx: LintContext, element: etree._Element, tag: str, distribution: str
) -> Iterable[Diagnostic]:
    """Validate one element's distribution= value against the registered fact."""
    distribution_fact = _distribution_fact(ctx, tag)
    valid_distributions = resolved_values(distribution_fact) if distribution_fact is not None else frozenset()
    if distribution_fact is None or distribution in valid_distributions:
        return
    if distribution_fact is KEY_DISTRIBUTION_VALUES:
        hint = (
            f"<{tag}>'s distribution shapes a numeric range (needs "
            f'type="int"/"float"/"decimal" with min=/max=). Use one of: '
            f"{', '.join(sorted(valid_distributions))}."
        )
        if element.get(ATTR_SOURCE) is not None:
            hint = f"A <{tag} source> already draws by the weights of its file: remove distribution=. {hint}"
    else:
        hint = f"Use one of: {', '.join(sorted(valid_distributions))}."
    yield ctx.diag(
        InvalidAttributeValue,
        element,
        evidence=f"distribution='{distribution}' on <{tag}>",
        fix_context=hint,
        names_only=True,  # the tag and the registered distribution names, never the written value
        allowed_names=tuple(sorted(valid_distributions)),
    )


def _check_type_element(
    ctx: LintContext,
    element: etree._Element,
    tag: str,
    key_id_data_types: frozenset[str],
    nestedkey_variable_data_types: frozenset[str],
) -> Iterable[Diagnostic]:
    """Validate one element's type= value when the element enforces scalar types."""
    # On <variable>/<nestedKey> WITH a source=, type= is not a scalar cast — it's the
    # sourceEntity->type->name physical-entity fallback and can be any string.
    reads_source = tag in (EL_VARIABLE, EL_NESTED_KEY) and element.get("source")
    if tag not in (*KEY_TAGS, EL_NESTED_KEY, EL_VARIABLE) or reads_source:
        return
    valid_types = key_id_data_types if tag in KEY_TAGS else nestedkey_variable_data_types
    type_value = element.get("type")
    if type_value is None or type_value in valid_types:
        return
    if type_value.lower() in _DATE_TYPE_GUESSES:
        hint = (
            "DATAMIMIC has no scalar date/time type. For a timestamp field use "
            'generator="DateTimeGenerator" (or, inside a time-series <generate '
            'start= end= interval=>, script="ts.now").'
        )
    else:
        hint = f"Use one of: {', '.join(sorted(valid_types))}."
    yield ctx.diag(
        InvalidAttributeValue,
        element,
        evidence=f"type='{type_value}' on <{tag}>",
        fix_context=hint,
        names_only=True,  # a static text or the registered type names, never the written value
        allowed_names=tuple(sorted(valid_types)),
    )


def _check_int_attributes(ctx: LintContext, element: etree._Element, tag: str) -> Iterable[Diagnostic]:
    """Validate that attributes annotated as int hold integer values."""
    schema = ctx.schemas.get(tag)
    if schema is None:
        return
    for attr, value in element.attrib.items():
        spec = schema.attributes.get(str(attr))
        value_str = str(value)
        if spec is not None and "int" in spec.annotation and not value_str.lstrip("-").isdigit():
            yield ctx.diag(
                InvalidAttributeValue,
                element,
                evidence=f"attribute '{attr!s}' has non-integer value '{value_str}'",
                fix_context=f"Set {attr!s} to a whole number.",
            )


def _check_values_literal(ctx: LintContext, element: etree._Element, tag: str) -> Iterable[Diagnostic]:
    """Build rejects a values= text that is not a CE literal; lint reports the same class before a run (#485)."""
    if tag not in (*KEY_TAGS, EL_NESTED_KEY, EL_VARIABLE):
        return
    values = element.get("values")
    # The runtime substitutes whole-value property references before parsing values. Lint sees the original XML,
    # so defer these to the parser rather than rejecting a placeholder as an invalid literal.
    if values is None or re.fullmatch(r"\{[a-zA-Z_][a-zA-Z0-9_]*(?:\.[a-zA-Z0-9_]+)*\}", values):
        return
    try:
        parse_literal_values(values)
    except (ValueError, SyntaxError):
        yield ctx.diag(
            InvalidAttributeValue,
            element,
            evidence="attribute 'values' is not a CE literal list",
            fix_context="Write values as quoted Python literals, for example values=\"'A', 'B'\" or values=\"[1, 2]\".",
            names_only=True,  # the example literals are static vocabulary, never the value the agent wrote
            attribute="values",
        )


class InvalidAttributeValue(Rule):
    definition = authoring_rule_definition("DM105")

    def check(self, ctx: LintContext) -> Iterable[Diagnostic]:
        key_id_data_types = _key_id_data_types(ctx)
        # NestedKey/Variable: declare no type enforcement at parse today (per plan R5).
        # Extend lint set to include structural markers (list/dict) in addition to scalar
        # core. This is a lint-only extension; engine-side enforcement is out of scope.
        nestedkey_variable_data_types = key_id_data_types | {DATA_TYPE_LIST, DATA_TYPE_DICT}
        for element in ctx.iter():
            tag = str(element.tag)
            distribution = element.get("distribution")
            if distribution is not None:
                yield from _check_distribution_element(ctx, element, tag, distribution)
            yield from _check_type_element(ctx, element, tag, key_id_data_types, nestedkey_variable_data_types)
            yield from _check_int_attributes(ctx, element, tag)
            yield from _check_values_literal(ctx, element, tag)


RULES: tuple[type[Rule], ...] = (
    RootIsSetup,
    UnknownElement,
    InvalidChild,
    LeafHasChildren,
    UnknownAttribute,
    MissingRequiredAttribute,
    InvalidAttributeValue,
)
