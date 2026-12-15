# DATAMIMIC
# Copyright (c) 2023-2025 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License.
# See LICENSE file for the full text of the license.
# For questions and support, contact: info@rapiddweller.com

"""DM3xx — best-practice rules where the ENGINE STAYS SILENT and does something
surprising. These are the linter's flagship rules: nothing else catches them."""

import re
from collections.abc import Iterable
from dataclasses import dataclass
from math import isfinite

from lxml import etree

from datamimic_ce.authoring.domain.rule_catalog import authoring_rule_definition
from datamimic_ce.authoring.domain.rules.base import LintContext, Rule
from datamimic_ce.authoring.domain.script_semantics import IMPORT_NAME, iterates_a_set
from datamimic_ce.authoring.domain.xml_diagnostics import Diagnostic
from datamimic_ce.domains.api import finite_number_sequence_capacity
from datamimic_ce.engine.dsl.api import (
    DATA_TYPE_DECIMAL,
    DATA_TYPE_DICT,
    DATA_TYPE_FLOAT,
    DATA_TYPE_INT,
    EL_CONDITION,
    EL_ELSE,
    EL_ELSE_IF,
    EL_IF,
    EL_NESTED_KEY,
    EL_REFERENCE,
    EL_VARIABLE,
    attribute_is_true,
)
from datamimic_ce.engine.dsl.targets import parse_consumer, resolve_memstore_entity, resolve_memstore_target
from datamimic_ce.engine.dsl.vocabulary.constants.attribute_constants import ATTR_MAX, ATTR_MIN
from datamimic_ce.engine.dsl.vocabulary.constants.element_constants import GENERATE_TAGS, KEY_TAGS
from datamimic_ce.engine.dsl.vocabulary.enums.distribution_enums import (
    NumberDistribution,
    SourceDistribution,
    declared_source_can_exhaust,
    is_positional_number_sequence,
)
from datamimic_ce.engine.dsl.vocabulary.product_identity import resolve_source_entity
from datamimic_ce.engine.dsl.vocabulary.source_capabilities import (
    is_weighted_draw,
    source_file_format_for,
)
from datamimic_ce.errors import SCRIPT_IMPORT_FIX

_SOURCE_READERS = (*GENERATE_TAGS, EL_VARIABLE, EL_NESTED_KEY, EL_REFERENCE)


def _ordered_source(element: etree._Element) -> str | None:
    """Only sources that support ordering can act on the distribution advice."""
    source = element.get("source")
    if element.tag in GENERATE_TAGS and element.get("weightColumn") is not None:
        return None
    if source is None or (element.tag == EL_VARIABLE and is_weighted_draw(source_file_format_for(EL_VARIABLE, source))):
        return None
    return source


# A bare __name__ token (the string-interpolation syntax) used as an identifier —
# not `.__dunder__` attribute access, which is legitimate Python.
_INTERP_TOKEN = re.compile(r"(?<![\w.])__[A-Za-z]\w*__")
# Attributes evaluated as Python expressions, where __var__ interpolation does NOT apply.
_SCRIPT_ATTRS = ("script", "condition", "where")
_CONDITIONAL_TAGS = (EL_CONDITION, EL_IF, EL_ELSE_IF, EL_ELSE)


@dataclass(frozen=True)
class _NestedSequenceAnalysis:
    element: etree._Element
    distribution: NumberDistribution
    capacity: int
    demand: int | None
    unknown_reason: str | None


def _sequence_number(raw: str) -> int | float:
    # Runtime passes integer literals to the generator without rounding them to binary64.
    try:
        return int(raw)
    except ValueError:
        return float(raw)


