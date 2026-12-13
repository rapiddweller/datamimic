# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

"""Passive v1 packets for one generate chunk and its result.

The envelope is UTF-8 JSON. After byte and JSON framing checks,
``protocol_version`` selects the schema before any other field is validated. The encoder uses
schema order for records and preserves insertion order in retained data.

Inside a value map, JSON primitives and arrays carry ordinary values. A
singleton ``$`` map selects a closed value tag; ``$object`` escapes a literal
map of that shape. A row itself is always a map, independent of its key names.

The codec neither resolves references nor constructs runtime objects or exceptions.
Descriptor, configuration and snapshot references name entries in run-private
manifests, not imports or paths for the codec to open. The framing caller must
apply its byte budget before reading a packet; the codec checks it again.
"""

from __future__ import annotations

import base64
import binascii
import json
import math
import re
from collections.abc import Hashable, Iterable
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal, InvalidOperation
from enum import StrEnum
from types import MappingProxyType
from typing import Annotated, Literal, TypeVar
from uuid import UUID

from bson import ObjectId
from bson.errors import InvalidId
from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    InstanceOf,
    PlainSerializer,
    SerializationInfo,
    TypeAdapter,
    ValidationError,
    ValidationInfo,
    model_validator,
)
from pydantic_core import PydanticCustomError, PydanticSerializationError

from datamimic_ce.errors import DomainErrorCode, ErrorCode, IssueCode

PROTOCOL_VERSION: Literal[1] = 1
_VERSION_FIELD = "protocol_version"
_TAG_CLIENT = "$client"
_TAG_OBJECT = "$object"
_TAG_TUPLE = "$tuple"
_TAG_BYTES = "$bytes"
_TAG_DECIMAL = "$decimal"
_TAG_DATE = "$date"
_TAG_DATETIME = "$datetime"
_TAG_TIME = "$time"
_TAG_TIMEDELTA = "$timedelta"
_TAG_UUID = "$uuid"
_TAG_OID = "$oid"
_NON_FINITE_DECIMAL = "non_finite_decimal"
_MAX_DEPTH = 48
_MAX_INTEGER_DIGITS = 512  # Independent of CPython's configurable integer parser limit.
_MAX_INTEGER = 10**_MAX_INTEGER_DIGITS - 1
_MICROSECOND = timedelta(microseconds=1)
_SURROGATE_PAIR = re.compile(r"[\ud800-\udbff][\udc00-\udfff]")


class PacketRefused(ValueError):
    """A structural refusal. The message never includes packet keys or values."""


@dataclass(frozen=True)
class WireLimits:
    """Budgets selected by the transport caller; v1 does not set deployment defaults."""

    max_bytes: int
    max_items: int

    def __post_init__(self) -> None:
        if (
            type(self.max_bytes) is not int
            or type(self.max_items) is not int
            or min(self.max_bytes, self.max_items) < 1
        ):
            raise ValueError("wire budgets must be positive integers")


@dataclass(frozen=True)
class RequestReferences:
    """Known IDs from the host registry and this run's typed manifests."""

    descriptors: frozenset[str]
    properties: frozenset[str]
    profiles: frozenset[str] = frozenset()
    rdbms_configs: frozenset[str] = frozenset()
    mongodb_configs: frozenset[str] = frozenset()
    symbols: frozenset[str] = frozenset()
    components: frozenset[str] = frozenset()
    component_states: frozenset[tuple[str, str]] = frozenset()
    identifier_states: frozenset[str] = frozenset()
    demographic_states: frozenset[str] = frozenset()


@dataclass
class _Packing:
    limits: WireLimits
    # Retain the references throughout encoding. Repeated mutable values cannot
    # cross implicitly: the checkpoint must handle them as explicit references.
    mutable: dict[int, object] = field(default_factory=dict)

    def container(self, value: dict | list | tuple) -> None:
        _check_items(len(value), self.limits)
        if type(value) is not tuple:
            if id(value) in self.mutable:
                raise PacketRefused("packet contains a shared or cyclic mutable value")
            self.mutable[id(value)] = value


def _check_items(length: int, limits: WireLimits) -> None:
    if length > limits.max_items:
        raise PacketRefused("packet exceeds its container item limit")


def _check_depth(depth: int) -> None:
    if depth > _MAX_DEPTH:
        raise PacketRefused("packet exceeds its nesting limit")


