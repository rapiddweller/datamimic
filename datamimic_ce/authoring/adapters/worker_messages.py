# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

"""Typed messages of one bounded authoring worker: capture provenance, warnings and failure facts.

The worker builds these values; ``worker_reply`` carries them between processes as a versioned envelope. A failure
crosses as a chain of passive error facts. The parent never rebuilds an exception: it looks the class of each fact up
in a fixed registry only to answer which error family the fact belongs to.
"""

from __future__ import annotations

import sys
from collections.abc import Mapping
from dataclasses import dataclass as plain_dataclass
from enum import StrEnum
from json import JSONDecodeError
from typing import Annotated, Literal
from xml.parsers.expat import ExpatError

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    StrictBool,
    StrictInt,
    StrictStr,
    TypeAdapter,
    model_validator,
)
from pydantic import ValidationError as PydanticValidationError
from pydantic.dataclasses import dataclass
from pydantic_core import PydanticCustomError

from datamimic_ce.authoring.domain.capture import CaptureValue, SmokeExportCapture, validate_capture_values
from datamimic_ce.authoring.domain.common import NonEmptyStrictStr, NonNegativeStrictInt, PositiveStrictInt
from datamimic_ce.errors import (
    ClientConfigError,
    ConditionEvaluationError,
    DateTimeConversionError,
    DescriptorLocation,
    DomainError,
    DomainErrorCode,
    EntityInitError,
    ErrorCode,
    ExportConfigError,
    ExternalFailureCause,
    GeneratorConfigError,
    IncludeError,
    InvalidDatasetError,
    InvalidLocaleError,
    InvalidSourceError,
    IssueCode,
    MissingDescriptorError,
    MissingIncludeError,
    MissingMemstoreProductError,
    MissingSourceError,
    OperationError,
    ParserValidationError,
    RuleEvaluationError,
    RuntimeConfigError,
    SourceOutsideProjectError,
    TaskConfigError,
    UserErrorBase,
    UserRuntimeError,
    UserValueError,
    descriptor_scope,
)

_STRICT = ConfigDict(extra="forbid", strict=True, revalidate_instances="always")
# Types that also cross the reply: every scalar field is a Strict type, so only an enum value and a JSON array for a
# tuple are accepted from the parsed document. The parent validates the json.loads result once (worker_reply).
_WIRE_TYPED = ConfigDict(extra="forbid", revalidate_instances="always")
_FACTS = ConfigDict(extra="forbid", frozen=True)


class CountBoundaryKind(StrEnum):
    STATIC = "static"
    DYNAMIC = "dynamic"
    RANGE = "range"
    SOURCE = "source"


@dataclass(frozen=True, config=_WIRE_TYPED)
class MemstoreProducer:
    """One runtime statement that writes a typed entity into a declared memstore."""

    source_id: NonEmptyStrictStr
    entity: StrictStr
    product: NonEmptyStrictStr


class MemstoreBindingStatus(StrEnum):
    RESOLVED = "resolved"
    MISSING = "missing"
    AMBIGUOUS = "ambiguous"
    UNRESOLVED_INCLUDES = "unresolved_includes"


@dataclass(frozen=True, config=_WIRE_TYPED)
class MemstoreSourceBinding:
    """Typed runtime routing fact for one generate reading a memstore entity."""

    source_id: NonEmptyStrictStr
    entity: StrictStr | None
    status: MemstoreBindingStatus
    producers: tuple[MemstoreProducer, ...]


@dataclass(frozen=True, config=_WIRE_TYPED)
class ProductBudget:
    """Static boundary facts recorded while the runtime statement tree is transformed."""

    name: NonEmptyStrictStr
    parent_name: NonEmptyStrictStr | None
    requested_per_parent: NonNegativeStrictInt | None
    explicit_count: StrictBool
    count_kind: CountBoundaryKind
    source_rows_per_parent: NonNegativeStrictInt | None
    source_exhaustible: StrictBool
    memstore_source: MemstoreSourceBinding | None
    source_offset: NonNegativeStrictInt
    cyclic: StrictBool
    output_multiplier: PositiveStrictInt
    bounded_without_cap: StrictBool
    cap_applied: StrictBool
    reason: NonEmptyStrictStr


# Engine warnings that authoring shows (#404). W002 renders the <echo> text, which can hold a property value.
SHOWN_WARNINGS = frozenset({IssueCode.EXECUTE_BASH_NONDETERMINISTIC, IssueCode.EXECUTE_SEEDED_LOAD_TIME_ENTROPY})


