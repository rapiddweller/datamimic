# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

"""The versioned data envelope that carries one bounded worker reply from the child to the parent.

Version 1 is UTF-8 JSON with these top-level fields:

- ``version``: the integer 1. The parent refuses every other version before it reads another field.
- ``kind``: ``success``, ``failure`` or ``unencodable``.
- ``success`` / ``failure``: the typed message of that kind (``worker_messages``). Captured rows use the value
  encoding below; a failure carries its error as a chain of registered error facts.
- ``reason``: for ``unencodable``, why the child could not encode its evidence (a value or an error state that
  version 1 cannot carry). The parent reports it like any other refused reply.

Captured values keep their exact type. JSON null, booleans, strings, integers, finite floats, arrays (lists) and
objects stand for themselves. Every other value is an object with exactly one key: ``$tuple`` (array), ``$bytes``
(base64), ``$decimal`` (text), ``$date`` ([year, month, day]), ``$datetime`` ([year, month, day, hour, minute, second,
microsecond, fold, offset in microseconds or null, zone name or null]), ``$uuid`` (text), ``$oid`` (24 hex digits) and
``$object`` (a captured object whose only key starts with ``$``). A subclass of a supported type, a time zone other
than a fixed ``datetime.timezone`` and every other value cannot cross. A reply larger than ``MAX_REPLY_BYTES``, with
a duplicate key, a non-finite number, an unknown field or tag, a missing field or an unregistered error class is
refused before any message is built.
"""

from __future__ import annotations

import base64
import binascii
import json
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from enum import StrEnum
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, JsonValue, StrictStr, TypeAdapter, ValidationError, model_validator

from datamimic_ce.authoring.adapters.worker_messages import (
    CapturedRows,
    EngineWarning,
    ErrorChain,
    ProductBudget,
    WorkerFailure,
    WorkerMessage,
    WorkerSuccess,
    check_error_chain,
    validated_capture_rows,
    validated_worker_success,
)
from datamimic_ce.authoring.domain.capture import MAX_CAPTURE_DEPTH, CapturedObjectId, SmokeExportCapture
from datamimic_ce.authoring.domain.common import NonEmptyStrictStr, PositiveStrictInt

REPLY_VERSION: Literal[1] = 1
MAX_REPLY_BYTES = 64 * 1024 * 1024
_ONE_MICROSECOND = timedelta(microseconds=1)


class UnencodableReason(StrEnum):
    """Why the child sent no evidence; the parent reports it as a refused reply."""

    VALUE = "unsupported_capture_value"
    ERROR = "unsupported_error_state"