def _pack_map(value: dict[str, object], packing: _Packing, depth: int) -> dict[str, object]:
    _check_depth(depth)
    if type(value) is not dict:
        raise PacketRefused("packet contains an unsupported value map")
    packing.container(value)
    if any(type(key) is not str for key in value):
        raise PacketRefused("packet contains a non-string value-map key")
    return {key: _pack(item, packing, depth + 1) for key, item in value.items()}


def _pack(value: object, packing: _Packing, depth: int) -> object:
    _check_depth(depth)
    if type(value) is ClientRef:
        binding = ClientRef.model_validate(value)
        return {_TAG_CLIENT: {"scope": binding.scope, "token": binding.token}}
    if value is None or type(value) is bool or type(value) is str or type(value) is int or type(value) is float:
        return value
    if type(value) is dict:
        packed = _pack_map(value, packing, depth)
        if len(packed) == 1 and next(iter(packed)).startswith("$"):
            return {_TAG_OBJECT: packed}
        return packed
    if type(value) is list:
        packing.container(value)
        return [_pack(item, packing, depth + 1) for item in value]
    if type(value) is tuple:
        packing.container(value)
        return {_TAG_TUPLE: [_pack(item, packing, depth + 1) for item in value]}
    if type(value) is bytes:
        return {_TAG_BYTES: base64.b64encode(value).decode("ascii")}
    if type(value) is Decimal:
        if not value.is_finite():
            raise PacketRefused("packet contains a non-finite number")
        return {_TAG_DECIMAL: str(value)}
    if type(value) is date:
        return {_TAG_DATE: value.isoformat()}
    if type(value) is datetime or type(value) is time:
        zone = value.tzinfo
        if zone is not None and type(zone) is not timezone:
            raise PacketRefused("packet contains a time zone other than a fixed offset")
        tag = _TAG_DATETIME if type(value) is datetime else _TAG_TIME
        offset = None if zone is None else zone.utcoffset(None) // _MICROSECOND
        name = None if zone is None else zone.tzname(None)
        return {tag: [value.replace(tzinfo=None).isoformat(), value.fold, offset, name]}
    if type(value) is timedelta:
        return {_TAG_TIMEDELTA: [value.days, value.seconds, value.microseconds]}
    if type(value) is UUID:
        return {_TAG_UUID: str(value)}
    if type(value) is ObjectId:
        return {_TAG_OID: str(value)}
    raise PacketRefused("packet contains an unsupported value type")


def _read_text(value: object) -> str:
    if type(value) is not str:
        raise ValueError
    return value


def _read_temporal(tag: str, fields: object) -> time | datetime:
    if type(fields) is not list or len(fields) != 4:
        raise ValueError
    text, fold, offset, name = fields
    if type(fold) is not int or fold not in (0, 1):
        raise ValueError
    local_time = _read_text(text)
    value = datetime.fromisoformat(local_time) if tag == _TAG_DATETIME else time.fromisoformat(local_time)
    if value.tzinfo is not None or (offset is None) != (name is None):
        raise ValueError
    zone = None
    if offset is not None:
        if type(offset) is not int:
            raise ValueError
        zone = timezone(timedelta(microseconds=offset), _read_text(name))
    return value.replace(fold=fold, tzinfo=zone)


def _unpack_map(value: dict[str, object]) -> dict[str, object]:
    return {key: _unpack(item) for key, item in value.items()}


def _unpack(value: object) -> object:
    if type(value) is list:
        return [_unpack(item) for item in value]
    if type(value) is not dict:
        return value
    if len(value) == 1:
        tag = next(iter(value))
        if tag.startswith("$"):
            return _unpack_tag(tag, value[tag])
    return _unpack_map(value)


