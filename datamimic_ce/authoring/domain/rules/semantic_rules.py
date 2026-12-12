# DATAMIMIC
# Copyright (c) 2023-2025 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License.
# See LICENSE file for the full text of the license.
# For questions and support, contact: info@rapiddweller.com

"""Render DSL constraint failures as ordered DM2xx diagnostics.

The DSL evaluates model facts. Authoring owns rule IDs, grouping, evidence
and safe remediation hints. Project-dependent checks use the lint context.
"""

from collections.abc import Iterable, Iterator
from typing import ClassVar

from lxml import etree

from datamimic_ce.authoring.domain.rule_catalog import authoring_rule_definition
from datamimic_ce.authoring.domain.rules.base import LintContext, Rule
from datamimic_ce.authoring.domain.xml_diagnostics import Diagnostic
from datamimic_ce.engine.dsl.api import (
    ATTR_SOURCE,
    EL_NESTED_KEY,
    EL_VARIABLE,
    ConstraintKind,
    ConstraintViolation,
    attribute_is_true,
    check_is_digit_or_script,
)
from datamimic_ce.engine.dsl.vocabulary.constants.element_constants import DATABASE_TAGS, GENERATE_TAGS


def _failures(ctx: LintContext, *kinds: ConstraintKind) -> Iterator[tuple[etree._Element, ConstraintViolation]]:
    for element, failures in ctx.constraint_failures:
        for failure in failures:
            if failure.kind in kinds:
                yield element, failure


class _ModelRule(Rule):
    kind: ClassVar[ConstraintKind]

    def check(self, ctx: LintContext) -> Iterable[Diagnostic]:
        for element, failure in _failures(ctx, self.kind):
            yield ctx.diag(
                type(self),
                element,
                evidence=f"runtime model check returned: {failure.message}",
                severity=self.definition.severity_for(advisory=failure.lint_only),
            )


class CountBoundsConflict(_ModelRule):
    definition = authoring_rule_definition("DM201")
    kind = ConstraintKind.COUNT_BOUNDS


class CountRequired(_ModelRule):
    definition = authoring_rule_definition("DM202")
    kind = ConstraintKind.COUNT_REQUIRED


class GenerationModeConflict(Rule):
    definition = authoring_rule_definition("DM203")

    def check(self, ctx: LintContext) -> Iterable[Diagnostic]:
        for element, failures in ctx.constraint_failures:
            weights = None
            for failure in failures:
                severity = self.definition.severity_for(advisory=failure.lint_only)
                if failure.kind is ConstraintKind.MUTUALLY_EXCLUSIVE:
                    yield ctx.diag(
                        type(self),
                        element,
                        evidence=f"<{str(element.tag)}> sets modes {', '.join(failure.present)}",
                        severity=severity,
                    )
                elif failure.kind is ConstraintKind.REQUIRED_ONE_OF:
                    options = ", ".join(f"{attr}=" for attr in failure.required)
                    yield ctx.diag(
                        type(self),
                        element,
                        evidence=f"<{str(element.tag)}> has no value source",
                        fix_context=f"Available modes: {options}.",
                        severity=severity,
                    )
                elif failure.kind is ConstraintKind.WEIGHTS:
                    weights = failure
            if weights is not None:
                yield ctx.diag(
                    type(self),
                    element,
                    evidence=f"runtime model check returned: {weights.message}",
                    fix_context="For weighted literals, add values=.",
                )


class UniqueConstraints(Rule):
    definition = authoring_rule_definition("DM204")

    def check(self, ctx: LintContext) -> Iterable[Diagnostic]:
        # Preserve one finding per element, using the first failed unique constraint.
        for element, failures in ctx.constraint_failures:
            for failure in failures:
                if failure.kind is ConstraintKind.UNIQUE:
                    yield ctx.diag(type(self), element, evidence=f"runtime model check returned: {failure.message}")
                    break


class SourceModeConflict(_ModelRule):
    definition = authoring_rule_definition("DM205")
    kind = ConstraintKind.MUTUALLY_EXCLUSIVE_WHEN