@dataclass(frozen=True, config=_WIRE_TYPED)
class EngineWarning:
    """One catalog warning of the run, by code and the fields that name where it is, never by its log text."""

    code: IssueCode
    # (script file name, line) of a script warning such as W008
    location: tuple[NonEmptyStrictStr, PositiveStrictInt] | None = None

    def __post_init__(self) -> None:
        if self.code not in SHOWN_WARNINGS:
            raise ValueError("worker warning is not shown by authoring")


# ---------------------------------------------------------------------------------------------------------------------
# Error facts
# ---------------------------------------------------------------------------------------------------------------------

# Every CE user error class. A worker failure names its error by one of these keys; another class cannot cross.
USER_ERROR_TYPES: Mapping[str, type[UserErrorBase]] = {
    error_type.__name__: error_type
    for error_type in (
        UserErrorBase,
        UserValueError,
        UserRuntimeError,
        InvalidDatasetError,
        DateTimeConversionError,
        EntityInitError,
        InvalidSourceError,
        MissingSourceError,
        MissingMemstoreProductError,
        RuleEvaluationError,
        ExportConfigError,
        IncludeError,
        MissingIncludeError,
        GeneratorConfigError,
        ConditionEvaluationError,
        ParserValidationError,
        MissingDescriptorError,
        SourceOutsideProjectError,
        ClientConfigError,
        TaskConfigError,
        OperationError,
        RuntimeConfigError,
    )
}
DOMAIN_ERROR_TYPES: Mapping[str, type[DomainError]] = {
    "DomainError": DomainError,
    "InvalidLocaleError": InvalidLocaleError,
}
# Native causes the parent distinguishes, by "module.name". A standard-library cause outside this list crosses as its
# nearest listed ancestor; a cause that a project, a library or a driver defines crosses as an external cause.
NATIVE_CAUSE_TYPES: Mapping[str, type[BaseException]] = {
    f"{error_type.__module__}.{error_type.__name__}": error_type
    for error_type in (
        JSONDecodeError,
        ExpatError,
        PydanticValidationError,
        Exception,
        ValueError,
        TypeError,
        KeyError,
        RuntimeError,
        AttributeError,
        IndexError,
        ZeroDivisionError,
        OverflowError,
        OSError,
        FileNotFoundError,
        PermissionError,
        # C code that meets a refused audit event (bounded containment) may surface only this.
        SystemError,
        TimeoutError,
        AssertionError,
        NameError,
        ImportError,
        SyntaxError,
        NotImplementedError,
    )
}
# A longer chain is cut here; the hint reads the first links, and no real chain comes near it.
MAX_ERROR_CHAIN = 32
_MAX_CAUSE_TYPES = 16


class UnsupportedErrorState(ValueError):
    """A worker error that the envelope cannot carry as typed facts."""


class LocationFacts(BaseModel):
    """The fields of a ``DescriptorLocation``, unchanged."""

    model_config = _FACTS

    element_tag: StrictStr
    attribute: StrictStr | None = None
    descriptor_path: StrictStr | None = None
    line: StrictInt | None = None
    column: StrictInt | None = None
    include_chain: tuple[StrictStr, ...] = ()

    @classmethod
    def of(cls, location: DescriptorLocation) -> LocationFacts:
        return cls(
            element_tag=location.element_tag,
            attribute=location.attribute,
            descriptor_path=location.descriptor_path,
            line=location.line,
            column=location.column,
            include_chain=location.include_chain,
        )

    def descriptor_location(self) -> DescriptorLocation:
        # No active descriptor scope: the recorded names stay exactly as the worker resolved them.
        with descriptor_scope(None):
            return DescriptorLocation(
                self.element_tag, self.attribute, self.descriptor_path, self.line, self.column, self.include_chain
            )


class ValidationErrorFacts(BaseModel):
    """One parser validation detail as ``ParserValidationError.validation_errors`` holds it."""

    model_config = _FACTS

    loc: tuple[StrictStr | StrictInt, ...]
    type: StrictStr
    msg: StrictStr

    def as_detail(self) -> dict[str, object]:
        return {"loc": self.loc, "type": self.type, "msg": self.msg}


UNSUPPORTED_ERROR_TYPE = "unsupported_error_type"


def _unsupported_error_type() -> PydanticCustomError:
    return PydanticCustomError(UNSUPPORTED_ERROR_TYPE, "the error type is not a registered worker error")