def _unpack_tag(tag: str, content: object) -> object:
    if tag == _TAG_CLIENT:
        if type(content) is dict:
            return ClientRef.model_validate(content)
        raise ValueError
    if tag == _TAG_OBJECT:
        if type(content) is dict and len(content) == 1 and next(iter(content)).startswith("$"):
            return _unpack_map(content)
        raise ValueError
    if tag == _TAG_TUPLE and type(content) is list:
        return tuple(_unpack(item) for item in content)
    if tag == _TAG_BYTES:
        return base64.b64decode(_read_text(content), validate=True)
    if tag == _TAG_DECIMAL:
        number = Decimal(_read_text(content))
        if not number.is_finite():
            raise PydanticCustomError(_NON_FINITE_DECIMAL, "non-finite decimal")
        return number
    if tag == _TAG_DATE:
        return date.fromisoformat(_read_text(content))
    if tag in (_TAG_DATETIME, _TAG_TIME):
        return _read_temporal(tag, content)
    if tag == _TAG_TIMEDELTA and type(content) is list and len(content) == 3:
        days, seconds, micros = content
        if all(type(item) is int for item in content) and 0 <= seconds < 86400 and 0 <= micros < 1_000_000:
            return timedelta(days=days, seconds=seconds, microseconds=micros)
    if tag == _TAG_UUID:
        return UUID(_read_text(content))
    if tag == _TAG_OID:
        text = _read_text(content)
        if len(text) == 24:
            return ObjectId(text)
    raise ValueError


def _read_values(value: object, info: ValidationInfo) -> object:
    if type(value) is not dict or any(type(key) is not str for key in value):
        raise ValueError("value map must be a plain dictionary with string keys")
    if not isinstance(info.context, WireLimits):
        return value
    try:
        return _unpack_map(value)
    except PydanticCustomError:
        raise
    except (binascii.Error, InvalidId, InvalidOperation, OverflowError, ValueError) as error:
        raise ValueError("malformed tagged value") from error


def _write_values(value: dict[str, object], info: SerializationInfo) -> dict[str, object]:
    assert isinstance(info.context, _Packing)
    return _pack_map(value, info.context, 0)


# A schema field such as a row is always a map. Only its values have tags.
# InstanceOf preserves map identity, including aliases across separate fields.
_Values = Annotated[
    InstanceOf[dict[str, object]],
    BeforeValidator(_read_values),
    PlainSerializer(_write_values),
]
_Text = Annotated[str, Field(min_length=1)]
_Count = Annotated[int, Field(ge=0)]
_Positive = Annotated[int, Field(gt=0)]
_Path = Annotated[list[_Count], Field(min_length=1)]
_NamespaceScope = Literal["setup", "namespace", "generator"]


class _Record(BaseModel):
    model_config = ConfigDict(
        extra="forbid", strict=True, frozen=True, revalidate_instances="always", allow_inf_nan=False
    )


class DescriptorRef(_Record):
    snapshot_ref: _Text
    logical_stack: Annotated[list[_Text], Field(min_length=1)]
    statement_path: _Path
    statement_kind: Literal["generate", "iterate"]
    statement_name: _Text
    sha256: Annotated[str, Field(min_length=64, max_length=64, pattern=r"^[0-9a-f]{64}$")]
    properties_ref: _Text
    profiles_ref: _Text | None
    runtime_environment: Literal["development", "production"]


class ChunkIdentity(_Record):
    task_id: _Text
    plan_id: _Text
    worker_id: _Positive


class Invocation(_Record):
    chunk: ChunkIdentity
    total_count: _Positive
    worker_count: _Positive
    start: _Count
    stop: _Count
    page_size: _Positive

    @model_validator(mode="after")
    def _check_chunk(self) -> Invocation:
        if self.chunk.worker_id > self.worker_count:
            raise ValueError("worker outside plan")
        # The legacy planner gives surplus workers a descending tail range.
        # Preserve the assigned coordinates; the codec does not plan work.
        stride = (self.total_count + self.worker_count - 1) // self.worker_count
        if (self.start, self.stop) != (
            (self.chunk.worker_id - 1) * stride,
            min(self.chunk.worker_id * stride, self.total_count),
        ):
            raise ValueError("range does not match plan")
        return self


class SetupDefaults(_Record):
    descriptor_dir: _Text
    separator: _Text
    line_separator: _Text
    encoding: _Text
    locale: _Text
    dataset: str
    variable_prefix: str
    variable_suffix: str
    source_scripted: bool | None
    use_mp: bool | None
    num_process: _Positive | None
    test_mode: bool
    report_logging: bool
    within_generate: bool


_RootStream = Literal["fresh", "absent"]
_ABSENT_STREAM: _RootStream = "absent"


