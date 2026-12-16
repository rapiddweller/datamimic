# DATAMIMIC
# Copyright (c) 2023-2025 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License.
# See LICENSE file for the full text of the license.
# For questions and support, contact: info@rapiddweller.com

from abc import abstractmethod
from collections.abc import Iterable, Iterator, Sequence
from enum import Enum
from random import Random

from datamimic_ce.domains.api import BaseLiteralGenerator, StringGenerator
from datamimic_ce.engine.dsl.api import (
    EL_ELEMENT,
    EL_KEY,
    EL_VARIABLE,
    InvalidWeights,
    KeyStatement,
    ScalarStatement,
    ValueKind,
    VariableStatement,
    WeightCountMismatch,
    scalar_declaration,
)
from datamimic_ce.engine.dsl.vocabulary.source_capabilities import (
    SourceFileFormat,
    source_file_format_for,
)
from datamimic_ce.engine.io.api import DataSourcePagination, VariableSourceRequest, read_values, unique_value_iter
from datamimic_ce.engine.runtime.contexts.context import Context, SetupContext
from datamimic_ce.engine.runtime.contexts.geniter_context import GenIterContext
from datamimic_ce.engine.runtime.scripting.evaluation import interpolate_variables, is_unresolved_lookup
from datamimic_ce.engine.runtime.tasks.base.task import Task
from datamimic_ce.engine.runtime.tasks.values.construction.converters import create_converter_list
from datamimic_ce.engine.runtime.tasks.values.construction.factory import (
    GeneratorUtil,
    generate_random_value_based_on_type,
    generator_class_name,
)
from datamimic_ce.engine.runtime.tasks.values.construction.sequence_table import SequenceTableGenerator
from datamimic_ce.engine.runtime.tasks.values.scalar.conversion import convert_scalar
from datamimic_ce.errors import (
    DescriptorLocation,
    IssueCode,
    OperationError,
    UserErrorBase,
    is_user_error,
    located_source_read,
    task_config_error,
)

XML_TEXT = "#text"