class UserErrorFacts(BaseModel):
    """A CE user error: its registered class, message and every field of ``UserErrorBase.pickle_state()``."""

    model_config = _FACTS

    kind: Literal["user"] = "user"
    error_type: StrictStr
    message: StrictStr
    code: ErrorCode | None
    issue_code: IssueCode | None
    location: LocationFacts | None
    build_reason: StrictStr | None = None
    build_remediation: StrictStr | None = None
    dataset: StrictStr | None = None
    product_type: StrictStr | None = None
    constructor_reason: StrictStr | None = None
    validation_errors: tuple[ValidationErrorFacts, ...] = ()
    kept_rows: StrictInt | None = None

    @model_validator(mode="after")
    def _registered_fields(self) -> UserErrorFacts:
        if self.error_type not in USER_ERROR_TYPES:
            raise _unsupported_error_type()
        owner = self.registered_type
        # A field of a subclass crosses only with an error of that subclass.
        if (
            (self.dataset is not None and not issubclass(owner, InvalidDatasetError))
            or (self.product_type is not None and not issubclass(owner, MissingMemstoreProductError))
            or (self.constructor_reason is not None and not issubclass(owner, GeneratorConfigError))
            or (self.validation_errors and not issubclass(owner, ParserValidationError))
            or (self.kept_rows is not None and not issubclass(owner, TaskConfigError))
        ):
            raise ValueError("error facts carry a field of another error class")
        if self.constructor_reason is not None and (
            not self.constructor_reason.strip()
            or self.code is not ErrorCode.GENERATOR_CONFIG
            or self.issue_code is not None
        ):
            raise ValueError("worker constructor reason has invalid content or identity")
        return self

    @property
    def registered_type(self) -> type[UserErrorBase]:
        return USER_ERROR_TYPES[self.error_type]

    @classmethod
    def of(cls, error: UserErrorBase) -> UserErrorFacts:
        state = error.pickle_state()
        location = state.pop("location")
        details = state.pop("validation_errors", ())
        if location is not None and not isinstance(location, DescriptorLocation):
            raise UnsupportedErrorState("error location is not a DescriptorLocation")
        if not isinstance(details, tuple):
            raise UnsupportedErrorState("parser validation details are not a tuple")
        if not error.args:
            raise UnsupportedErrorState("user error has no message argument")
        return cls.model_validate(
            {
                **state,
                "error_type": type(error).__name__,
                "message": str(error.args[0]),
                "location": None if location is None else LocationFacts.of(location),
                "validation_errors": tuple(ValidationErrorFacts.model_validate(item) for item in details),
            }
        )


class DomainErrorFacts(BaseModel):
    """A Domain API error with every field of its dataclass."""

    model_config = _FACTS

    kind: Literal["domain"] = "domain"
    error_type: Literal["DomainError", "InvalidLocaleError"]
    code: DomainErrorCode | ErrorCode
    message: StrictStr
    hint: StrictStr | None
    path: StrictStr
    request_hash: StrictStr
    details: dict[StrictStr, JsonValue] | None = None
    locale: StrictStr | None = None

    @model_validator(mode="after")
    def _registered_fields(self) -> DomainErrorFacts:
        if self.locale is not None and self.registered_type is not InvalidLocaleError:
            raise ValueError("error facts carry a field of another error class")
        return self

    @property
    def registered_type(self) -> type[DomainError]:
        return DOMAIN_ERROR_TYPES[self.error_type]

    @classmethod
    def of(cls, error: DomainError) -> DomainErrorFacts:
        return cls(
            error_type="InvalidLocaleError" if type(error) is InvalidLocaleError else "DomainError",
            code=error.code,
            message=error.message,
            hint=error.hint,
            path=error.path,
            request_hash=error.request_hash,
            details=_JSON_OBJECT.validate_python(error.details) if error.details is not None else None,
            locale=error.locale if isinstance(error, InvalidLocaleError) else None,
        )


_JSON_OBJECT: TypeAdapter[dict[str, JsonValue]] = TypeAdapter(dict[StrictStr, JsonValue])


class NativeCauseFacts(BaseModel):
    """A native cause by its registered type. Its text and its own causes stay in the worker."""

    model_config = _FACTS

    kind: Literal["native"] = "native"
    error_type: StrictStr

    @model_validator(mode="after")
    def _registered_name(self) -> NativeCauseFacts:
        if self.error_type not in NATIVE_CAUSE_TYPES:
            raise _unsupported_error_type()
        return self

    @property
    def registered_type(self) -> type[BaseException]:
        return NATIVE_CAUSE_TYPES[self.error_type]


