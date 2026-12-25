# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

"""Convert one generated scalar before its task publishes it."""

import re
from array import array
from collections.abc import Sequence
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation, localcontext
from mmap import mmap
from typing import Protocol, SupportsFloat, SupportsIndex, SupportsInt, runtime_checkable

from typing_extensions import Buffer

from datamimic_ce.domains.api import Converter, from_epoch_utc, to_epoch_utc
from datamimic_ce.engine.dsl.api import (
    DATA_TYPE_BINARY,
    DATA_TYPE_BOOL,
    DATA_TYPE_DECIMAL,
    DATA_TYPE_FLOAT,
    DATA_TYPE_INT,
    DATA_TYPE_STRING,
    ScalarDeclaration,
)
from datamimic_ce.errors import (
    DescriptorLocation,
    IssueCode,
    datetime_conversion_error,
    is_user_error,
    task_config_error,
)

_SIMPLE_TYPES = frozenset(
    (
        DATA_TYPE_BINARY,
        DATA_TYPE_BOOL,
        DATA_TYPE_DECIMAL,
        DATA_TYPE_FLOAT,
        DATA_TYPE_INT,
        DATA_TYPE_STRING,
        "NoneType",
    )
)
_FALSE_VALUES = ("false", "False", "0", 0, False)
_EPOCH = "epoch"
_EPOCH_MILLIS = "epoch_millis"
_EPOCH_MICROS = "epoch_micros"
_EPOCH_NANOS = "epoch_nanos"


@runtime_checkable
class _SupportsTrunc(Protocol):
    """Python through 3.13 also accepts objects with only __trunc__ in int()."""

    def __trunc__(self) -> int: ...


def convert_scalar(
    value: object, declaration: ScalarDeclaration, converters: Sequence[Converter], element_tag: str, name: str
) -> object:
    """Apply date formats, then the scalar type, then the configured converters in order."""
    in_fmt = declaration.in_date_format
    out_fmt = declaration.out_date_format
    try:
        if in_fmt:
            value = _convert_string_to_datetime(value=value, in_date_format=in_fmt)
        if out_fmt:
            value = _convert_datetime_to_string(value=value, out_date_format=out_fmt)
    except (ValueError, TypeError, OverflowError) as e:
        input_empty = isinstance(value, str) and not value.strip()
        raise datetime_conversion_error(
            element_tag=element_tag,
            name=name or "",
            in_fmt=in_fmt,
            out_fmt=out_fmt,
            cause="Input value is empty" if input_empty else type(e).__name__,
            input_empty=input_empty,
            location=DescriptorLocation(
                element_tag,
                attribute="inDateFormat" if in_fmt else "outDateFormat",
            ),
        ) from e

    target_type = declaration.target_type
    try:
        value = _convert_to_type(target_type, value, declaration, element_tag, name)
    except (ValueError, TypeError, OverflowError, InvalidOperation) as e:
        if is_user_error(e):
            raise
        raise task_config_error(
            code=IssueCode.TASK_DATATYPE_INVALID,
            element_tag=element_tag,
            name=name,
            expected=target_type,
            data_type=type(value).__name__,
            location=DescriptorLocation(element_tag, attribute="type"),
        ) from e

    try:
        for converter in converters:
            value = converter.convert(value)
    except (ValueError, TypeError, OverflowError) as e:
        if is_user_error(e):
            raise
        raise task_config_error(
            code=IssueCode.TASK_CONVERTER_FAILED,
            element_tag=element_tag,
            name=name,
            error=type(e).__name__,
            location=DescriptorLocation(element_tag, attribute="converter"),
        ) from e

    return value