class CountDigitsOrScript(Rule):
    definition = authoring_rule_definition("DM212")

    def check(self, ctx: LintContext) -> Iterable[Diagnostic]:
        for element in ctx.iter(*GENERATE_TAGS, EL_NESTED_KEY):
            count = element.get("count")
            if count is None:
                continue
            try:
                check_is_digit_or_script(count)
            except ValueError as err:
                yield ctx.diag(
                    type(self),
                    element,
                    evidence=f"count='{count}', runtime parser returned: {err}",
                )


class NestedKeyCyclicNeedsCount(Rule):
    definition = authoring_rule_definition("DM213")

    def check(self, ctx: LintContext) -> Iterable[Diagnostic]:
        for element in ctx.iter(EL_NESTED_KEY):
            cyclic = element.get("cyclic")
            has_count = any(element.get(a) is not None for a in ("count", "minCount", "maxCount"))
            if attribute_is_true(cyclic) and not has_count:
                yield ctx.diag(
                    type(self),
                    element,
                    evidence='cyclic="True" without count/minCount/maxCount',
                    fix_context="A cyclic generate is different: it can fall back to source length.",
                )


_RequiresGroupKey = tuple[tuple[str, ...], bool, str | None]


def _source_companion_diag(
    rule: type[Rule],
    ctx: LintContext,
    element: etree._Element,
    key: _RequiresGroupKey,
    attrs: list[str],
) -> Diagnostic:
    needs, lint_only, declared_message = key
    present = ", ".join(sorted(attrs))
    severity = rule.definition.severity_for(advisory=lint_only)
    if declared_message is not None:
        # A declared fact message is static text with names only, so Build may show it.
        return ctx.diag(
            rule,
            element,
            evidence=f"{declared_message}; present: {present}",
            fix_context=f"{declared_message}. Required: {' or '.join(f'{need}=' for need in needs)}.",
            severity=severity,
            names_only=True,
        )
    if needs == (ATTR_SOURCE,):
        return ctx.diag(
            rule,
            element,
            evidence=f"{present} is present without source=",
            severity=severity,
        )
    needed = " or ".join(f"{need}=" for need in needs)
    return ctx.diag(
        rule,
        element,
        evidence=f"{present} is present without {needed}",
        fix_context=f"Required: {needed}.",
        severity=severity,
        names_only=True,
    )


class SourceCompanionsWithoutSource(Rule):
    definition = authoring_rule_definition("DM214")

    def check(self, ctx: LintContext) -> Iterable[Diagnostic]:
        for element, failures in ctx.constraint_failures:
            groups: dict[_RequiresGroupKey, list[str]] = {}
            for failure in failures:
                if failure.kind is ConstraintKind.REQUIRES:
                    assert failure.attribute is not None
                    key = (failure.required, failure.lint_only, failure.declared_message)
                    groups.setdefault(key, []).append(failure.attribute)
            for key in sorted(groups, key=lambda k: (k[0], k[1], k[2] or "")):
                yield _source_companion_diag(type(self), ctx, element, key, groups[key])


class NestedKeyNeedsType(Rule):
    definition = authoring_rule_definition("DM216")

    def check(self, ctx: LintContext) -> Iterable[Diagnostic]:
        for element in ctx.iter(EL_NESTED_KEY):
            has_children = any(isinstance(child.tag, str) and child.tag != "comment" for child in element)
            drives_data = any(element.get(a) is not None for a in ("type", "source", "script"))
            if has_children and not drives_data:
                # Engine falls into template-enrichment mode -> KeyError unless the record
                # already carries a field of this name (rare, from a scripted source template).
                yield ctx.diag(
                    type(self),
                    element,
                    evidence="nestedKey has children but no type/source/script",
                )


class SelectorWithoutCountNeedsDbSource(Rule):
    """selector= without count=/minCount=/maxCount= only resolves against a DatabaseClient
    (MongoDB, relational DB) — mirrors generate_task.py:87-90, variable_task.py:105.
    Deliberately excludes <nestedKey>: it resolves its length from count/minCount/maxCount and
    falls back to the loaded value's length otherwise (nested_key_task.py:
    _determine_nestedkey_length), never routing through the DatabaseClient-only check."""

    definition = authoring_rule_definition("DM211")

    def check(self, ctx: LintContext) -> Iterable[Diagnostic]:
        # A step reads the clients of the entry: they are declared there, never in the step.
        db_ids = {
            el.get("id") for root in (ctx.root, *ctx.project[:1]) for el in root.iter(*DATABASE_TAGS) if el.get("id")
        }
        for element in ctx.iter(*GENERATE_TAGS, EL_VARIABLE):
            if element.get("selector") is None:
                continue
            if any(element.get(a) is not None for a in ("count", "minCount", "maxCount")):
                continue
            source = element.get("source")
            if source is not None and source in db_ids:
                continue  # resolves to a declared <database>/<mongodb> client — valid
            yield ctx.diag(
                type(self),
                element,
                evidence=f"selector is unbounded and source='{source}' is not a declared DB client",
            )