class ExternalCauseFacts(BaseModel):
    """A cause that a driver, a parser, an exporter or the project's own code raised: only its type names cross."""

    model_config = _FACTS

    kind: Literal["external"] = "external"
    vendor_type: NonEmptyStrictStr
    cause_types: tuple[NonEmptyStrictStr, ...]

    @model_validator(mode="after")
    def _consistent_types(self) -> ExternalCauseFacts:
        if not 0 < len(self.cause_types) <= _MAX_CAUSE_TYPES or self.cause_types[0] != self.vendor_type:
            raise ValueError("external cause types are inconsistent")
        return self


ErrorFacts = Annotated[
    UserErrorFacts | DomainErrorFacts | NativeCauseFacts | ExternalCauseFacts, Field(discriminator="kind")
]
ErrorChain = tuple[ErrorFacts, ...]


def check_error_chain(chain: ErrorChain) -> None:
    """A chain starts with the user or Domain error the run raised; a native or external cause ends it."""
    if not chain:
        return
    if len(chain) > MAX_ERROR_CHAIN:
        raise ValueError("worker error chain is too long")
    if not isinstance(chain[0], UserErrorFacts | DomainErrorFacts):
        raise ValueError("worker error chain does not start with a user error")
    if any(isinstance(link, NativeCauseFacts | ExternalCauseFacts) for link in chain[:-1]):
        raise ValueError("a native or external cause must end the worker error chain")


def _type_name(error: BaseException) -> str:
    return f"{type(error).__module__}.{type(error).__name__}"


def _external(cause: BaseException) -> ExternalCauseFacts:
    vendor_type = _type_name(cause)
    cause_types = [vendor_type]
    seen = {id(cause)}
    current = cause.__cause__
    while current is not None and id(current) not in seen and len(cause_types) < _MAX_CAUSE_TYPES:
        seen.add(id(current))
        cause_types.append(_type_name(current))
        current = current.__cause__
    return ExternalCauseFacts(vendor_type=vendor_type, cause_types=tuple(cause_types))


def _is_standard_library(error_type: type[BaseException]) -> bool:
    return error_type.__module__.partition(".")[0] in sys.stdlib_module_names


def _cause_facts(cause: BaseException) -> NativeCauseFacts | ExternalCauseFacts:
    """The explicit transport check for one cause: a registered native type, its nearest registered standard-library
    ancestor, or the type names of a cause only this process can know."""
    if type(cause) is ExternalFailureCause:
        return ExternalCauseFacts(vendor_type=cause.vendor_type, cause_types=cause.cause_types)
    name = _type_name(cause)
    if NATIVE_CAUSE_TYPES.get(name) is type(cause):
        return NativeCauseFacts(error_type=name)
    if _is_standard_library(type(cause)):
        for ancestor in type(cause).__mro__:
            key = f"{ancestor.__module__}.{ancestor.__name__}"
            if NATIVE_CAUSE_TYPES.get(key) is ancestor:
                return NativeCauseFacts(error_type=key)
    return _external(cause)


def _registered_facts(error: BaseException) -> UserErrorFacts | DomainErrorFacts | None:
    if isinstance(error, UserErrorBase) and USER_ERROR_TYPES.get(type(error).__name__) is type(error):
        return UserErrorFacts.of(error)
    if isinstance(error, DomainError) and DOMAIN_ERROR_TYPES.get(type(error).__name__) is type(error):
        return DomainErrorFacts.of(error)
    return None


def error_chain(error: UserErrorBase | DomainError) -> ErrorChain:
    """The facts of a user or Domain error and its causes, without changing the error.

    A Domain error carries only the type names of its causes; ordinary Python callers keep native causes. An error
    whose class is not registered, or whose state does not validate, raises ``UnsupportedErrorState``.
    """
    try:
        return _error_chain(error)
    except PydanticValidationError as invalid:
        raise UnsupportedErrorState("worker error state does not validate") from invalid


def _error_chain(error: UserErrorBase | DomainError) -> ErrorChain:
    top = _registered_facts(error)
    if top is None:
        raise UnsupportedErrorState("worker error class is not registered")
    if isinstance(error, DomainError):
        cause = error.__cause__
        if cause is None:
            return (top,)
        return (top, _cause_facts(cause) if type(cause) is ExternalFailureCause else _external(cause))
    chain: list[ErrorFacts] = [top]
    seen = {id(error)}
    current = error.__cause__
    while current is not None and id(current) not in seen and len(chain) < MAX_ERROR_CHAIN:
        seen.add(id(current))
        facts = _registered_facts(current)
        if facts is None:
            chain.append(_cause_facts(current))
            break
        chain.append(facts)
        current = current.__cause__
    return tuple(chain)