def _sequence_capacity(element: etree._Element) -> tuple[NumberDistribution, int] | None:
    """Resolve capacity from the same enum and iterator helper as runtime generation."""
    raw_distribution = element.get("distribution")
    if raw_distribution is None:
        return None
    try:
        distribution = NumberDistribution(raw_distribution)
    except ValueError:
        return None  # DM105 owns unknown distribution values
    if not is_positional_number_sequence(distribution):
        return None

    data_type = element.get("type")
    if data_type not in (DATA_TYPE_INT, DATA_TYPE_FLOAT, DATA_TYPE_DECIMAL):
        return None  # central type/range constraints own invalid shapes
    integral = data_type == DATA_TYPE_INT
    try:
        minimum = _sequence_number(element.get(ATTR_MIN, "0"))
        maximum = _sequence_number(element.get(ATTR_MAX, "1000000" if integral else "10"))
        granularity = 1 if integral else _sequence_number(element.get("granularity", "0.1"))
    except ValueError:
        return None
    if any(isinstance(value, float) and not isfinite(value) for value in (minimum, maximum, granularity)):
        return None
    capacity = finite_number_sequence_capacity(distribution, minimum, maximum, granularity)
    return (distribution, capacity) if capacity is not None else None


def _literal_nested_demand(
    element: etree._Element,
    cardinality_scopes: list[etree._Element],
) -> tuple[int | None, str | None]:
    """Prove total uses of one root-cached sequence, or explain why it is dynamic."""
    conditional_reason = _conditional_demand_reason(element)
    if conditional_reason is not None:
        return None, conditional_reason

    demand = 1
    for scope in cardinality_scopes:
        factor, unknown_reason = _literal_scope_factor(scope)
        if unknown_reason is not None:
            return None, unknown_reason
        demand *= factor
    return demand, None


def _conditional_demand_reason(element: etree._Element) -> str | None:
    if element.get("condition") is not None:
        return "a condition can change how many rows evaluate the field"
    if any(isinstance(ancestor.tag, str) and ancestor.tag in _CONDITIONAL_TAGS for ancestor in element.iterancestors()):
        return "a condition can change how many rows evaluate the field"
    return None


def _literal_scope_factor(scope: etree._Element) -> tuple[int, str | None]:
    scope_tag = scope.tag.decode() if isinstance(scope.tag, bytes) else str(scope.tag)
    scope_name = scope.get("name") or ""
    if scope.get("condition") is not None:
        return 1, f"<{scope_tag}> '{scope_name}' has condition= and may be skipped"
    if scope.get("source") is not None or scope.get("script") is not None:
        return 1, f"<{scope_tag}> '{scope_name}' derives cardinality from source/script"
    dynamic_attrs = ("start", "end", "interval", "minCount", "maxCount")
    if any(scope.get(attr) is not None for attr in dynamic_attrs):
        return 1, f"<{scope_tag}> '{scope_name}' has non-literal cardinality semantics"
    count = scope.get("count")
    if scope_tag == EL_NESTED_KEY and count is None and scope.get("type") == DATA_TYPE_DICT:
        return 1, None
    if count is None or not count.isdigit():
        return 1, f"<{scope_tag}> '{scope_name}' does not have a literal count"
    return int(count), None


def _nested_sequence_analyses(ctx: LintContext) -> Iterable[_NestedSequenceAnalysis]:
    for element in ctx.iter(*KEY_TAGS):
        resolved = _sequence_capacity(element)
        if resolved is None:
            continue
        cardinality_scopes = [
            ancestor
            for ancestor in element.iterancestors()
            if isinstance(ancestor.tag, str) and ancestor.tag in (*GENERATE_TAGS, EL_NESTED_KEY)
        ]
        generate_scope_count = sum(scope.tag in GENERATE_TAGS for scope in cardinality_scopes)
        has_nested_key_scope = any(scope.tag == EL_NESTED_KEY for scope in cardinality_scopes)
        if generate_scope_count < 2 and not has_nested_key_scope:
            continue  # a field directly in one top-level generate is intentionally out of scope
        distribution, capacity = resolved
        demand, unknown_reason = _literal_nested_demand(element, cardinality_scopes)
        yield _NestedSequenceAnalysis(element, distribution, capacity, demand, unknown_reason)