class AllOrNoneGroup(Rule):
    definition = authoring_rule_definition("DM217")

    def check(self, ctx: LintContext) -> Iterable[Diagnostic]:
        for element, failure in _failures(ctx, ConstraintKind.ALL_OR_NONE):
            present, missing = list(failure.present), list(failure.required)
            message = failure.declared_message or (
                f"<{str(element.tag)}> sets {', '.join(present)} but not {', '.join(missing)} — "
                "these attributes only work as a complete group."
            )
            yield ctx.diag(
                type(self),
                element,
                evidence=f"{message} Present={present}; missing={missing}",
                fix_context=f"Missing: {', '.join(f'{attr}=' for attr in missing)}.",
                severity=self.definition.severity_for(advisory=failure.lint_only),
            )


class ForbiddenCompanions(Rule):
    definition = authoring_rule_definition("DM218")

    def check(self, ctx: LintContext) -> Iterable[Diagnostic]:
        for element, failure in _failures(ctx, ConstraintKind.UNSUPPORTED, ConstraintKind.FORBIDS):
            attr = failure.attribute
            severity = self.definition.severity_for(advisory=failure.lint_only)
            if failure.kind is ConstraintKind.UNSUPPORTED:
                yield ctx.diag(
                    type(self),
                    element,
                    evidence=f"{failure.message} Present unsupported attribute: {attr}",
                    fix_context=f"{failure.message} Remove {attr}=.",
                    severity=severity,
                    names_only=True,
                )
                continue
            present = ", ".join(failure.present)
            message = failure.declared_message or f"<{str(element.tag)}> {attr}= cannot be combined with: {present}."
            prefix = f"{failure.declared_message}. " if failure.declared_message else ""
            yield ctx.diag(
                type(self),
                element,
                evidence=f"{message} Present forbidden attributes: {present}",
                fix_context=f"{prefix}Remove {', '.join(f'{a}=' for a in failure.present)} or {attr}=.",
                severity=severity,
                names_only=True,
            )


class _ValueRule(Rule):
    kind: ClassVar[ConstraintKind]

    def check(self, ctx: LintContext) -> Iterable[Diagnostic]:
        for element, failure in _failures(ctx, self.kind):
            assert failure.attribute is not None
            value = element.get(failure.attribute)
            yield ctx.diag(
                type(self),
                element,
                evidence=f"{failure.message} Actual {failure.attribute}='{value}'",
                fix_context=f"Allowed values: {', '.join(failure.options)}.",
                severity=self.definition.severity_for(advisory=failure.lint_only),
            )


class DeclaredValidValues(_ValueRule):
    definition = authoring_rule_definition("DM219")
    kind = ConstraintKind.VALID_VALUES


class AllowedValuesWhenConstraint(_ValueRule):
    definition = authoring_rule_definition("DM220")
    kind = ConstraintKind.ALLOWED_WHEN


class ConditionalDeclaredConstraints(_ModelRule):
    definition = authoring_rule_definition("DM221")
    kind = ConstraintKind.VALUE_CONDITION


RULES: tuple[type[Rule], ...] = (
    CountBoundsConflict,
    CountRequired,
    GenerationModeConflict,
    UniqueConstraints,
    SourceModeConflict,
    CountDigitsOrScript,
    NestedKeyCyclicNeedsCount,
    SourceCompanionsWithoutSource,
    NestedKeyNeedsType,
    SelectorWithoutCountNeedsDbSource,
    AllOrNoneGroup,
    ForbiddenCompanions,
    DeclaredValidValues,
    AllowedValuesWhenConstraint,
    ConditionalDeclaredConstraints,
)