@plain_dataclass(frozen=True)
class HintLink:
    """What the remediation hint reads from one error of a chain: its class, its catalog facts and its cause's class."""

    error_type: type[BaseException]
    cause_type: type[BaseException] | None = None
    issue_code: IssueCode | None = None
    build_remediation: str | None = None
    attribute: str | None = None
    kept_rows: int | None = None
    hint: str | None = None


def exception_hint_chain(error: BaseException) -> tuple[HintLink, ...]:
    """The hint links of a live error and its causes, in the worker."""
    links: list[HintLink] = []
    seen: set[int] = set()
    current: BaseException | None = error
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        cause = current.__cause__
        cause_type = None if cause is None else type(cause)
        if isinstance(current, UserErrorBase):
            links.append(
                HintLink(
                    type(current),
                    cause_type,
                    issue_code=current.issue_code,
                    build_remediation=current.build_remediation,
                    attribute=None if current.location is None else current.location.attribute,
                    kept_rows=current.kept_rows if isinstance(current, TaskConfigError) else None,
                )
            )
        elif isinstance(current, DomainError):
            links.append(HintLink(type(current), cause_type, hint=current.hint))
        else:
            links.append(HintLink(type(current), cause_type))
        current = cause
    return tuple(links)


def _registered_type(link: ErrorFacts) -> type[BaseException]:
    if isinstance(link, ExternalCauseFacts):
        return ExternalFailureCause
    return link.registered_type


def facts_hint_chain(chain: ErrorChain) -> tuple[HintLink, ...]:
    """The hint links of a decoded error chain, in the parent."""
    links: list[HintLink] = []
    for index, link in enumerate(chain):
        cause_type = _registered_type(chain[index + 1]) if index + 1 < len(chain) else None
        if isinstance(link, UserErrorFacts):
            links.append(
                HintLink(
                    link.registered_type,
                    cause_type,
                    issue_code=link.issue_code,
                    build_remediation=link.build_remediation,
                    attribute=None if link.location is None else link.location.attribute,
                    kept_rows=link.kept_rows,
                )
            )
        elif isinstance(link, DomainErrorFacts):
            links.append(HintLink(link.registered_type, cause_type, hint=link.hint))
        else:
            links.append(HintLink(_registered_type(link), cause_type))
    return tuple(links)


# ---------------------------------------------------------------------------------------------------------------------
# Worker messages
# ---------------------------------------------------------------------------------------------------------------------

CapturedRows = dict[NonEmptyStrictStr, tuple[dict[StrictStr, CaptureValue], ...]]
_CAPTURE_ROWS = TypeAdapter(
    dict[NonEmptyStrictStr, list[dict[StrictStr, CaptureValue]] | tuple[dict[StrictStr, CaptureValue], ...]]
)


@dataclass(frozen=True, config=_STRICT)
class WorkerSuccess:
    captured: dict[NonEmptyStrictStr, tuple[dict[StrictStr, CaptureValue], ...]]
    budgets: tuple[ProductBudget, ...]
    smoke_diagnostics: tuple[dict[str, JsonValue], ...]
    smoke_export: SmokeExportCapture
    source_accesses: tuple[tuple[NonEmptyStrictStr, PositiveStrictInt], ...] = ()
    # Workspace-relative POSIX paths of snapshot files the contained run opened for reading.
    read_files: tuple[NonEmptyStrictStr, ...] = ()
    # Names of the clear and drop statements bounded execution skipped instead of running.
    skipped_operations: tuple[NonEmptyStrictStr, ...] = ()
    # Names of the clear and drop statements a side-effect run executed: they establish success without a product.
    executed_operations: tuple[NonEmptyStrictStr, ...] = ()
    engine_warnings: tuple[EngineWarning, ...] = ()
    # (client, entity, DDL) of each createTable table the run would create; bounded execution creates none.
    planned_tables: tuple[tuple[NonEmptyStrictStr, NonEmptyStrictStr, NonEmptyStrictStr], ...] = ()


