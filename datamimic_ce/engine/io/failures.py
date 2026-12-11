# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

"""Reduce driver and parser causes to passive facts only at the bounded IPC boundary."""

from collections.abc import Callable
from zipfile import BadZipFile

from lxml.etree import Error as LxmlError

from datamimic_ce.engine.io.contracts import PYMONGO_ERROR, SQLALCHEMY_ERROR, derives_from_optional_type
from datamimic_ce.engine.io.exporters.core.unified_buffered_exporter import ExporterError
from datamimic_ce.errors import ExternalFailureCause
from datamimic_ce.errors.base import attach_cause


def _is_driver_error(error: BaseException) -> bool:
    # A driver exception carries its own native type identity; no optional import is needed to name it.
    return derives_from_optional_type(error, SQLALCHEMY_ERROR) or derives_from_optional_type(error, PYMONGO_ERROR)


def normalize_error_cause_for_transport(error: BaseException) -> None:
    """The single-use child owns this error; normal runtime causes stay native.

    A parser, archive or driver cause becomes the type names of its chain: its text can hold a query, a path or a
    value. Whether another cause can cross is the envelope's own check against its registered cause types.
    """
    _normalize_cause(error, lambda cause: isinstance(cause, ExporterError))
    _normalize_cause(error, _is_native_transport_cause)


def _is_native_transport_cause(cause: BaseException) -> bool:
    return isinstance(cause, (LxmlError, BadZipFile)) or _is_driver_error(cause)


def _normalize_cause(error: BaseException, accepts: Callable[[BaseException], bool]) -> None:
    current = error
    seen = {id(error)}
    while current.__cause__ is not None:
        cause = current.__cause__
        if id(cause) in seen:
            return
        seen.add(id(cause))
        if accepts(cause):
            cause_types: list[str] = []
            nested: BaseException | None = cause
            vendor_seen: set[int] = set()
            while nested is not None and id(nested) not in vendor_seen and len(cause_types) < 16:
                vendor_seen.add(id(nested))
                cause_types.append(f"{type(nested).__module__}.{type(nested).__name__}")
                nested = nested.__cause__
            fact = ExternalFailureCause(cause_types[0], tuple(cause_types))
            attach_cause(current, fact, type(current))
            return
        current = cause
