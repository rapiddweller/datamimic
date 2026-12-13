# DATAMIMIC
# Copyright (c) 2023-2025 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License.
# See LICENSE file for the full text of the license.
# For questions and support, contact: info@rapiddweller.com

from dataclasses import dataclass
from typing import Final

from datamimic_ce.engine.dsl.model.values.scalar.key_model import KeyModel
from datamimic_ce.engine.dsl.model.values.variables.variable_model import VariableModel
from datamimic_ce.engine.dsl.statements.base.composite_statement import CompositeStatement
from datamimic_ce.engine.dsl.vocabulary.constants.attribute_constants import (
    ATTR_GRANULARITY,
    ATTR_MAX,
    ATTR_MAX_LENGTH,
    ATTR_MIME_TYPE,
    ATTR_MIN,
    ATTR_MIN_LENGTH,
)
from datamimic_ce.engine.dsl.vocabulary.constants.data_type_constants import (
    DATA_TYPE_BINARY,
    DATA_TYPE_DECIMAL,
    DATA_TYPE_FLOAT,
    DATA_TYPE_INT,
    DATA_TYPE_STRING,
)


@dataclass(frozen=True)
class GeneratorArguments:
    """The generator arguments that <key>, <element> and <variable> write as attributes (#456, #459, #460)."""

    min: str | None
    max: str | None
    granularity: str | None
    min_length: str | None
    max_length: str | None
    mime_type: str | None

    @classmethod
    def of(cls, model: KeyModel | VariableModel) -> "GeneratorArguments":
        mime_type = model.mime_type if isinstance(model, KeyModel) else None
        return GeneratorArguments(
            model.min, model.max, model.granularity, model.min_length, model.max_length, mime_type
        )

    def lengths(self) -> tuple[tuple[str, str, str | None], ...]:
        """minLength/maxLength are the min_len/max_len parameters of StringGenerator and BinaryGenerator, in the
        type= form and in the generator= attribute form."""
        return ((ATTR_MIN_LENGTH, "min_len", self.min_length), (ATTR_MAX_LENGTH, "max_len", self.max_length))

    def written(self) -> list[tuple[str, str, str]]:
        """(attribute, generator parameter, text) of each attribute the element writes."""
        # The range attributes share their names with the generator parameters they set.
        every = (
            (ATTR_MIN, "min", self.min),
            (ATTR_MAX, "max", self.max),
            (ATTR_GRANULARITY, "granularity", self.granularity),
            *self.lengths(),
            (ATTR_MIME_TYPE, "mime_type", self.mime_type),
        )
        return [(attribute, parameter, text) for attribute, parameter, text in every if text is not None]


class KeyStatement(CompositeStatement):
    def __init__(self, model: KeyModel, parent_stmt: CompositeStatement, *, is_id: bool = False):
        name = model.name
        super().__init__(name, parent_stmt)
        self._name: str = name
        self._is_id = is_id
        self._condition = model.condition
        self._constant = model.constant
        self._converter = model.converter
        self._generator = model.generator
        self._in_date_format = model.in_date_format
        self._out_date_format = model.out_date_format
        self._script = model.script
        self._source = model.source
        self._separator = model.separator
        self._type = model.type
        self.generator_arguments: Final = GeneratorArguments.of(model)
        self._distribution = model.distribution
        self._values = model.values
        self._weights = model.weights
        self._unique = model.unique
        self._default_value = model.default_value
        self._null_quota = model.null_quota
        self._pattern = model.pattern
        self._database = model.database
        self._variable_prefix = model.variable_prefix
        self._variable_suffix = model.variable_suffix
        self._string = model.string

    @property
    def name(self) -> str:
        return self._name

    @property
    def is_id(self) -> bool:
        """Whether the element is written <id>: a primary-key column of a createTable generate, else a plain key."""
        return self._is_id

    @property
    def type(self) -> str | None:
        return self._type

    @property
    def distribution(self) -> str | None:
        return self._distribution

    @property
    def mime_type(self) -> str | None:
        return self.generator_arguments.mime_type

    def range_generator(self) -> str | None:
        """Translate native type and range syntax to its equivalent seeded generator call."""
        bounds = self.generator_arguments
        if self.type in (DATA_TYPE_STRING, DATA_TYPE_BINARY):
            lengths = [f"{param}={text}" for _, param, text in bounds.lengths() if text is not None]
            if self.type == DATA_TYPE_STRING:
                return f"StringGenerator({', '.join(lengths)})" if lengths else None
            # Bare binary uses the generator's default byte range.
            if bounds.mime_type is not None:
                lengths.append(f"mime_type={bounds.mime_type!r}")
            return f"BinaryGenerator({', '.join(lengths)})"
        if bounds.min is None and bounds.max is None:
            return None
        if self.type == DATA_TYPE_INT:
            cls = "IntegerGenerator"
        elif self.type in (DATA_TYPE_FLOAT, DATA_TYPE_DECIMAL):
            cls = "FloatGenerator"
        else:
            return None
        args = [f"{key}={text}" for key, text in (("min", bounds.min), ("max", bounds.max)) if text is not None]
        if cls == "FloatGenerator" and bounds.granularity is not None:
            args.append(f"granularity={bounds.granularity}")
        if self.distribution is not None:
            args.append(f"distribution=NumberDistribution({self.distribution!r})")
        return f"{cls}({', '.join(args)})"

    @property
    def values(self) -> str | None:
        return self._values

    @property
    def weights(self) -> str | None:
        return self._weights

    @property
    def unique(self) -> bool | None:
        return self._unique

    @property
    def script(self) -> str | None:
        return self._script

    @property
    def constant(self) -> str | None:
        return self._constant

    @property
    def generator(self) -> str | None:
        return self._generator

    @property
    def source(self) -> str | None:
        return self._source

    @property
    def separator(self) -> str | None:
        return self._separator

    @property
    def condition(self) -> str | None:
        return self._condition

    @property
    def converter(self) -> str | None:
        return self._converter

    @property
    def in_date_format(self) -> str | None:
        return self._in_date_format

    @property
    def out_date_format(self) -> str | None:
        return self._out_date_format

    @property
    def default_value(self) -> str | None:
        return self._default_value

    @property
    def null_quota(self) -> float | None:
        return self._null_quota

    @property
    def pattern(self) -> str | None:
        return self._pattern

    @property
    def database(self) -> str | None:
        return self._database

    @property
    def string(self) -> str | None:
        return self._string

    @property
    def variable_prefix(self) -> str | None:
        return self._variable_prefix

    @property
    def variable_suffix(self) -> str | None:
        return self._variable_suffix