@dataclass(frozen=True, config=_STRICT)
class WorkerFailure:
    message: NonEmptyStrictStr
    fix_hint: NonEmptyStrictStr
    # The facts of the user or Domain error the run raised and its causes; empty for any other error.
    error: ErrorChain = ()
    policy_refusal: StrictBool = False
    # Empty unless the refusal names the included step and element that breaks the policy.
    policy_path: tuple[NonEmptyStrictStr, ...] = ()
    script_file: NonEmptyStrictStr | None = None
    script_line: PositiveStrictInt | None = None
    # A failed <assert> stops the run like a normal run; these are the products that completed before it.
    stopped_capture: WorkerSuccess | None = None
    # What the run read before it failed, as in WorkerSuccess: the stopped evidence binds those files.
    source_accesses: tuple[tuple[NonEmptyStrictStr, PositiveStrictInt], ...] = ()
    read_files: tuple[NonEmptyStrictStr, ...] = ()
    engine_warnings: tuple[EngineWarning, ...] = ()

    def __post_init__(self) -> None:
        check_error_chain(self.error)

    @property
    def user_error(self) -> UserErrorFacts | None:
        top = self.error[0] if self.error else None
        return top if isinstance(top, UserErrorFacts) else None


WorkerMessage = WorkerSuccess | WorkerFailure


def validated_capture_rows(captured: object) -> CapturedRows:
    validate_capture_values(captured)
    try:
        validated = _CAPTURE_ROWS.validate_python(captured, strict=True)
    except (TypeError, ValueError) as error:
        raise ValueError("capture contains an invalid product or row") from error
    return {name: tuple(rows) for name, rows in validated.items()}


def validated_worker_success(message: WorkerSuccess, max_count: int | None = None) -> WorkerSuccess:
    """Check that a capture and its provenance agree; the typed fields are validated when the message is built."""
    validated_capture_rows(message.captured)
    names = [budget.name for budget in message.budgets]
    if len(names) != len(set(names)):
        raise ValueError("duplicate capture provenance")
    budgets = {budget.name: budget for budget in message.budgets}
    if set(message.captured) != set(budgets):
        raise ValueError("capture is missing product provenance")
    for budget in message.budgets:
        if budget.parent_name is not None and budget.parent_name not in budgets:
            raise ValueError("capture provenance references a missing parent")
        if budget.bounded_without_cap and budget.cap_applied:
            raise ValueError("capture provenance has contradictory bounds")
        if budget.explicit_count and budget.requested_per_parent is None:
            raise ValueError("explicit count provenance requires the requested count")
        parent = budget.parent_name
        ancestry = {budget.name}
        while parent is not None:
            if parent in ancestry:
                raise ValueError("capture parent provenance contains a cycle")
            if parent not in budgets:
                raise ValueError("capture provenance references a missing ancestor")
            ancestry.add(parent)
            parent = budgets[parent].parent_name
        if max_count is not None:
            parent_rows = len(message.captured.get(budget.parent_name, ())) if budget.parent_name else 1
            limit = max_count * parent_rows * budget.output_multiplier
            if len(message.captured.get(budget.name, ())) > limit:
                raise ValueError("capture rows exceed the full nested product bound")
        binding = budget.memstore_source
        if binding is not None:
            expected = {
                MemstoreBindingStatus.MISSING: 0,
                MemstoreBindingStatus.RESOLVED: 1,
                MemstoreBindingStatus.UNRESOLVED_INCLUDES: 0,
            }
            if binding.status in expected and len(binding.producers) != expected[binding.status]:
                raise ValueError("invalid memstore provenance cardinality")
            if binding.status is MemstoreBindingStatus.AMBIGUOUS and len(binding.producers) < 2:
                raise ValueError("ambiguous memstore provenance needs multiple producers")
            if any(
                producer.product not in budgets or producer.source_id != binding.source_id
                for producer in binding.producers
            ):
                raise ValueError("invalid memstore producer provenance")
    if max_count is not None and sum(len(rows) for rows in message.captured.values()) > max_count:
        raise ValueError("capture rows exceed the shared total Build limit")
    smoke = message.smoke_export
    counters = (smoke.applicable_exporters, smoke.attempted_exporters, smoke.failed_exporters)
    if type(smoke.requested) is not bool or any(type(value) is not int or value < 0 for value in counters):
        raise ValueError("invalid smoke-export counters")
    if smoke.failed_exporters > smoke.attempted_exporters or smoke.attempted_exporters > smoke.applicable_exporters:
        raise ValueError("inconsistent smoke-export counters")
    if not smoke.requested and (any(counters) or message.smoke_diagnostics):
        raise ValueError("unrequested smoke-export contains execution facts")
    return message
