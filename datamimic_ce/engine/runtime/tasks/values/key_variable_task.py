# DATAMIMIC
# Copyright (c) 2023-2025 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License.
# See LICENSE file for the full text of the license.
# For questions and support, contact: info@rapiddweller.com

from abc import abstractmethod
from collections.abc import Iterable, Iterator, Mapping, Sequence, Sized
from collections.abc import Set as AbstractSet
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation, localcontext
from enum import Enum
from random import Random
from typing import overload

from datamimic_ce.domains.api import BaseLiteralGenerator, StringGenerator, from_epoch_utc, to_epoch_utc
from datamimic_ce.engine.dsl.api import (
    DATA_TYPE_BINARY,
    DATA_TYPE_BOOL,
    DATA_TYPE_DECIMAL,
    DATA_TYPE_FLOAT,
    DATA_TYPE_INT,
    DATA_TYPE_STRING,
    EL_ELEMENT,
    EL_KEY,
    EL_VARIABLE,
    ElementStatement,
    KeyStatement,
    VariableStatement,
)
from datamimic_ce.engine.dsl.vocabulary.source_capabilities import (
    SourceFileFormat,
    source_file_format_for,
)
from datamimic_ce.engine.dsl.vocabulary.value_literals import (
    WeightCountMismatch,
    parse_literal_values,
    parse_literal_weights,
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
from datamimic_ce.errors import (
    DescriptorLocation,
    IssueCode,
    OperationError,
    UserErrorBase,
    datetime_conversion_error,
    is_user_error,
    located_source_read,
    task_config_error,
)

_MISSING_TEXT = object()
_FALSE_VALUES = ("false", "False", "0", 0, False)
_EPOCH = "epoch"
_EPOCH_MILLIS = "epoch_millis"
_EPOCH_MICROS = "epoch_micros"
_EPOCH_NANOS = "epoch_nanos"


class _LiteralPool(Sequence[object]):
    """Indexable view over a parsed pool; keeps mapping indexing and set iteration behavior."""

    def __init__(self, values: object) -> None:
        self._values = values

    def __len__(self) -> int:
        return len(self._values) if isinstance(self._values, Sized) else 1

    @overload
    def __getitem__(self, index: int) -> object: ...

    @overload
    def __getitem__(self, index: slice) -> Sequence[object]: ...

    def __getitem__(self, index: int | slice) -> object | Sequence[object]:
        if isinstance(self._values, Mapping):
            if isinstance(index, slice):
                raise TypeError("mapping indices must be integers")
            return self._values[index]
        if isinstance(self._values, Sequence):
            return self._values[index]
        raise TypeError(f"'{type(self._values).__name__}' object is not subscriptable")

    def __iter__(self) -> Iterator[object]:
        return iter(self._values) if isinstance(self._values, Iterable) else iter((self._values,))


def _literal_sequence(values: object) -> Sequence[object]:
    """A typed sequence view of a parsed pool, without copying or reinterpreting its elements."""
    if isinstance(values, Sequence):
        return values
    if isinstance(values, Mapping | AbstractSet):
        return _LiteralPool(values)
    return (values,)


class KeyVariableTask(Task):
    _values: Sequence[object] | None

    class Mode(Enum):
        """How a <key>/<variable>/<element> produces its next value; fixed at construction, except that
        LAZY_GENERATOR and LAZY_ITERATOR become GENERATOR and ITERATOR/FULL_LOAD on first execution."""

        SCRIPT = "script"
        CONSTANT = "constant"
        VALUES = "values"
        GENERATOR = "generator"
        LAZY_GENERATOR = "lazy_generator"
        PATTERN = "pattern"
        RANDOM = "random"
        STRING = "string"
        # <variable> only
        ITERATOR = "iterator"
        ENTITY_BUILDER = "entity_builder"
        WEIGHTED_SOURCE = "weighted_source"
        ITERATION_SELECTOR = "iteration_selector"
        FULL_LOAD = "full_load"
        LAZY_ITERATOR = "lazy_iterator"
        STORAGE = "storage"

    def __init__(
        self,
        ctx: SetupContext,
        statement: KeyStatement | VariableStatement | ElementStatement,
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
        self._converter_list = create_converter_list(ctx, statement.converter)

        self._mode: KeyVariableTask.Mode
        # Lazily-built distinct-value iterator for unique="true" (sampling without replacement).
        self._unique_iter: Iterator[object] | None = None
        self._simple_type_set = {
            DATA_TYPE_BINARY,
            DATA_TYPE_STRING,
            DATA_TYPE_INT,
            DATA_TYPE_FLOAT,
            DATA_TYPE_DECIMAL,
            DATA_TYPE_BOOL,
            "NoneType",
        }

    def _determine_generation_mode(self, ctx: SetupContext) -> None:
        if self._statement.script is not None:
            self._mode = self.Mode.SCRIPT
        elif self._statement.constant is not None:
            self._mode = self.Mode.CONSTANT
        elif self._statement.string is not None:
            self._mode = self.Mode.STRING
        elif self._statement.values is not None:
            self._prepare_values(self._statement.values)
            self._mode = self.Mode.VALUES
        elif self._statement.generator is not None:
            # A literal <key generator="..."> is bound to <setup rngSeed> inside create_generator
            # (a seeded rng is injected), so it replays deterministically; the single-process policy
            # keeps that reproducible across machines. Without a seed it stays wall-clock random.
            # Outside the try below: a refused argument attribute must not wait for the lazy retry.
            expression = self._generator_call(ctx, self._statement.generator)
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
        elif self._statement.source is not None:
            source = self._statement.source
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
            self._mode = self.Mode.WEIGHTED_SOURCE
        elif self._statement.pattern is not None:
            self._mode = self.Mode.PATTERN
        elif isinstance(self._statement, KeyStatement) and (range_gen := self._statement.range_generator()) is not None:
            self._generator = GeneratorUtil(ctx).create_generator(
                # see above: disambiguate same-named keys across <condition> branches
                range_gen,
                self._statement,
                self._pagination,
                key=f"{self._statement.full_name}|{range_gen}",
            )
            self._mode = self.Mode.GENERATOR
        # IMPORTANT: always put this condition at the end
        # because this mode should only be active after checking all other ones
        elif self._statement.type is not None:
            self._mode = self.Mode.RANDOM
        else:
            raise task_config_error(
                code=IssueCode.TASK_GENERATION_MODE_UNKNOWN, element_tag=self._element_tag, name=self._statement.name
            )

    def _prepare_values(self, expression: str) -> None:
        stmt = self._statement
        try:
            parsed = parse_literal_values(expression)
        except (SyntaxError, ValueError):
            raise task_config_error(
                code=IssueCode.TASK_VALUES_INVALID,
                element_tag=self._element_tag,
                name=stmt.name,
                values=expression,
                location=DescriptorLocation(self._element_tag, attribute="values", line=stmt.source_line),
            ) from None
        self._values = None if parsed is None else _literal_sequence(parsed)
        weights = stmt.weights
        try:
            self._weights = None if weights is None else parse_literal_weights(weights, parsed)
        except WeightCountMismatch as mismatch:
            raise task_config_error(
                code=IssueCode.TASK_KEY_WEIGHTS_LENGTH,
                element_tag=self._element_tag,
                name=stmt.name,
                weight_count=mismatch.weight_count,
                value_count=mismatch.value_count,
                location=DescriptorLocation(self._element_tag, attribute="weights", line=stmt.source_line),
            ) from None
        except ValueError:
            raise task_config_error(
                code=IssueCode.TASK_KEY_WEIGHTS_NOT_NUMERIC,
                element_tag=self._element_tag,
                name=stmt.name,
                location=DescriptorLocation(self._element_tag, attribute="weights", line=stmt.source_line),
            ) from None

    def _generator_call(self, ctx: SetupContext, generator: str) -> str:
        """``<key generator="IntegerGenerator" min="1" max="9"/>`` -> ``IntegerGenerator(min=1, max=9)``: the
        attribute form is the call form, so both give the same data for one seed. <variable> and <element> too."""
        stmt = self._statement
        arguments = stmt.generator_arguments.written()
        if not arguments:
            return generator
        util = GeneratorUtil(ctx)
        return util.attribute_call(generator, arguments, self._element_tag, stmt.name)

    @abstractmethod
    def execute(self, ctx: Context) -> None:
        pass

    @property
    @abstractmethod
    def statement(self) -> KeyStatement | VariableStatement | ElementStatement:
        return self._statement

    def _generate_value(self, ctx: Context):
        """
        Generate data based on generation mode
        :param ctx:
        """
        if self._mode == self.Mode.SCRIPT:
            # Name the statement and its product without echoing the expression: it can hold a resolved secret.
            product = ctx.scope_name if isinstance(ctx, GenIterContext) else None
            label = f"<{self._element_tag}> {self._statement.name}"
            if product:
                label = f"{label} in product {product}"
            try:
                if self._statement.script is not None:
                    value = ctx.evaluate_python_expression(
                        self._statement.script, diagnostic_expression=f"script of {label}"
                    )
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
                and not (isinstance(value, dict) and value.get("#text", _MISSING_TEXT) is not _MISSING_TEXT)
            ):
                raise task_config_error(
                    code=IssueCode.TASK_KEY_SCRIPT_INVALID_TYPE,
                    name=self._statement.name,
                    value_type=type(value).__name__,
                    location=DescriptorLocation(self._element_tag, attribute="script"),
                )
        elif self._mode == self.Mode.CONSTANT:
            value = self._statement.constant
        elif self._mode == self.Mode.STRING:
            self._prefix = self.statement.variable_prefix or ctx.root.default_variable_prefix
            self._suffix = self.statement.variable_suffix or ctx.root.default_variable_suffix
            value = interpolate_variables(ctx, self.statement.string or "", self._prefix, self._suffix)
        elif self._mode == self.Mode.VALUES:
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
        elif self._mode == self.Mode.WEIGHTED_SOURCE:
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
        elif self._mode == self.Mode.PATTERN:
            if self._statement.pattern is None:
                raise task_config_error(
                    code=IssueCode.TASK_PATTERN_MISSING, element_tag=self._element_tag, name=self._statement.name
                )
            value = StringGenerator.rnd_str_from_regex(self._statement.pattern, rng=ctx.rng)
        elif self._mode == self.Mode.RANDOM:
            value = generate_random_value_based_on_type(self._statement.type, rng=ctx.rng)
        else:
            raise task_config_error(
                code=IssueCode.TASK_GENERATION_MODE_UNKNOWN, element_tag=self._element_tag, name=self._statement.name
            )

        return value

    def _convert_generated_value(self, value):
        """
        Format and convert value generated by generation mode

        :return:
        """
        # Convert datetime value with inDateFormat and outDateFormat

        try:
            if self._statement.in_date_format:
                value = KeyVariableTask._convert_string_to_datetime(
                    value=value, in_date_format=self._statement.in_date_format
                )
            if self._statement.out_date_format:
                value = KeyVariableTask._convert_datetime_to_string(
                    value=value, out_date_format=self._statement.out_date_format
                )
        except (ValueError, TypeError, OverflowError) as e:
            input_empty = isinstance(value, str) and not value.strip()
            raise datetime_conversion_error(
                element_tag=self._element_tag,
                name=self._statement.name or "",
                in_fmt=self._statement.in_date_format,
                out_fmt=self._statement.out_date_format,
                cause="Input value is empty" if input_empty else type(e).__name__,
                input_empty=input_empty,
                location=DescriptorLocation(
                    self._element_tag,
                    attribute="inDateFormat" if self._statement.in_date_format else "outDateFormat",
                ),
            ) from e

        # Cast data to target type
        try:
            value = self._convert_to_type(self._statement.type, value)
        except (ValueError, TypeError, OverflowError, InvalidOperation) as e:
            if is_user_error(e):
                raise
            raise task_config_error(
                code=IssueCode.TASK_DATATYPE_INVALID,
                element_tag=self._element_tag,
                name=self._statement.name,
                expected=self._statement.type,
                data_type=type(value).__name__,
                location=DescriptorLocation(self._element_tag, attribute="type"),
            ) from e

        # Convert data with converters (postprocessing)
        try:
            for converter in self._converter_list:
                value = converter.convert(value)
        except (ValueError, TypeError, OverflowError) as e:
            if is_user_error(e):
                raise
            raise task_config_error(
                code=IssueCode.TASK_CONVERTER_FAILED,
                element_tag=self._element_tag,
                name=self._statement.name,
                error=type(e).__name__,
                location=DescriptorLocation(self._element_tag, attribute="converter"),
            ) from e

        return value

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

    def _convert_to_type(self, data_type: str, value):
        """
        Convert generated value to defined "type"

        :param data_type:
        :param value:
        :return:
        """
        # Set default datatype in mode pattern
        if data_type is None and self._mode == self.Mode.PATTERN:
            data_type = "string"

        # Not convert if value is None
        if value is None or data_type not in self._simple_type_set:
            return value

        # Check if current type is data type then no need to cast
        if data_type == str(type(value).__name__):
            return value

        if data_type == DATA_TYPE_STRING:
            return str(value)
        elif data_type == DATA_TYPE_INT:
            return int(value)
        elif data_type == DATA_TYPE_FLOAT:
            return float(value)
        elif data_type == DATA_TYPE_DECIMAL:
            # str() so a float value (e.g. 8.2) doesn't re-introduce binary float error
            decimal_value = Decimal(str(value))
            if (
                isinstance(self._statement, KeyStatement)
                and self._statement.generator_arguments.granularity is not None
            ):
                granularity = Decimal(self._statement.generator_arguments.granularity)
                exponent = granularity.as_tuple().exponent
                if not isinstance(exponent, int):
                    return decimal_value.quantize(granularity)
                precision = max(
                    len(decimal_value.as_tuple().digits),
                    len(granularity.as_tuple().digits),
                    decimal_value.adjusted() + abs(exponent) + 1,
                )
                with localcontext(prec=precision):
                    return decimal_value.quantize(granularity)
            return decimal_value
        elif data_type == DATA_TYPE_BINARY:
            if isinstance(value, bytes | bytearray):
                return bytes(value)
            if isinstance(value, str):
                return value.encode("utf-8")  # cast-to-type, like int()/str() for the other types
            raise ValueError(
                f"<{self._element_tag}> '{self._statement.name}' type='binary' cannot convert "
                f"value of type '{type(value).__name__}' - expected bytes or str"
            )
        elif data_type == DATA_TYPE_BOOL:
            if value == "" or value is None:
                return None
            return value not in _FALSE_VALUES
        elif data_type is None:
            return value
        else:
            raise task_config_error(
                code=IssueCode.TASK_DATATYPE_INVALID,
                element_tag=self._element_tag,
                name=self._statement.name,
                expected=", ".join(sorted(self._simple_type_set)),
                data_type=data_type,
            )

    @staticmethod
    def _convert_string_to_datetime(value: str, in_date_format: str) -> datetime:
        """
        Convert string type 'value' into datetime type data with 'in_date_format' format structure.
        Supports epoch time in seconds, milliseconds, microseconds, and nanoseconds.

        :param value: The date or epoch string to be converted.
        :param in_date_format: The format of the input date string, or 'epoch' for epoch time.
        :return: A datetime object corresponding to the input value.
        """
        if not isinstance(value, str):
            raise ValueError(f"Cannot convert datatype '{type(value).__name__}' to datetime, expect datatype string")

        if value is None or value.isspace() or value == "":
            raise ValueError("Input value is empty")

        # Check if the input format indicates an epoch time
        if in_date_format == _EPOCH:
            try:
                epoch_time = int(value)
                if len(value) == 10:  # Seconds
                    return from_epoch_utc(epoch_time)
                elif len(value) == 13:  # Milliseconds
                    return from_epoch_utc(epoch_time / 1000.0)
                elif len(value) == 16:  # Microseconds
                    seconds = epoch_time // 1000000
                    microseconds = epoch_time % 1000000
                    return from_epoch_utc(seconds) + timedelta(microseconds=microseconds)
                elif len(value) == 19:  # Nanoseconds
                    seconds = epoch_time // 1000000000
                    nanoseconds = epoch_time % 1000000000
                    return from_epoch_utc(seconds) + timedelta(microseconds=nanoseconds / 1000)
                else:
                    raise ValueError(
                        f"Epoch value '{value}' is not in a valid range (must be 10, 13, 16, or 19 digits)."
                    )
            except (ValueError, TypeError) as e:
                raise ValueError(f"Cannot convert string value '{value}' to epoch time") from e

        # Fallback for handling other date formats
        try:
            return datetime.strptime(value, in_date_format)
        except ValueError as e:
            raise ValueError(f"Cannot convert string value '{value}' to datetime format '{in_date_format}'") from e

    @staticmethod
    def _convert_datetime_to_string(value: datetime, out_date_format: str) -> str:
        """
        Convert datetime type 'value' into string type data with 'out_date_format' format structure.
        Supports:
        - 'epoch': returns the time as an epoch in seconds.
        - 'epoch_millis': returns the time as an epoch in milliseconds.
        - 'epoch_micros': returns the time as an epoch in microseconds.
        - 'epoch_nanos': returns the time as an epoch in nanoseconds.
        - '%Nf': allows for custom fractional second digits, where N is a number between 1 and 6 (for microseconds).

        :param value: The datetime object to be converted.
        :param out_date_format: The format string, including support for custom fractional seconds or epoch.
        :return: The formatted string representation of the datetime, or the epoch time.
        """
        if value is None:
            raise ValueError("Input value is empty")
        if not isinstance(value, datetime):
            raise ValueError(f"Cannot convert datatype '{type(value).__name__}' to string, expect datatype 'datetime'")

        # Handle custom fractional seconds formatting (e.g., %3f for milliseconds, %9f for nanoseconds)
        import re

        fractional_second_match = re.search(r"%([1-9])f", out_date_format)

        # Handle epoch time conversion
        if out_date_format == _EPOCH:
            return str(int(to_epoch_utc(value)))
        elif out_date_format == _EPOCH_MILLIS:
            return str(int(to_epoch_utc(value) * 1000))
        elif out_date_format == _EPOCH_MICROS:
            return str(int(to_epoch_utc(value) * 1000000))
        elif out_date_format == _EPOCH_NANOS:
            return str(int(to_epoch_utc(value) * 1000000000))
        elif fractional_second_match:
            # Extract the number of fractional digits from the format
            digits = int(fractional_second_match.group(1))

            # Format the datetime using strftime (excluding %f)
            formatted_datetime = value.strftime(out_date_format.replace(f"%{digits}f", "%f"))

            # Truncate or extend the microseconds to the required number of digits
            fractional_seconds = f"{value.microsecond:06d}"  # Get 6-digit microsecond part

            if digits <= 6:
                # If we need fewer than 6 digits, just slice the microseconds
                fractional_seconds = fractional_seconds[:digits]
            else:
                # For nanoseconds (7-9 digits), append extra nanoseconds
                nanoseconds = int(to_epoch_utc(value) * 1e9) % 1000000000  # Get the full nanoseconds part
                fractional_seconds = f"{nanoseconds:09d}"[:digits]  # Use the first 'digits' digits from nanoseconds

            # Replace the full microsecond/nanosecond part with the truncated/extended version
            formatted_datetime = formatted_datetime.replace(f"{value.microsecond:06d}", fractional_seconds)
        else:
            # For regular datetime formatting, use strftime
            try:
                formatted_datetime = value.strftime(out_date_format)
            except ValueError:
                raise ValueError(
                    f"Invalid 'out_date_format': '{out_date_format}' for datetime conversion, "
                    f"should be a valid format string or 'epoch' / 'epoch_millis' / 'epoch_micros' / 'epoch_nanos'"
                ) from None

        return formatted_datetime