class RunRandomness(_Record):
    seed: int | None
    entropy_hex: Annotated[str, Field(min_length=64, max_length=64, pattern=r"^[0-9a-f]{64}$")]
    derivation_version: Annotated[int, Field(ge=1, le=1)]
    root_stream: _RootStream
    call_stream: Literal["absent"]
    step_key: str | None
    generator_key: str | None

    @model_validator(mode="after")
    def _check_root_stream(self) -> RunRandomness:
        if (self.seed is None) != (self.root_stream == _ABSENT_STREAM):
            raise ValueError("stream initialization does not match seed")
        return self


class SourceLength(_Record):
    source: str | None
    selector: str | None
    type_name: str | None
    length: _Count


class RetainedProduct(_Record):
    name: _Text
    rows: list[_Values]


class MemstoreSnapshot(_Record):
    name: _Text
    products: list[RetainedProduct]

    @model_validator(mode="after")
    def _unique_products(self) -> MemstoreSnapshot:
        _require_unique(product.name for product in self.products)
        return self


_ClientKind = Literal["rdbms", "mongodb"]
_RDBMS: _ClientKind = "rdbms"


class ClientConfigRef(_Record):
    token: _Count
    kind: _ClientKind
    config_ref: _Text


class ClientRef(_Record):
    scope: _NamespaceScope
    token: _Count


class ClientBinding(_Record):
    name: _Text
    client: ClientRef


class SymbolBinding(_Record):
    kind: Literal["symbol"]
    name: _Text
    symbol_id: _Text
    arguments: _Values


class MtCheckpoint(_Record):
    kind: Literal["python_mt19937_v3"]
    words: Annotated[list[Annotated[int, Field(ge=0, le=2**32 - 1)]], Field(min_length=624, max_length=624)]
    index: Annotated[int, Field(ge=0, le=624)]
    gauss_spare: float | None


class SequencePage(_Record):
    skip: _Count
    limit: _Count
    current: int
    end: int


class SequenceReservation(_Record):
    kind: Literal["sequence_reservation_v1"]
    plan_id: _Text
    block_start: int
    reserved_count: _Positive
    page: SequencePage | None

    @model_validator(mode="after")
    def _check_cursor(self) -> SequenceReservation:
        if self.page is not None:
            first = self.block_start + self.page.skip
            end = min(first + self.page.limit, self.block_start + self.reserved_count)
            # A page wholly after the reservation is exhausted from the start.
            if self.page.end != end or not first <= self.page.current <= max(first, end):
                raise ValueError("cursor is outside its reserved sequence page")
        return self


class RegisteredStateRef(_Record):
    kind: Literal["registered_state_ref_v1"]
    state_ref: _Text


_ComponentState = Annotated[MtCheckpoint | SequenceReservation | RegisteredStateRef, Field(discriminator="kind")]


class ComponentSnapshot(_Record):
    component_id: _Text
    definition_ref: _Text
    definition_path: _Path
    cache_binding: _Text | None
    arguments: _Values
    state: _ComponentState | None


class ContextCheckpoint(_Record):
    defaults: SetupDefaults
    randomness: RunRandomness
    properties: _Values
    globals: _Values
    namespace: _Values
    namespace_bindings: list[SymbolBinding]
    source_lengths: list[SourceLength]
    memstores: list[MemstoreSnapshot]
    clients: list[ClientConfigRef]
    current_clients: list[ClientBinding]
    components: list[ComponentSnapshot]
    identifier_state_ref: _Text | None
    demographic_state_ref: _Text | None

    @model_validator(mode="after")
    def _check_links(self) -> ContextCheckpoint:
        _require_unique(entry.token for entry in self.clients)
        _require_unique(entry.name for entry in self.current_clients)
        _require_unique(entry.name for entry in self.memstores)
        _require_unique(entry.cache_binding for entry in self.components if entry.cache_binding is not None)
        _require_unique((entry.source, entry.selector, entry.type_name) for entry in self.source_lengths)
        _require_unique([*self.namespace, *(binding.name for binding in self.namespace_bindings)])
        tokens = {entry.token for entry in self.clients}
        setup_values = [
            self.properties,
            self.globals,
            self.namespace,
            *(entry.client for entry in self.current_clients),
            *(row for store in self.memstores for product in store.products for row in product.rows),
        ]
        _check_client_refs(setup_values, "setup", tokens)
        _check_client_refs((symbol.arguments for symbol in self.namespace_bindings), "namespace", tokens)
        _check_client_refs((component.arguments for component in self.components), "generator", tokens)
        return self