class KeyVariableTask(Task):
    _values: Sequence[object] | None

    class Mode(Enum):
        """Execution states that depend on live resources or row context."""

        GENERATOR = "generator"
        LAZY_GENERATOR = "lazy_generator"
        ENTITY_BUILDER = "entity_builder"

    def __init__(
        self,
        ctx: SetupContext,
        statement: ScalarStatement,
        pagination: DataSourcePagination | None = None,
    ):
        if isinstance(statement, KeyStatement):
            self._element_tag = EL_KEY
        elif isinstance(statement, VariableStatement):
            self._element_tag = EL_VARIABLE
        else:
            self._element_tag = EL_ELEMENT
        self._statement = statement
        self._generator: BaseLiteralGenerator | None = None
        self._weighted_values: Iterator[object] | None = None
        # generator= with its argument attributes folded into the call; every construction path reads it.
        self._generator_expression: str | None = None
        self._pagination = pagination
        self._declaration = scalar_declaration(statement)
        self._converter_list = create_converter_list(ctx, self._declaration.converter)

        origin = self._declaration.origin
        if origin is None:
            raise task_config_error(
                code=IssueCode.TASK_GENERATION_MODE_UNKNOWN, element_tag=self._element_tag, name=statement.name
            )
        self._mode: ValueKind | KeyVariableTask.Mode
        self._mode, self._expression = origin
        # Lazily-built distinct-value iterator for unique="true" (sampling without replacement).
        self._unique_iter: Iterator[object] | None = None

    def _prepare_scalar(self, ctx: SetupContext) -> None:
        if self._mode is ValueKind.VALUES:
            self._prepare_values(self._expression)
        elif self._mode is ValueKind.GENERATOR:
            # A literal <key generator="..."> is bound to <setup rngSeed> inside create_generator
            # (a seeded rng is injected), so it replays deterministically; the single-process policy
            # keeps that reproducible across machines. Without a seed it stays wall-clock random.
            # Outside the try below: a refused argument attribute must not wait for the lazy retry.
            expression = self._generator_call(ctx, self._expression)
            self._generator_expression = expression
            # Try to init generator with or without args.
            try:
                self._generator = GeneratorUtil(ctx).create_generator(
                    expression,
                    self._statement,
                    self._pagination,
                    # full_name alone collides when same-named keys sit in different <condition>
                    # branches with different generators - include the generator expression.
                    key=f"{self._statement.full_name}|{self._generator_expression}",
                )
                self._mode = self.Mode.GENERATOR
            # Two cases wait for the first execution, where the row context binds them or the database may
            # answer again; every other init failure (bad argument, syntax, unknown class) surfaces now with
            # its own typed error:
            # - a name that exists per row (generator="IntegerGenerator(max=this.n)" or max=this['n']) cannot
            #   resolve against the setup context; a lookup that fails inside the constructor is not that;
            # - SequenceTableGenerator reserves its block while it is built for a page, and a database failure
            #   there (OperationError) is retried once on the first row.
            except UserErrorBase as error:
                if not (
                    is_unresolved_lookup(error)
                    or (
                        isinstance(error, OperationError)
                        and generator_class_name(expression) == SequenceTableGenerator.__name__
                    )
                ):
                    raise
                self._mode = self.Mode.LAZY_GENERATOR
        elif self._mode is ValueKind.WEIGHTED_SOURCE:
            source = self._expression
            if self._statement.unique:
                # <key source> is a weighted csv (with replacement); unique source pools
                # are a <variable source unique> feature.
                raise ValueError(
                    f"'unique' is not supported on a <{self._element_tag}> 'source'; "
                    f"use a <variable source ... unique=\"true\"> or inline 'values'"
                )
            if source_file_format_for(self._element_tag, source) is not SourceFileFormat.WEIGHTED_CSV:
                raise task_config_error(
                    code=IssueCode.TASK_WEIGHTED_SOURCE_INVALID,
                    element_label=f"<{self._element_tag}> '{self._statement.name}'",
                )
            separator = self._statement.separator or ctx.default_separator
            seeded = ctx.derive_seeded_rng()
            with located_source_read(self._element_tag, line=self._statement.source_line, source=source):
                values = read_values(
                    ctx.sources,
                    VariableSourceRequest(
                        source=source,
                        descriptor_dir=ctx.descriptor_dir,
                        separator=separator,
                        source_entity=None,
                        source_type=None,
                        name=self._statement.name or self._element_tag,
                        materialize_full_pool=False,
                        cyclic=False,
                        rng=seeded if seeded is not None else Random(),
                    ),
                    None,
                )
            assert values is not None
            self._weighted_values = iter(values)
        elif self._mode is ValueKind.RANGE:
            range_gen = self._expression
            self._generator = GeneratorUtil(ctx).create_generator(
                # see above: disambiguate same-named keys across <condition> branches
                range_gen,
                self._statement,
                self._pagination,
                key=f"{self._statement.full_name}|{range_gen}",
            )
            self._mode = self.Mode.GENERATOR

    def _prepare_values(self, expression: str) -> None:
        stmt = self._statement
        try:
            self._values, self._weights = self._declaration.choices()
        except WeightCountMismatch as mismatch:
            raise task_config_error(
                code=IssueCode.TASK_KEY_WEIGHTS_LENGTH,
                element_tag=self._element_tag,
                name=stmt.name,
                weight_count=mismatch.weight_count,
                value_count=mismatch.value_count,
                location=DescriptorLocation(self._element_tag, attribute="weights", line=stmt.source_line),
            ) from None
        except InvalidWeights:
            raise task_config_error(
                code=IssueCode.TASK_KEY_WEIGHTS_NOT_NUMERIC,
                element_tag=self._element_tag,
                name=stmt.name,
                location=DescriptorLocation(self._element_tag, attribute="weights", line=stmt.source_line),
            ) from None
        except (SyntaxError, ValueError):
            raise task_config_error(
                code=IssueCode.TASK_VALUES_INVALID,
                element_tag=self._element_tag,
                name=stmt.name,
                values=expression,
                location=DescriptorLocation(self._element_tag, attribute="values", line=stmt.source_line),
            ) from None

    def _generator_call(self, ctx: SetupContext, generator: str) -> str:
        """``<key generator="IntegerGenerator" min="1" max="9"/>`` -> ``IntegerGenerator(min=1, max=9)``: the
        attribute form is the call form, so both give the same data for one seed. <variable> and <element> too."""
        stmt = self._statement
        arguments = self._declaration.generator_attributes()
        if not arguments:
            return generator
        util = GeneratorUtil(ctx)
        return util.attribute_call(generator, arguments, self._element_tag, stmt.name)

    @abstractmethod
    def execute(self, ctx: Context) -> None:
        pass

    @property
    @abstractmethod
    def statement(self) -> ScalarStatement:
        return self._statement

    def _generate_value(self, ctx: Context):
        """
        Generate data based on generation mode
        :param ctx:
        """
        if self._mode is ValueKind.SCRIPT:
            # Name the statement and its product without echoing the expression: it can hold a resolved secret.
            product = ctx.scope_name if isinstance(ctx, GenIterContext) else None
            label = f"<{self._element_tag}> {self._statement.name}"
            if product:
                label = f"{label} in product {product}"
            try:
                value = ctx.evaluate_python_expression(self._expression, diagnostic_expression=f"script of {label}")
            except Exception as e:
                if self._statement.default_value is not None:
                    value = (
                        None
                        if self._statement.default_value == repr(None)
                        else ctx.evaluate_python_expression(
                            self._statement.default_value, diagnostic_expression=f"default of {label}"
                        )
                    )
                else:
                    if is_user_error(e):
                        if isinstance(e, UserErrorBase):
                            e.locate_if_missing(
                                DescriptorLocation(
                                    self._element_tag, attribute="script", line=self._statement.source_line
                                )
                            )
                        raise
                    raise task_config_error(
                        code=IssueCode.TASK_SCRIPT_ERROR,
                        element_label=f"<{self._element_tag}> '{self._statement.name}'",
                        error=type(e).__name__,
                        location=DescriptorLocation(
                            self._element_tag, attribute="script", line=self._statement.source_line
                        ),
                    ) from e
            # Throw error if <key> evaluated script get not simple data type
            if (
                self._element_tag == EL_KEY
                and isinstance(value, Iterable)
                and not isinstance(value, str)
                and not (isinstance(value, dict) and XML_TEXT in value)
            ):
                raise task_config_error(
                    code=IssueCode.TASK_KEY_SCRIPT_INVALID_TYPE,
                    name=self._statement.name,
                    value_type=type(value).__name__,
                    location=DescriptorLocation(self._element_tag, attribute="script"),
                )
        elif self._mode is ValueKind.CONSTANT:
            value = self._expression
        elif self._mode is ValueKind.STRING:
            prefix, suffix = ctx.root.variable_delimiters(self.statement)
            value = interpolate_variables(ctx, self._expression, prefix, suffix)
        elif self._mode is ValueKind.VALUES:
            # None if no values; unique = distinct per row (no replacement); weighted pick
            # when 'weights' given; otherwise a uniform random pick.
            if self._values is None:
                value = None
            elif self._statement.unique:
                value = self._next_unique_value(ctx)
            elif self._weights:
                value = ctx.rng.choices(self._values, weights=self._weights, k=1)[0]
            else:
                value = ctx.rng.choice(self._values)
        elif self._mode is ValueKind.WEIGHTED_SOURCE:
            assert self._weighted_values is not None
            value = next(self._weighted_values)
        elif self._mode == self.Mode.LAZY_GENERATOR:
            # Try to init generator again in first task execution
            self._generator = (
                GeneratorUtil(ctx).create_generator(
                    self._generator_expression,
                    self.statement,
                    self._pagination,
                    key=f"{self._statement.full_name}|{self._generator_expression}",
                )
                if self._generator_expression is not None
                else None
            )
            # Switch mode to GENERATE_MODE for next task execution
            self._mode = self.Mode.GENERATOR
            value = self._generator.generate() if self._generator is not None else None
        elif self._mode == self.Mode.GENERATOR:
            if self._generator_expression is not None and self._generator is None:
                self._generator = GeneratorUtil(ctx).create_generator(
                    self._generator_expression,
                    self.statement,
                    self._pagination,
                    key=f"{self._statement.full_name}|{self._generator_expression}",
                )
            if self._generator is None:
                value = None
            elif self._statement.unique:
                value = self._next_unique_generator_value(ctx)
            else:
                value = self._generator.generate()
            # Convert numpy.bool_ to bool for being compatible with consumer (db,...)
            if any(
                candidate.__module__ == "numpy" and candidate.__qualname__ in ("bool", "bool_")
                for candidate in type(value).__mro__
            ):
                value = bool(value)
        elif self._mode is ValueKind.PATTERN:
            # A host-provided statement can change its pattern between construction and the row.
            pattern = self._statement.pattern
            if pattern is None:
                raise task_config_error(
                    code=IssueCode.TASK_PATTERN_MISSING, element_tag=self._element_tag, name=self._statement.name
                )
            value = StringGenerator.rnd_str_from_regex(pattern, rng=ctx.rng)
        elif self._mode is ValueKind.RANDOM:
            value = generate_random_value_based_on_type(self._expression, rng=ctx.rng)
        else:
            raise task_config_error(
                code=IssueCode.TASK_GENERATION_MODE_UNKNOWN, element_tag=self._element_tag, name=self._statement.name
            )

        return value

    def _convert_generated_value(self, value: object) -> object:
        return convert_scalar(value, self._declaration, self._converter_list, self._element_tag, self._statement.name)

    def _next_unique_value(self, ctx: Context) -> object:
        """Emit a distinct value per call (sampling 'values' without replacement,
        seeded via ctx.rng). The generation invocation owns the cursor across tasks/pages;
        statement identity separates same-named keys in different conditional branches."""
        if self._unique_iter is None:
            key = ("unique-values", self._statement)
            cursors = ctx.unique_cursors if isinstance(ctx, GenIterContext) else {}
            self._unique_iter = cursors.get(key)
            if self._unique_iter is None:
                values = self._values
                if values is None:
                    raise TypeError("cannot sample unique values from None")
                self._unique_iter = unique_value_iter(values, ctx.rng)
                cursors[key] = self._unique_iter
        try:
            return next(self._unique_iter)
        except StopIteration as exhausted:
            raise task_config_error(
                code=IssueCode.TASK_KEY_UNIQUE_EXHAUSTED,
                element_tag=self._element_tag,
                name=self._statement.name,
                distinct_count=exhausted.value,
                location=DescriptorLocation(self._element_tag, attribute="unique", line=self._statement.source_line),
                shown_in_build=True,
            ) from None

    def _next_unique_generator_value(self, ctx: Context) -> object:
        """Call the generator repeatedly until a value not yet seen by this generation invocation
        is produced. The invocation owns the seen-set across tasks/pages; statement identity
        separates same-named keys in different conditional branches. Raises after a bounded
        number of retries."""
        if self._generator is None:
            raise RuntimeError("Generator is not initialised for unique dedup")
        key = ("unique-generator", self._statement)
        cursors = ctx.unique_cursors if isinstance(ctx, GenIterContext) else {}
        stored = cursors.get(key)
        seen: set[object] = stored if isinstance(stored, set) else set()
        cursors[key] = seen
        max_retries = 100
        for _ in range(max_retries):
            value = self._generator.generate()
            if value not in seen:
                seen.add(value)
                return value
        raise task_config_error(
            code=IssueCode.TASK_KEY_UNIQUE_EXHAUSTED,
            element_tag=self._element_tag,
            name=self._statement.name,
            distinct_count=len(seen),
            location=DescriptorLocation(self._element_tag, attribute="unique", line=self._statement.source_line),
            shown_in_build=True,
        )