class DistributionDefaultsToRandom(Rule):
    definition = authoring_rule_definition("DM301")

    def check(self, ctx: LintContext) -> Iterable[Diagnostic]:
        for element in ctx.iter(*_SOURCE_READERS):
            if _ordered_source(element) is not None and element.get("distribution") is None:
                yield ctx.diag(
                    type(self),
                    element,
                    evidence=f'source="{element.get("source")}" has no distribution',
                )


class NonOrderedLoadsWholeSource(Rule):
    definition = authoring_rule_definition("DM302")

    def check(self, ctx: LintContext) -> Iterable[Diagnostic]:
        for element in ctx.iter(*_SOURCE_READERS):
            if _ordered_source(element) is None:
                continue
            raw = element.get("distribution")
            distribution = SourceDistribution.from_declaration(raw)
            unique = attribute_is_true(element.get("unique"))
            # DM301 owns an omitted default. DM105 owns invalid syntax. Uniqueness still forces a full pool.
            needs_pool = distribution.needs_whole_pool(unique) if distribution is not None else unique
            if needs_pool:
                yield ctx.diag(
                    type(self),
                    element,
                    evidence=f"distribution='{raw or SourceDistribution.RANDOM.value}', unique={unique}",
                )


class UnseededRunNotReproducible(Rule):
    definition = authoring_rule_definition("DM303")

    def check(self, ctx: LintContext) -> Iterable[Diagnostic]:
        # Reported once, by the entry that owns the run's seed; a step cannot supply one.
        if ctx.run_root is ctx.root and ctx.root.get("rngSeed") is None:
            yield ctx.diag(type(self), ctx.root)


class SeedForcesSingleProcess(Rule):
    definition = authoring_rule_definition("DM304")

    def check(self, ctx: LintContext) -> Iterable[Diagnostic]:
        if ctx.run_root.get("rngSeed") is None:
            return
        for element in ctx.iter():
            num_process = element.get("numProcess")
            if (num_process is not None and num_process.isdigit() and int(num_process) > 1) or attribute_is_true(
                element.get("multiprocessing")
            ):
                yield ctx.diag(
                    type(self),
                    element,
                    evidence=f"numProcess={num_process}, multiprocessing={element.get('multiprocessing')}",
                )


class SmallPageSize(Rule):
    definition = authoring_rule_definition("DM305")

    def check(self, ctx: LintContext) -> Iterable[Diagnostic]:
        for element in ctx.iter(*GENERATE_TAGS):
            page_size = element.get("pageSize")
            if page_size is not None and page_size.isdigit() and int(page_size) < 100:
                yield ctx.diag(
                    type(self),
                    element,
                    evidence=f"pageSize={page_size}",
                )


class UpsertCoercesZeroCount(Rule):
    definition = authoring_rule_definition("DM307")

    def check(self, ctx: LintContext) -> Iterable[Diagnostic]:
        for element in ctx.iter(*GENERATE_TAGS):
            target = element.get("target") or ""
            if element.get("count") == "0" and ".upsert" in target:
                yield ctx.diag(
                    type(self),
                    element,
                    evidence=f'count="0", target="{target}"',
                )


class PreferNativeNumericRange(Rule):
    definition = authoring_rule_definition("DM310")

    def check(self, ctx: LintContext) -> Iterable[Diagnostic]:
        for element in ctx.iter(*KEY_TAGS, EL_NESTED_KEY):  # a <variable> has no type= range to move to
            generator = element.get("generator") or ""
            if generator.startswith("IntegerGenerator(") and any(bound in generator for bound in (ATTR_MIN, ATTR_MAX)):
                yield ctx.diag(
                    type(self),
                    element,
                    evidence=f'generator="{generator}"',
                )


class PreferNativeStringLength(Rule):
    definition = authoring_rule_definition("DM311")

    def check(self, ctx: LintContext) -> Iterable[Diagnostic]:
        for element in ctx.iter(*KEY_TAGS, EL_NESTED_KEY):
            generator = element.get("generator") or ""
            if generator.startswith("StringGenerator("):
                yield ctx.diag(
                    type(self),
                    element,
                    evidence=f'generator="{generator}"',
                )