class GenerateRequest(_Record):
    kind: Literal["generate_chunk"]
    descriptor: DescriptorRef
    invocation: Invocation
    checkpoint: ContextCheckpoint


class ExportReceipt(_Record):
    product_name: _Text
    export_uri: _Text | None
    targets: list[_Text]
    worker_ids: Annotated[list[_Positive], Field(min_length=1)]

    @model_validator(mode="after")
    def _check_order(self) -> ExportReceipt:
        if self.targets != sorted(set(self.targets)) or self.worker_ids != sorted(set(self.worker_ids)):
            raise ValueError("export targets and worker IDs must be sorted and unique")
        return self


class SuccessResult(_Record):
    kind: Literal["success"]
    chunk: ChunkIdentity
    products: list[RetainedProduct]
    produced_count: _Count
    exports: list[ExportReceipt]

    @model_validator(mode="after")
    def _check_exports(self) -> SuccessResult:
        _require_unique(product.name for product in self.products)
        _require_unique((receipt.product_name, receipt.export_uri, tuple(receipt.targets)) for receipt in self.exports)
        if any(receipt.worker_ids != [self.chunk.worker_id] for receipt in self.exports):
            raise ValueError("export receipt is for another worker")
        if any(_client_refs(row for product in self.products for row in product.rows)):
            raise ValueError("result rows cannot contain client references")
        return self


class LocationFacts(_Record):
    element_tag: _Text
    attribute: _Text | None
    descriptor_path: _Text | None
    line: _Positive | None
    column: _Count | None
    include_chain: list[_Text]


class PlainErrorFactory(_Record):
    id: Literal[
        "user_value",
        "user_runtime",
        "invalid_source",
        "missing_source",
        "include",
        "missing_include",
        "missing_descriptor",
        "datetime_conversion",
        "entity_init",
        "rule_evaluation",
        "export_config",
        "condition_evaluation",
        "client_config",
        "task_config",
        "operation",
        "runtime_config",
    ]


class MissingMemstoreFactory(_Record):
    id: Literal["missing_memstore_product"]
    product_type: str | None


class InvalidDatasetFactory(_Record):
    id: Literal["invalid_dataset"]
    dataset: str | None


class GeneratorConfigFactory(_Record):
    id: Literal["generator_config"]
    constructor_reason: str | None


class ValidationDetail(_Record):
    loc: list[str | int]
    type: str
    msg: str


class ParserValidationFactory(_Record):
    id: Literal["parser_validation"]
    validation_errors: list[ValidationDetail]


class DomainErrorFactory(_Record):
    id: Literal["domain"]
    path: str
    request_hash: str
    details: _Values | None


class InvalidLocaleFactory(_Record):
    id: Literal["invalid_locale"]
    path: str
    request_hash: str
    details: _Values | None
    locale: str | None


_FACTORY_DISCRIMINATOR = "id"
_FactoryFacts = Annotated[
    PlainErrorFactory
    | MissingMemstoreFactory
    | InvalidDatasetFactory
    | GeneratorConfigFactory
    | ParserValidationFactory
    | DomainErrorFactory
    | InvalidLocaleFactory,
    Field(discriminator=_FACTORY_DISCRIMINATOR),
]
_FACTORY_CODES = MappingProxyType(
    {
        "invalid_source": ErrorCode.INVALID_SOURCE,
        "missing_source": ErrorCode.INVALID_SOURCE,
        "missing_memstore_product": ErrorCode.INVALID_SOURCE,
        "include": ErrorCode.INCLUDE_ERROR,
        "missing_include": ErrorCode.INCLUDE_ERROR,
        "missing_descriptor": ErrorCode.PARSER_VALIDATION,
        "parser_validation": ErrorCode.PARSER_VALIDATION,
        "invalid_dataset": ErrorCode.INVALID_DATASET,
        "invalid_locale": ErrorCode.INVALID_LOCALE,
        "datetime_conversion": ErrorCode.DATETIME_CONVERSION_FAILED,
        "entity_init": ErrorCode.ENTITY_INIT_FAILED,
        "rule_evaluation": ErrorCode.RULE_EVAL_FAILED,
        "export_config": ErrorCode.EXPORT_CONFIG,
        "generator_config": ErrorCode.GENERATOR_CONFIG,
        "condition_evaluation": ErrorCode.CONDITION_EVAL_FAILED,
        "client_config": ErrorCode.CLIENT_CONFIG,
        "task_config": ErrorCode.TASK_CONFIG,
        "operation": ErrorCode.OPERATION_ERROR,
        "runtime_config": ErrorCode.RUNTIME_CONFIG,
    }
)


