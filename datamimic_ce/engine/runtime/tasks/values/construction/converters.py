# DATAMIMIC
# Copyright (c) 2023-2025 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License.
# See LICENSE file for the full text of the license.
# For questions and support, contact: info@rapiddweller.com

from datamimic_ce.domains.api import Converter, ConverterBindings, CustomConverter, converter_bindings
from datamimic_ce.engine.runtime.contexts.context import Context
from datamimic_ce.errors import DomainError, IssueCode, UserErrorBase, task_config_error


def _create_converter_from_constructor_str(
    context: Context, constructor_str: str, bindings: ConverterBindings
) -> Converter:
    class_name = constructor_str.partition("(")[0]
    converter_class: object = bindings.get(class_name)
    diagnostic_name = class_name if converter_class is not None else "converter"
    if converter_class is None:
        converter_class = context.root.get_dynamic_class(class_name)
        if converter_class is None:
            raise task_config_error(
                code=IssueCode.TASK_UNKNOWN_CONVERTER, class_name="(unregistered)", element_label="converter"
            )
        if isinstance(converter_class, type) and issubclass(converter_class, Converter):
            diagnostic_name = converter_class.__name__

    try:
        if class_name != constructor_str:
            converter = context.evaluate_python_expression(
                constructor_str, dict(bindings), diagnostic_expression=diagnostic_name
            )
        elif isinstance(converter_class, type) and issubclass(converter_class, CustomConverter):
            converter = converter_class(context)
        elif callable(converter_class):
            converter = converter_class()
        else:
            raise TypeError("Configured converter must be callable")
        if isinstance(converter, Converter):
            return converter
        raise TypeError("Converter expression did not create a Converter")
    except (UserErrorBase, DomainError):
        raise
    except (ValueError, TypeError, OverflowError) as error:
        raise task_config_error(
            code=IssueCode.TASK_CONVERTER_FAILED,
            element_tag="converter",
            name=diagnostic_name,
            error=f"{type(error).__name__}; use constructor parameters that create a Converter",
        ) from error


def create_converter_list(context: Context, converter_str: str | None) -> list[Converter]:
    """Create converters in descriptor order from the semicolon-separated attribute."""
    if converter_str is None or converter_str == "":
        return []
    bindings = converter_bindings(context.root.run_seed)
    return [
        _create_converter_from_constructor_str(context, item.strip(), bindings) for item in converter_str.split(";")
    ]