def _convert_to_type(
    data_type: str | None, value: object, declaration: ScalarDeclaration, element_tag: str, name: str
) -> object:
    if value is None or data_type is None or data_type not in _SIMPLE_TYPES:
        return value

    if data_type == type(value).__name__:
        return value

    if data_type == DATA_TYPE_STRING:
        return str(value)
    elif data_type == DATA_TYPE_INT:
        # On Python 3.11 typing_extensions.Buffer does not register array.array or mmap.mmap.
        if isinstance(value, (str, int, float, Buffer, array, mmap, SupportsInt, SupportsIndex, _SupportsTrunc)):
            return int(value)
        raise TypeError("Expected integer input")
    elif data_type == DATA_TYPE_FLOAT:
        if isinstance(value, (str, int, float, Buffer, array, mmap, SupportsFloat, SupportsIndex)):
            return float(value)
        raise TypeError("Expected float input")
    elif data_type == DATA_TYPE_DECIMAL:
        # str() so a float value (e.g. 8.2) doesn't re-introduce binary float error
        decimal_value = Decimal(str(value))
        if (granularity_text := declaration.decimal_granularity) is not None:
            granularity = Decimal(granularity_text)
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
            f"<{element_tag}> '{name}' type='binary' cannot convert "
            f"value of type '{type(value).__name__}' - expected bytes or str"
        )
    elif data_type == DATA_TYPE_BOOL:
        if value == "":
            return None
        return value not in _FALSE_VALUES
    else:
        raise task_config_error(
            code=IssueCode.TASK_DATATYPE_INVALID,
            element_tag=element_tag,
            name=name,
            expected=", ".join(sorted(_SIMPLE_TYPES)),
            data_type=data_type,
        )


def _convert_string_to_datetime(value: object, in_date_format: str) -> datetime:
    """Read formatted text or an epoch with 10, 13, 16 or 19 digits."""
    if not isinstance(value, str):
        raise ValueError(f"Cannot convert datatype '{type(value).__name__}' to datetime, expect datatype string")

    if not value or value.isspace():
        raise ValueError("Input value is empty")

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
                raise ValueError(f"Epoch value '{value}' is not in a valid range (must be 10, 13, 16, or 19 digits).")
        except (ValueError, TypeError) as e:
            raise ValueError(f"Cannot convert string value '{value}' to epoch time") from e

    try:
        return datetime.strptime(value, in_date_format)
    except ValueError as e:
        raise ValueError(f"Cannot convert string value '{value}' to datetime format '{in_date_format}'") from e


def _convert_datetime_to_string(value: object, out_date_format: str) -> str:
    """Format a UTC epoch, a %1f through %9f fraction or a regular strftime pattern."""
    if value is None:
        raise ValueError("Input value is empty")
    if not isinstance(value, datetime):
        raise ValueError(f"Cannot convert datatype '{type(value).__name__}' to string, expect datatype 'datetime'")

    if out_date_format == _EPOCH:
        return str(int(to_epoch_utc(value)))
    elif out_date_format == _EPOCH_MILLIS:
        return str(int(to_epoch_utc(value) * 1000))
    elif out_date_format == _EPOCH_MICROS:
        return str(int(to_epoch_utc(value) * 1000000))
    elif out_date_format == _EPOCH_NANOS:
        return str(int(to_epoch_utc(value) * 1000000000))
    elif fractional_second_match := re.search(r"%([1-9])f", out_date_format):
        digits = int(fractional_second_match.group(1))

        formatted_datetime = value.strftime(out_date_format.replace(f"%{digits}f", "%f"))

        fractional_seconds = f"{value.microsecond:06d}"

        if digits <= 6:
            fractional_seconds = fractional_seconds[:digits]
        else:
            nanoseconds = int(to_epoch_utc(value) * 1e9) % 1000000000
            fractional_seconds = f"{nanoseconds:09d}"[:digits]

        formatted_datetime = formatted_datetime.replace(f"{value.microsecond:06d}", fractional_seconds)
    else:
        try:
            formatted_datetime = value.strftime(out_date_format)
        except ValueError:
            raise ValueError(
                f"Invalid 'out_date_format': '{out_date_format}' for datetime conversion, "
                f"should be a valid format string or 'epoch' / 'epoch_millis' / 'epoch_micros' / 'epoch_nanos'"
            ) from None

    return formatted_datetime