class DiagnosticFacts(_Record):
    kind: Literal["diagnostic"]
    code: Annotated[ErrorCode, Field(strict=False)] | Annotated[DomainErrorCode, Field(strict=False)] | None
    issue_code: Annotated[IssueCode, Field(strict=False)] | None
    location: LocationFacts | None
    message: _Text
    hint: _Text | None
    factory: _FactoryFacts
    build_reason: str | None
    build_remediation: str | None

    @model_validator(mode="after")
    def _check_identity(self) -> DiagnosticFacts:
        expected = _FACTORY_CODES.get(self.factory.id)
        if expected is not None and expected is not self.code:
            raise ValueError("factory identity does not match the error code")
        if isinstance(self.factory, DomainErrorFactory | InvalidLocaleFactory):
            if (
                self.code is None
                or self.issue_code is not None
                or self.location is not None
                or self.build_reason is not None
                or self.build_remediation is not None
            ):
                raise ValueError("domain diagnostic has incompatible facts")
            if self.factory.details is not None and any(_client_refs((self.factory.details,))):
                raise ValueError("domain diagnostic cannot contain client references")
        elif isinstance(self.code, DomainErrorCode):
            raise ValueError("user diagnostic cannot carry a domain code")
        return self


class ExternalCauseFacts(_Record):
    kind: Literal["external"]
    type_names: Annotated[list[_Text], Field(min_length=1, max_length=16)]


class DefectFacts(_Record):
    kind: Literal["defect"]
    cause: ExternalCauseFacts


class FailureResult(_Record):
    kind: Literal["failure"]
    chunk: ChunkIdentity
    error: Annotated[DiagnosticFacts | DefectFacts, Field(discriminator="kind")]
    causes: Annotated[
        list[Annotated[DiagnosticFacts | ExternalCauseFacts, Field(discriminator="kind")]], Field(max_length=31)
    ]

    @model_validator(mode="after")
    def _check_cause_order(self) -> FailureResult:
        if isinstance(self.error, DefectFacts) and self.causes:
            raise ValueError("a defect carries only passive cause names")
        if any(isinstance(cause, ExternalCauseFacts) for cause in self.causes[:-1]):
            raise ValueError("an external cause ends the diagnostic chain")
        return self


class RefusedResult(_Record):
    kind: Literal["refused"]
    chunk: ChunkIdentity
    reason: Literal["unsupported_value", "unsupported_checkpoint", "unsupported_error", "result_limit"]


GenerateResult = SuccessResult | FailureResult | RefusedResult
_Result = Annotated[GenerateResult, Field(discriminator="kind")]
_REQUEST: TypeAdapter[GenerateRequest] = TypeAdapter(GenerateRequest)
_RESULT: TypeAdapter[GenerateResult] = TypeAdapter(_Result)
_Packet = TypeVar("_Packet", GenerateRequest, GenerateResult)


def _require_unique(entries: Iterable[Hashable]) -> None:
    seen: set[Hashable] = set()
    for entry in entries:
        if entry in seen:
            raise ValueError("duplicate entry")
        seen.add(entry)


def _client_refs(values: Iterable[object]) -> Iterable[ClientRef]:
    # Native maps can be shared or cyclic before the encoder checks them. Visit
    # each container once here; packing still refuses mutable aliases.
    seen: set[int] = set()
    pending = [iter(values)]
    while pending:
        for value in pending[-1]:
            if type(value) is ClientRef:
                yield value
            if id(value) not in seen and (type(value) is dict or type(value) is list or type(value) is tuple):
                seen.add(id(value))
                pending.append(iter(value.values() if type(value) is dict else value))
                break
        else:
            pending.pop()


def _check_client_refs(values: Iterable[object], scope: _NamespaceScope, tokens: set[int]) -> None:
    if any(ref.scope != scope or ref.token not in tokens for ref in _client_refs(values)):
        raise ValueError("unknown client token or incorrect client graph scope")


