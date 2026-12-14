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
than a fixed ``datetime.timezone`` and every other value cannot cross. Strings cross as JSON strings, including lone
surrogates (``os.fsdecode``, ``surrogateescape``), which the writer escapes and ``json.loads`` restores.

The parent parses a reply once with ``json.loads``. A reply larger than ``MAX_REPLY_BYTES``, with a duplicate key, a
non-finite number, an integer above the parser's digit limit, an unknown field or tag, a missing field or an
unregistered error class is refused before any message is built; the refusal reason names schema fields and positions
only, never reply content.
"""

from __future__ import annotations

import base64
import binascii
import dataclasses
import json
from collections.abc import Callable
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from enum import StrEnum
from typing import Annotated, Literal
from uuid import UUID

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    StrictBool,
    StrictStr,
    TypeAdapter,
    ValidationError,
    model_validator,
)

from datamimic_ce.authoring.adapters.worker_messages import (
    UNSUPPORTED_ERROR_TYPE,
    CapturedRows,
    DomainErrorFacts,
    EngineWarning,
    ErrorChain,
    ExternalCauseFacts,
    LocationFacts,
    MemstoreProducer,
    MemstoreSourceBinding,
    NativeCauseFacts,
    ProductBudget,
    UserErrorFacts,
    ValidationErrorFacts,
    WorkerFailure,
    WorkerMessage,
    WorkerSuccess,
    check_error_chain,
    validated_capture_rows,
    validated_worker_success,
)
from datamimic_ce.authoring.domain.capture import MAX_CAPTURE_DEPTH, CapturedObjectId, SmokeExportCapture
from datamimic_ce.authoring.domain.common import NonEmptyStrictStr, NonNegativeStrictInt, PositiveStrictInt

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


def _decode_list(content: JsonValue) -> list[JsonValue]:
    if type(content) is not list:
        raise _malformed_value()
    return content


def _decode_tuple(content: JsonValue, depth: int) -> object:
    return tuple(_decode_value(item, depth + 1) for item in _decode_list(content))


def _decode_object(content: JsonValue, depth: int) -> object:
    if type(content) is not dict or len(content) != 1 or not next(iter(content)).startswith("$"):
        raise _malformed_value()
    return {key: _decode_value(item, depth + 1) for key, item in content.items()}


def _decode_date(content: JsonValue, depth: int) -> object:
    fields = _decode_list(content)
    if len(fields) != 3:
        raise _malformed_value()
    return date(*(_int(item) for item in fields))


# One decoder per tag: a tag without an entry is refused, never read as another type.
_TAG_DECODERS: dict[str, Callable[[JsonValue, int], object]] = {
    "$tuple": _decode_tuple,
    "$object": _decode_object,
    "$bytes": lambda content, depth: base64.b64decode(_decode_text(content), validate=True),
    "$decimal": lambda content, depth: Decimal(_decode_text(content)),
    "$date": _decode_date,
    "$datetime": lambda content, depth: _decode_datetime(content),
    "$uuid": lambda content, depth: UUID(_decode_text(content)),
    "$oid": lambda content, depth: CapturedObjectId(value=_decode_text(content)),
}


def _decode_value(value: JsonValue, depth: int = 0) -> object:
    if depth > MAX_CAPTURE_DEPTH:
        raise ReplyRefused("captured value exceeds its depth budget")
    if type(value) is list:
        return [_decode_value(item, depth + 1) for item in value]
    if type(value) is dict:
        if len(value) == 1:
            tag = next(iter(value))
            if tag.startswith("$"):
                decoder = _TAG_DECODERS.get(tag)
                if decoder is None:
                    raise _malformed_value()
                try:
                    return decoder(value[tag], depth)
                except ReplyRefused:
                    raise
                except (binascii.Error, InvalidOperation, OverflowError, TypeError, ValueError) as error:
                    raise _malformed_value() from error
        return {key: _decode_value(item, depth + 1) for key, item in value.items()}
    return value


def _encode_rows(captured: CapturedRows) -> dict[str, tuple[JsonValue, ...]]:
    return {name: tuple(_encode_value(row) for row in rows) for name, rows in captured.items()}


# ---------------------------------------------------------------------------------------------------------------------
# Wire models
# ---------------------------------------------------------------------------------------------------------------------

# The parent validates the json.loads document once. JSON has arrays and strings where the models hold tuples and
# enums, so the models are not strict as a whole; every scalar field is a Strict type instead.
_WIRE = ConfigDict(extra="forbid", frozen=True)


class _WireSmokeExport(BaseModel):
    model_config = _WIRE

    requested: StrictBool
    applicable_exporters: NonNegativeStrictInt
    attempted_exporters: NonNegativeStrictInt
    failed_exporters: NonNegativeStrictInt

    @classmethod
    def of(cls, smoke: SmokeExportCapture) -> _WireSmokeExport:
        return cls(
            requested=smoke.requested,
            applicable_exporters=smoke.applicable_exporters,
            attempted_exporters=smoke.attempted_exporters,
            failed_exporters=smoke.failed_exporters,
        )

    def capture(self) -> SmokeExportCapture:
        return SmokeExportCapture(
            requested=self.requested,
            applicable_exporters=self.applicable_exporters,
            attempted_exporters=self.attempted_exporters,
            failed_exporters=self.failed_exporters,
        )


class _WireSuccess(BaseModel):
    model_config = _WIRE

    captured: dict[NonEmptyStrictStr, tuple[JsonValue, ...]]
    budgets: tuple[ProductBudget, ...]
    smoke_diagnostics: tuple[dict[StrictStr, JsonValue], ...]
    smoke_export: _WireSmokeExport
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
            smoke_export=_WireSmokeExport.of(message.smoke_export),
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
                smoke_export=self.smoke_export.capture(),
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
    policy_refusal: StrictBool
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

    def worker_message(self) -> WorkerFailure:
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


class _SuccessReply(BaseModel):
    model_config = _WIRE

    version: Literal[1]
    kind: Literal["success"]
    success: _WireSuccess


class _FailureReply(BaseModel):
    model_config = _WIRE

    version: Literal[1]
    kind: Literal["failure"]
    failure: _WireFailure


class _UnencodableReply(BaseModel):
    model_config = _WIRE

    version: Literal[1]
    kind: Literal["unencodable"]
    reason: UnencodableReason


_Reply = Annotated[_SuccessReply | _FailureReply | _UnencodableReply, Field(discriminator="kind")]
_REPLY: TypeAdapter[_SuccessReply | _FailureReply | _UnencodableReply] = TypeAdapter(_Reply)


def _dump(reply: _SuccessReply | _FailureReply | _UnencodableReply) -> bytes:
    return json.dumps(reply.model_dump(mode="json"), allow_nan=False, separators=(",", ":")).encode("ascii")


def unencodable_reply(reason: UnencodableReason) -> bytes:
    """The reply of a child whose evidence version 1 cannot carry."""
    return _dump(_UnencodableReply(version=REPLY_VERSION, kind="unencodable", reason=reason))


def encode_worker_reply(message: WorkerMessage) -> bytes:
    """The envelope of one worker message. A captured value that version 1 cannot carry makes the reply
    ``unencodable``; an error without registered facts never reaches a message (``UnsupportedErrorState``)."""
    reply: _SuccessReply | _FailureReply
    try:
        if isinstance(message, WorkerSuccess):
            reply = _SuccessReply(version=REPLY_VERSION, kind="success", success=_WireSuccess.of(message))
        else:
            reply = _FailureReply(version=REPLY_VERSION, kind="failure", failure=_WireFailure.of(message))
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


_REPLY_KINDS = frozenset({"success", "failure", "unencodable"})


def _model_field_names() -> frozenset[str]:
    """The names the reply schema itself defines; any other text in an error location came from the reply."""
    models: tuple[type[BaseModel], ...] = (
        _SuccessReply,
        _FailureReply,
        _UnencodableReply,
        _WireSuccess,
        _WireFailure,
        _WireSmokeExport,
        LocationFacts,
        ValidationErrorFacts,
        UserErrorFacts,
        DomainErrorFacts,
        NativeCauseFacts,
        ExternalCauseFacts,
    )
    names = {name for model in models for name in model.model_fields}
    for record in (ProductBudget, MemstoreSourceBinding, MemstoreProducer, EngineWarning):
        names |= {field.name for field in dataclasses.fields(record)}
    # Discriminator tags of the reply and of an error fact, and pydantic's marker for a dictionary key.
    return frozenset(names | _REPLY_KINDS | {"user", "domain", "native", "external", "[key]"})


_SCHEMA_NAMES = _model_field_names()


class _ReplyIssue(StrEnum):
    INVALID_TAG = "union_tag_invalid"
    MISSING_TAG = "union_tag_not_found"
    MISSING_FIELD = "missing"


def _validation_reason(error: ValidationError) -> str:
    """A structural reason: schema field names and positions only, never a key or a value of the reply."""
    errors = error.errors(include_input=False, include_context=False, include_url=False)
    if any(item["type"] == UNSUPPORTED_ERROR_TYPE for item in errors):
        return "reply names an unregistered error type"
    first = errors[0]
    try:
        issue = _ReplyIssue(first["type"])
    except ValueError:
        issue = None
    parts = first["loc"]
    if not parts and issue in (_ReplyIssue.INVALID_TAG, _ReplyIssue.MISSING_TAG):
        return f"reply field kind is {'missing' if issue is _ReplyIssue.MISSING_TAG else 'malformed'}"
    # The first part repeats the reply kind that selected the model; the field path starts after it.
    if parts and parts[0] in _REPLY_KINDS:
        parts = parts[1:]
    location = ".".join(str(part) if isinstance(part, int) or part in _SCHEMA_NAMES else "*" for part in parts)
    kind = "missing" if issue is _ReplyIssue.MISSING_FIELD else "malformed"
    return f"reply field {location or '<root>'} is {kind}"


def decode_worker_reply(payload: bytes, *, max_count: int | None = None) -> WorkerMessage:
    """Read one reply, parsed once. Every check runs before a message is built; a refusal raises ``ReplyRefused``
    with a structural reason that never repeats reply content."""
    if len(payload) > MAX_REPLY_BYTES:
        raise ReplyRefused("reply exceeds its byte limit")
    try:
        document = json.loads(payload.decode("utf-8"), object_pairs_hook=_unique_keys, parse_constant=_non_finite)
    except ReplyRefused:
        raise
    except (UnicodeDecodeError, json.JSONDecodeError, RecursionError) as error:
        raise ReplyRefused("reply is not a JSON document") from error
    except ValueError as error:
        # The only other refusal of json.loads: an integer above the interpreter's digit limit.
        raise ReplyRefused("reply contains an integer above the parser's digit limit") from error
    if type(document) is not dict:
        raise ReplyRefused("reply is not a JSON object")
    version = document.get("version")
    if type(version) is not int or version != REPLY_VERSION:
        raise ReplyRefused(f"reply version is not supported; this parent reads version {REPLY_VERSION} only")
    try:
        reply = _REPLY.validate_python(document)
    except ValidationError as error:
        raise ReplyRefused(_validation_reason(error)) from error
    if isinstance(reply, _UnencodableReply):
        raise ReplyRefused(f"the child could not encode its evidence: {reply.reason.value}")
    try:
        if isinstance(reply, _SuccessReply):
            return reply.success.message(max_count)
        return reply.failure.worker_message()
    except ReplyRefused:
        raise
    except ValueError as error:
        # The typed fields validated; what remains are capture values and provenance that do not agree.
        raise ReplyRefused("reply capture evidence is inconsistent") from error