class ReplyRefused(ValueError):
    """The parent refuses a reply before it builds any message from it."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class _Unencodable(ValueError):
    def __init__(self, reason: UnencodableReason) -> None:
        super().__init__(reason.value)
        self.reason = reason


# ---------------------------------------------------------------------------------------------------------------------
# Captured values
# ---------------------------------------------------------------------------------------------------------------------

_TAGS = frozenset({"$tuple", "$bytes", "$decimal", "$date", "$datetime", "$uuid", "$oid", "$object"})


_PLAIN_TYPES = frozenset({bool, str, int, float})


def _encode_value(value: object) -> JsonValue:
    """Each branch accepts exactly its type: a subclass would carry behavior the parent cannot rebuild."""
    if value is None:
        return None
    if isinstance(value, bool | str | int | float) and type(value) in _PLAIN_TYPES:
        return value
    if isinstance(value, list) and type(value) is list:
        return [_encode_value(item) for item in value]
    if isinstance(value, dict) and type(value) is dict:
        if any(type(key) is not str for key in value):
            raise _Unencodable(UnencodableReason.VALUE)
        encoded = {key: _encode_value(item) for key, item in value.items()}
        if len(encoded) == 1 and next(iter(encoded)).startswith("$"):
            return {"$object": encoded}
        return encoded
    if isinstance(value, tuple) and type(value) is tuple:
        return {"$tuple": [_encode_value(item) for item in value]}
    if isinstance(value, bytes) and type(value) is bytes:
        return {"$bytes": str(base64.b64encode(value), "ascii")}
    if isinstance(value, Decimal) and type(value) is Decimal:
        return {"$decimal": str(value)}
    if isinstance(value, datetime) and type(value) is datetime:
        return {"$datetime": _encode_datetime(value)}
    if isinstance(value, date) and type(value) is date:
        return {"$date": [value.year, value.month, value.day]}
    if isinstance(value, UUID) and type(value) is UUID:
        return {"$uuid": str(value)}
    if isinstance(value, CapturedObjectId) and type(value) is CapturedObjectId:
        return {"$oid": value.value}
    raise _Unencodable(UnencodableReason.VALUE)


def _encode_datetime(value: datetime) -> list[JsonValue]:
    zone = value.tzinfo
    if zone is not None and type(zone) is not timezone:
        raise _Unencodable(UnencodableReason.VALUE)
    offset = None if zone is None else zone.utcoffset(None)
    name = None if zone is None else zone.tzname(None)
    # A zone without an explicit name keeps the name timezone(offset) generates; only a chosen name crosses.
    if offset is not None and name == timezone(offset).tzname(None):
        name = None
    return [
        value.year,
        value.month,
        value.day,
        value.hour,
        value.minute,
        value.second,
        value.microsecond,
        value.fold,
        None if offset is None else offset // _ONE_MICROSECOND,
        name,
    ]


def _malformed_value() -> ReplyRefused:
    return ReplyRefused("malformed captured value")


def _int(value: JsonValue) -> int:
    if type(value) is not int:
        raise _malformed_value()
    return value


def _decode_datetime(fields: JsonValue) -> datetime:
    if type(fields) is not list or len(fields) != 10:
        raise _malformed_value()
    year, month, day, hour, minute, second, microsecond, fold = (_int(item) for item in fields[:8])
    offset, name = fields[8], fields[9]
    if name is not None and (type(name) is not str or offset is None):
        raise _malformed_value()
    zone = None
    if offset is not None:
        delta = timedelta(microseconds=_int(offset))
        zone = timezone(delta) if name is None else timezone(delta, name)
    return datetime(year, month, day, hour, minute, second, microsecond, tzinfo=zone, fold=fold)


def _decode_text(value: JsonValue) -> str:
    if type(value) is not str:
        raise _malformed_value()
    return value


def _decode_tagged(tag: str, content: JsonValue, depth: int) -> object:
    if tag == "$tuple":
        if type(content) is not list:
            raise _malformed_value()
        return tuple(_decode_value(item, depth + 1) for item in content)
    if tag == "$object":
        if type(content) is not dict or len(content) != 1 or not next(iter(content)).startswith("$"):
            raise _malformed_value()
        return {key: _decode_value(item, depth + 1) for key, item in content.items()}
    if tag == "$bytes":
        return base64.b64decode(_decode_text(content), validate=True)
    if tag == "$decimal":
        return Decimal(_decode_text(content))
    if tag == "$date":
        if type(content) is not list or len(content) != 3:
            raise _malformed_value()
        return date(*(_int(item) for item in content))
    if tag == "$datetime":
        return _decode_datetime(content)
    if tag == "$uuid":
        return UUID(_decode_text(content))
    return CapturedObjectId(value=_decode_text(content))


def _decode_value(value: JsonValue, depth: int = 0) -> object:
    if depth > MAX_CAPTURE_DEPTH:
        raise ReplyRefused("captured value exceeds its depth budget")
    if type(value) is list:
        return [_decode_value(item, depth + 1) for item in value]
    if type(value) is dict:
        if len(value) == 1:
            tag = next(iter(value))
            if tag.startswith("$"):
                if tag not in _TAGS:
                    raise _malformed_value()
                try:
                    return _decode_tagged(tag, value[tag], depth)
                except (binascii.Error, InvalidOperation, OverflowError, TypeError) as error:
                    raise _malformed_value() from error
                except ValueError as error:
                    if isinstance(error, ReplyRefused):
                        raise
                    raise _malformed_value() from error
        return {key: _decode_value(item, depth + 1) for key, item in value.items()}
    return value


def _encode_rows(captured: CapturedRows) -> dict[str, tuple[JsonValue, ...]]:
    return {name: tuple(_encode_value(row) for row in rows) for name, rows in captured.items()}


# ---------------------------------------------------------------------------------------------------------------------
# Wire models
# ---------------------------------------------------------------------------------------------------------------------

_WIRE = ConfigDict(extra="forbid", strict=True, frozen=True)


class _WireSuccess(BaseModel):
    model_config = _WIRE

    captured: dict[NonEmptyStrictStr, tuple[JsonValue, ...]]
    budgets: tuple[ProductBudget, ...]
    smoke_diagnostics: tuple[dict[StrictStr, JsonValue], ...]
    smoke_export: SmokeExportCapture
    source_accesses: tuple[tuple[NonEmptyStrictStr, PositiveStrictInt], ...]
    read_files: tuple[NonEmptyStrictStr, ...]
    skipped_operations: tuple[NonEmptyStrictStr, ...]
    executed_operations: tuple[NonEmptyStrictStr, ...]
    engine_warnings: tuple[EngineWarning, ...]
    planned_tables: tuple[tuple[NonEmptyStrictStr, NonEmptyStrictStr, NonEmptyStrictStr], ...]

    @classmethod
    def of(cls, message: WorkerSuccess) -> _WireSuccess:
        return cls(
            captured=_encode_rows(message.captured),
            budgets=message.budgets,
            smoke_diagnostics=message.smoke_diagnostics,
            smoke_export=message.smoke_export,
            source_accesses=message.source_accesses,
            read_files=message.read_files,
            skipped_operations=message.skipped_operations,
            executed_operations=message.executed_operations,
            engine_warnings=message.engine_warnings,
            planned_tables=message.planned_tables,
        )

    def message(self, max_count: int | None) -> WorkerSuccess:
        rows = validated_capture_rows(
            {name: tuple(_decode_value(row) for row in encoded) for name, encoded in self.captured.items()}
        )
        return validated_worker_success(
            WorkerSuccess(
                captured=rows,
                budgets=self.budgets,
                smoke_diagnostics=self.smoke_diagnostics,
                smoke_export=self.smoke_export,
                source_accesses=self.source_accesses,
                read_files=self.read_files,
                skipped_operations=self.skipped_operations,
                executed_operations=self.executed_operations,
                engine_warnings=self.engine_warnings,
                planned_tables=self.planned_tables,
            ),
            max_count=max_count,
        )


class _WireFailure(BaseModel):
    model_config = _WIRE

    message: NonEmptyStrictStr
    fix_hint: NonEmptyStrictStr
    error: ErrorChain
    policy_refusal: bool
    policy_path: tuple[NonEmptyStrictStr, ...]
    script_file: NonEmptyStrictStr | None
    script_line: PositiveStrictInt | None
    stopped_capture: _WireSuccess | None
    source_accesses: tuple[tuple[NonEmptyStrictStr, PositiveStrictInt], ...]
    read_files: tuple[NonEmptyStrictStr, ...]
    engine_warnings: tuple[EngineWarning, ...]

    @model_validator(mode="after")
    def _ordered_chain(self) -> _WireFailure:
        check_error_chain(self.error)
        return self

    @classmethod
    def of(cls, message: WorkerFailure) -> _WireFailure:
        return cls(
            message=message.message,
            fix_hint=message.fix_hint,
            error=message.error,
            policy_refusal=message.policy_refusal,
            policy_path=message.policy_path,
            script_file=message.script_file,
            script_line=message.script_line,
            stopped_capture=None if message.stopped_capture is None else _WireSuccess.of(message.stopped_capture),
            source_accesses=message.source_accesses,
            read_files=message.read_files,
            engine_warnings=message.engine_warnings,
        )

    def worker_message(self, max_count: int | None) -> WorkerFailure:
        return WorkerFailure(
            message=self.message,
            fix_hint=self.fix_hint,
            error=self.error,
            policy_refusal=self.policy_refusal,
            policy_path=self.policy_path,
            script_file=self.script_file,
            script_line=self.script_line,
            # As before the envelope, a stopped capture is checked against the products only, not the Build total.
            stopped_capture=None if self.stopped_capture is None else self.stopped_capture.message(None),
            source_accesses=self.source_accesses,
            read_files=self.read_files,
            engine_warnings=self.engine_warnings,
        )


class _WireReply(BaseModel):
    model_config = _WIRE

    version: Literal[1]
    kind: Literal["success", "failure", "unencodable"]
    success: _WireSuccess | None = None
    failure: _WireFailure | None = None
    reason: UnencodableReason | None = None


_REPLY = TypeAdapter(_WireReply)


def _dump(reply: _WireReply) -> bytes:
    return json.dumps(reply.model_dump(mode="json"), allow_nan=False, separators=(",", ":")).encode("ascii")


def unencodable_reply(reason: UnencodableReason) -> bytes:
    """The reply of a child whose evidence version 1 cannot carry."""
    return _dump(_WireReply(version=REPLY_VERSION, kind="unencodable", reason=reason))


def encode_worker_reply(message: WorkerMessage) -> bytes:
    """The envelope of one worker message. A captured value that version 1 cannot carry makes the reply
    ``unencodable``; an error without registered facts never reaches a message (``UnsupportedErrorState``)."""
    try:
        if isinstance(message, WorkerSuccess):
            reply = _WireReply(version=REPLY_VERSION, kind="success", success=_WireSuccess.of(message))
        else:
            reply = _WireReply(version=REPLY_VERSION, kind="failure", failure=_WireFailure.of(message))
    except _Unencodable as unencodable:
        return unencodable_reply(unencodable.reason)
    return _dump(reply)


def _unique_keys(pairs: list[tuple[str, object]]) -> dict[str, object]:
    document = dict(pairs)
    if len(document) != len(pairs):
        raise ReplyRefused("reply contains a duplicate key")
    return document


def _non_finite(constant: str) -> object:
    raise ReplyRefused("reply contains a non-finite number")


def _validation_reason(error: ValidationError) -> str:
    first = error.errors(include_input=False, include_context=False, include_url=False)[0]
    if any(item["type"] == "unsupported_error_type" for item in error.errors(include_input=False)):
        return "reply names an unregistered error type"
    location = ".".join(str(part) for part in first["loc"])
    kind = "missing" if first["type"] == "missing" else "malformed"
    return f"reply field {location or '<root>'} is {kind}"


def decode_worker_reply(payload: bytes, *, max_count: int | None = None) -> WorkerMessage:
    """Read one reply. Every check runs before a message is built; a refusal raises ``ReplyRefused``."""
    if len(payload) > MAX_REPLY_BYTES:
        raise ReplyRefused("reply exceeds its byte limit")
    try:
        document = json.loads(payload.decode("utf-8"), object_pairs_hook=_unique_keys, parse_constant=_non_finite)
    except (UnicodeDecodeError, json.JSONDecodeError, RecursionError) as error:
        raise ReplyRefused("reply is not a JSON document") from error
    if type(document) is not dict:
        raise ReplyRefused("reply is not a JSON object")
    version = document.get("version")
    if type(version) is not int or version != REPLY_VERSION:
        found = f"version {version}" if type(version) is int and abs(version) < 10**6 else "no integer version"
        raise ReplyRefused(f"reply has {found}; this parent reads version {REPLY_VERSION} only")
    try:
        reply = _REPLY.validate_json(payload, strict=True)
    except ValidationError as error:
        raise ReplyRefused(_validation_reason(error)) from error
    if reply.kind == "unencodable":
        if reply.reason is None or reply.success is not None or reply.failure is not None:
            raise ReplyRefused("reply field reason is malformed")
        raise ReplyRefused(f"the child could not encode its evidence: {reply.reason.value}")
    if reply.kind == "success":
        if reply.success is None or reply.failure is not None or reply.reason is not None:
            raise ReplyRefused("reply field success is missing")
        return reply.success.message(max_count)
    if reply.failure is None or reply.success is not None or reply.reason is not None:
        raise ReplyRefused("reply field failure is missing")
    return reply.failure.worker_message(max_count)