class _DuplicateObject:
    def __init__(self, document: dict[str, object], repeated_version: bool) -> None:
        self.document = document
        self.repeated_version = repeated_version


class _OversizedInteger:
    pass


def _unique_object(pairs: list[tuple[str, object]]) -> dict[str, object] | _DuplicateObject:
    packet = dict(pairs)
    if len(packet) == len(pairs):
        return packet
    return _DuplicateObject(packet, sum(key == _VERSION_FIELD for key, _ in pairs) > 1)


def _read_int(text: str) -> int | _OversizedInteger:
    if len(text.removeprefix("-")) > _MAX_INTEGER_DIGITS:
        return _OversizedInteger()
    return int(text)


def _check_tree(value: object, limits: WireLimits, depth: int = 0) -> None:
    _check_depth(depth)
    if isinstance(value, _DuplicateObject):
        raise PacketRefused("packet contains a duplicate key")
    if isinstance(value, _OversizedInteger) or (type(value) is int and abs(value) > _MAX_INTEGER):
        raise PacketRefused("packet contains an integer above its digit limit")
    if type(value) is float and not math.isfinite(value):
        raise PacketRefused("packet contains a non-finite number")
    # JSON combines an adjacent surrogate pair into one code point. A
    # Python string that explicitly stores the two code points is distinct.
    if isinstance(value, str) and not value.isascii() and _SURROGATE_PAIR.search(value):
        raise PacketRefused("packet contains a string with adjacent surrogate code points")
    if type(value) is list:
        _check_items(len(value), limits)
        for item in value:
            _check_tree(item, limits, depth + 1)
    if type(value) is dict:
        _check_items(len(value), limits)
        for key, item in value.items():
            _check_tree(key, limits, depth + 1)
            _check_tree(item, limits, depth + 1)


def _check_version(protocol_version: object) -> None:
    if type(protocol_version) is not int or protocol_version != PROTOCOL_VERSION:
        raise PacketRefused("packet version is not supported; this codec reads version 1 only")


def _read_packet(payload: bytes, limits: WireLimits) -> dict[str, object]:
    if type(payload) is not bytes:
        raise PacketRefused("packet is not bytes")
    if len(payload) > limits.max_bytes:
        raise PacketRefused("packet exceeds its byte limit")
    try:
        packet = json.loads(payload.decode("utf-8"), object_pairs_hook=_unique_object, parse_int=_read_int)
    except (ValueError, RecursionError):
        raise PacketRefused("packet is not a UTF-8 JSON document") from None
    if isinstance(packet, _DuplicateObject):
        if not packet.repeated_version:
            _check_version(packet.document.get(_VERSION_FIELD))
        raise PacketRefused("packet contains a duplicate key")
    if type(packet) is not dict:
        raise PacketRefused("packet is not a JSON object")
    _check_version(packet.get(_VERSION_FIELD))
    _check_tree(packet, limits)
    del packet[_VERSION_FIELD]
    return packet


class _ValidationFailure(StrEnum):
    EXTRA = "extra_forbidden"
    INVALID_TAG = "union_tag_invalid"
    MISSING_TAG = "union_tag_not_found"
    MISSING = "missing"


_UNION_DISCRIMINATORS: dict[str | int, str] = {"factory": _FACTORY_DISCRIMINATOR}


def _validation_refusal(error: ValidationError) -> PacketRefused:
    first = error.errors(include_input=False, include_context=False, include_url=False)[0]
    if first["type"] == _NON_FINITE_DECIMAL:
        return PacketRefused("packet contains a non-finite number")
    location = first["loc"]
    try:
        failure = _ValidationFailure(first["type"])
    except ValueError:
        failure = None
    # All dynamic map keys are inside _Values, whose validator reports at the
    # map itself. For an extra field, its last path segment came from the wire.
    if failure is _ValidationFailure.EXTRA:
        location = (*location[:-1], "*")
    if failure in (_ValidationFailure.INVALID_TAG, _ValidationFailure.MISSING_TAG):
        discriminator = _UNION_DISCRIMINATORS.get(location[-1]) if location else None
        location = (*location, discriminator or "kind")
    path = ".".join(str(segment) for segment in location) or "<root>"
    reason = "missing" if failure in (_ValidationFailure.MISSING, _ValidationFailure.MISSING_TAG) else "malformed"
    return PacketRefused(f"packet field {path} is {reason}")