class InterpolationInScript(Rule):
    definition = authoring_rule_definition("DM314")

    def check(self, ctx: LintContext) -> Iterable[Diagnostic]:
        for element in ctx.iter():
            for attr in _SCRIPT_ATTRS:
                value = element.get(attr)
                token_match = _INTERP_TOKEN.search(value) if value else None
                if token_match:
                    token = token_match.group()
                    # Agents import modules that scripts already have; the text is static, so Build may show it.
                    imports = token == IMPORT_NAME
                    yield ctx.diag(
                        type(self),
                        element,
                        evidence=f"{attr} contains interpolation token {token}",
                        fix_context=SCRIPT_IMPORT_FIX if imports else f"Use {token.strip('_')}.field in {attr}=.",
                        names_only=imports,
                    )


class LegacyLanguageWrapper(Rule):
    """Flag wrapper-shaped expressions without logging expression values."""

    definition = authoring_rule_definition("DM321")
    _wrapper = re.compile(r"^\s*\{\{?\s*(?:js|javascript|ftl|freemarker)\s*:", re.IGNORECASE)
    _attributes = ("script", "condition", "where", "selector", "iterationSelector")

    def check(self, ctx: LintContext) -> Iterable[Diagnostic]:
        for element in ctx.iter():
            for attribute in self._attributes:
                value = element.get(attribute)
                if value and self._wrapper.match(value):
                    yield ctx.diag(type(self), element, attribute=attribute)


class IncrementCountsPerParentInNestedGenerate(Rule):
    definition = authoring_rule_definition("DM315")

    # bare literal forms only — IncrementGenerator(start=...) etc. is a deliberate choice
    _INCREMENT_FORMS = ("IncrementGenerator", "IncrementGenerator()")

    def check(self, ctx: LintContext) -> Iterable[Diagnostic]:
        for element in ctx.iter(*KEY_TAGS):
            generator = (element.get("generator") or "").strip()
            if generator not in self._INCREMENT_FORMS:
                continue
            # Structural fact: the key's nearest enclosing scope is a generate/iterate
            # (keys inside <nestedKey> are per-record lists, not per-parent id sequences)
            # that itself sits inside another generate/iterate. <condition>/<if> wrappers
            # are not scopes and pass through.
            scopes = [
                anc
                for anc in element.iterancestors()
                if isinstance(anc.tag, str) and anc.tag in (*GENERATE_TAGS, EL_NESTED_KEY)
            ]
            if scopes and scopes[0].tag in GENERATE_TAGS and any(anc.tag in GENERATE_TAGS for anc in scopes[1:]):
                yield ctx.diag(
                    type(self),
                    element,
                    evidence=f"field '{element.get('name')}' is inside nested <generate>",
                    fix_context='Example: script="parent.customer_id * 100 + this.line_no".',
                )


class NestedFiniteSequenceExhaustion(Rule):
    definition = authoring_rule_definition("DM317")

    def check(self, ctx: LintContext) -> Iterable[Diagnostic]:
        for analysis in _nested_sequence_analyses(ctx):
            if analysis.demand is None or analysis.capacity >= analysis.demand:
                continue
            yield ctx.diag(
                type(self),
                analysis.element,
                evidence=f"distribution='{analysis.distribution.value}', capacity={analysis.capacity}, "
                f"demand={analysis.demand}",
            )


class NestedFiniteSequenceCardinalityUnknown(Rule):
    definition = authoring_rule_definition("DM318")

    def check(self, ctx: LintContext) -> Iterable[Diagnostic]:
        for analysis in _nested_sequence_analyses(ctx):
            if analysis.demand is not None:
                continue
            yield ctx.diag(
                type(self),
                analysis.element,
                evidence=f"distribution='{analysis.distribution.value}', capacity={analysis.capacity}; "
                f"unknown because {analysis.unknown_reason}",
            )


class SeededScriptIteratesSet(Rule):
    definition = authoring_rule_definition("DM319")

    def check(self, ctx: LintContext) -> Iterable[Diagnostic]:
        if ctx.run_root.get("rngSeed") is None:
            return
        for element in ctx.iter():
            for attr in _SCRIPT_ATTRS:
                value = element.get(attr)
                if value is not None and iterates_a_set(value):
                    yield ctx.diag(type(self), element, evidence=f"{attr} reads a set in an order-dependent way")


class IncludedStepSetsOwnSeed(Rule):
    definition = authoring_rule_definition("DM320")

    def check(self, ctx: LintContext) -> Iterable[Diagnostic]:
        if ctx.run_root is not ctx.root and ctx.root.get("rngSeed") is not None:
            yield ctx.diag(type(self), ctx.root, evidence=f'rngSeed="{ctx.root.get("rngSeed")}" on an included step')


def _memstore_rows(ctx: LintContext, consumer: etree._Element) -> int | None:
    """Rows that top-level producers with literal counts write to the memstore entity the consumer reads;
    None when a producer is nested, reads a source (it can stop below its count) or is counted by a script,
    or none exists. The consumer reads sourceEntity, then type, then name; a producer writes the entity of
    resolve_memstore_entity."""
    entity = resolve_source_entity(consumer.get("sourceEntity"), consumer.get("type"), consumer.get("name"))
    rows = 0
    found = False
    for root in ctx.project or (ctx.root,):
        for producer in root.iter(*GENERATE_TAGS):
            if producer is consumer:
                # A producer after the consumer in its own file has not run yet. Limitation: a producer in another
                # file of the project counts wherever its include sits.
                break
            targets = parse_consumer(producer.get("target"))
            if resolve_memstore_target(targets, ctx.declared_memstores.__contains__) != consumer.get("source"):
                continue
            if resolve_memstore_entity(producer.get("targetEntity"), producer.get("name", "")) != entity:
                continue
            count = producer.get("count") or ""
            if producer not in root or producer.get("source") is not None or re.fullmatch("[0-9]+", count) is None:
                return None
            rows += int(count)
            found = True
    return rows if found else None


def _within_memstore_rows(ctx: LintContext, consumer: etree._Element, count: int) -> bool:
    rows = _memstore_rows(ctx, consumer)
    return rows is not None and count <= rows


class CountWithSourceCapsSilently(Rule):
    definition = authoring_rule_definition("DM316")

    def check(self, ctx: LintContext) -> Iterable[Diagnostic]:
        for element in ctx.iter(*GENERATE_TAGS):
            count = element.get("count")
            # DM105 reports invalid syntax. Keep the hint unless the declaration rules out exhaustion.
            can_exhaust = declared_source_can_exhaust(
                element.get("distribution"),
                cyclic=attribute_is_true(element.get("cyclic")),
                weight_column=element.get("weightColumn"),
            )
            if (
                element.get("source") is not None
                and count is not None
                and count.isdigit()  # {script} counts are unknowable here
                and can_exhaust is not False
                and not _within_memstore_rows(ctx, element, int(count))
            ):
                yield ctx.diag(
                    type(self),
                    element,
                    evidence=f'count="{count}", source="{element.get("source")}"',
                )


RULES: tuple[type[Rule], ...] = (
    DistributionDefaultsToRandom,
    NonOrderedLoadsWholeSource,
    UnseededRunNotReproducible,
    SeedForcesSingleProcess,
    SmallPageSize,
    UpsertCoercesZeroCount,
    PreferNativeNumericRange,
    PreferNativeStringLength,
    InterpolationInScript,
    LegacyLanguageWrapper,
    IncrementCountsPerParentInNestedGenerate,
    NestedFiniteSequenceExhaustion,
    NestedFiniteSequenceCardinalityUnknown,
    CountWithSourceCapsSilently,
    SeededScriptIteratesSet,
    IncludedStepSetsOwnSeed,
)