def _validate(adapter: TypeAdapter[_Packet], packet: object, limits: WireLimits | None = None) -> _Packet:
    try:
        return adapter.validate_python(packet, context=limits)
    except ValidationError as error:
        raise _validation_refusal(error) from None


def _write_packet(packet: _Record, limits: WireLimits) -> bytes:
    try:
        document = {
            _VERSION_FIELD: PROTOCOL_VERSION,
            **packet.model_dump(mode="python", context=_Packing(limits), warnings="error"),
        }
    except PydanticSerializationError as error:
        if isinstance(error.__cause__, PacketRefused):
            raise error.__cause__ from None
        raise PacketRefused("packet cannot be encoded") from None
    _check_tree(document, limits)
    payload = json.dumps(document, ensure_ascii=True, allow_nan=False, separators=(",", ":")).encode("ascii")
    if len(payload) > limits.max_bytes:
        raise PacketRefused("packet exceeds its byte limit")
    return payload


def _check_references(request: GenerateRequest, refs: RequestReferences) -> None:
    descriptor = request.descriptor
    checkpoint = request.checkpoint
    _require_reference(descriptor.snapshot_ref, refs.descriptors, "descriptor.snapshot_ref")
    _require_reference(descriptor.properties_ref, refs.properties, "descriptor.properties_ref")
    _require_reference(descriptor.profiles_ref, refs.profiles, "descriptor.profiles_ref")
    _require_reference(checkpoint.identifier_state_ref, refs.identifier_states, "checkpoint.identifier_state_ref")
    _require_reference(checkpoint.demographic_state_ref, refs.demographic_states, "checkpoint.demographic_state_ref")
    for index, config in enumerate(checkpoint.clients):
        known = refs.rdbms_configs if config.kind == _RDBMS else refs.mongodb_configs
        _require_reference(config.config_ref, known, f"checkpoint.clients.{index}.config_ref")
    for index, binding in enumerate(checkpoint.namespace_bindings):
        _require_reference(binding.symbol_id, refs.symbols, f"checkpoint.namespace_bindings.{index}.symbol_id")
    for index, component in enumerate(checkpoint.components):
        _require_reference(component.component_id, refs.components, f"checkpoint.components.{index}.component_id")
        _require_reference(component.definition_ref, refs.descriptors, f"checkpoint.components.{index}.definition_ref")
        if (
            isinstance(component.state, RegisteredStateRef)
            and (component.component_id, component.state.state_ref) not in refs.component_states
        ):
            raise PacketRefused(
                f"packet field checkpoint.components.{index}.state.state_ref names an unknown reference"
            )
        if (
            isinstance(component.state, SequenceReservation)
            and component.state.plan_id != request.invocation.chunk.plan_id
        ):
            raise PacketRefused(
                f"packet field checkpoint.components.{index}.state.plan_id does not match the invocation"
            )


def _require_reference(ref: str | None, known: frozenset[str], path: str) -> None:
    if ref is not None and ref not in known:
        raise PacketRefused(f"packet field {path} names an unknown reference")


def encode_request(request: GenerateRequest, limits: WireLimits, refs: RequestReferences) -> bytes:
    # Frozen records contain mutable collections. Recheck before inspecting links.
    validated = _validate(_REQUEST, request)
    _check_references(validated, refs)
    return _write_packet(validated, limits)


def decode_request(payload: bytes, limits: WireLimits, refs: RequestReferences) -> GenerateRequest:
    request = _validate(_REQUEST, _read_packet(payload, limits), limits)
    _check_references(request, refs)
    return request


def encode_result(result: GenerateResult, request: GenerateRequest, limits: WireLimits) -> bytes:
    validated = _validate(_RESULT, result)
    _check_result(validated, request.invocation)
    return _write_packet(validated, limits)


def decode_result(payload: bytes, request: GenerateRequest, limits: WireLimits) -> GenerateResult:
    result = _validate(_RESULT, _read_packet(payload, limits), limits)
    _check_result(result, request.invocation)
    return result


def _check_result(result: GenerateResult, invocation: Invocation) -> None:
    if result.chunk != invocation.chunk:
        raise PacketRefused("result chunk does not match the request")
    if isinstance(result, SuccessResult) and result.produced_count > max(0, invocation.stop - invocation.start):
        raise PacketRefused("result produced count exceeds the assigned range")
