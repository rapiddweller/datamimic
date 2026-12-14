from __future__ import annotations

from dataclasses import dataclass, replace
from typing import TypeAlias, TypedDict, TypeVar, Unpack

from datamimic_ce.errors.codes import DomainErrorCode, ErrorCode, IssueCode
from datamimic_ce.errors.context import DescriptorLocation

_ExceptionT = TypeVar("_ExceptionT", bound=BaseException)
DomainCode: TypeAlias = DomainErrorCode | ErrorCode
DomainDetails: TypeAlias = dict[str, object]


def attach_cause(error: _ExceptionT, cause: BaseException | None, error_type: type[_ExceptionT]) -> _ExceptionT:
    """Attach a cause with Python's raise-from protocol instead of reflective state writes.

    The error object is unchanged when there is no cause: a fresh exception already has no cause, and
    assigning ``None`` would also clear ``__suppress_context__`` as a side effect of ``raise from``.
    """
    if cause is None:
        return error
    try:
        raise error from cause
    except error_type as attached:
        return attached


@dataclass(frozen=True)
class DomainError(Exception):
    code: DomainCode
    message: str
    hint: str | None
    path: str
    request_hash: str
    details: DomainDetails | None = None

    def __reduce__(self) -> tuple[object, tuple[object, ...]]:
        return _restore_domain_error, (
            self.code,
            self.message,
            self.hint,
            self.path,
            self.request_hash,
            self.details,
            self.__cause__,
        )

    def __str__(self) -> str:
        return self.message or type(self).__name__

    def to_dict(self) -> dict[str, object]:
        payload: dict[str, object] = {
            "code": self.code.value,
            "message": self.message,
            "path": self.path,
            "request_hash": self.request_hash,
        }
        if self.hint:
            payload["hint"] = self.hint
        if self.details is not None:
            payload["details"] = self.details
        return payload


@dataclass(frozen=True)
class InvalidLocaleError(ValueError, DomainError):
    """CE 5.0 aligns the Python locale error code and message with EE's E002 contract."""

    locale: str | None = None

    def __str__(self) -> str:
        return self.message

    def __reduce__(self) -> tuple[object, tuple[object, ...]]:
        return _restore_locale_error, (
            self.code,
            self.message,
            self.hint,
            self.path,
            self.request_hash,
            self.details,
            self.locale,
            self.__cause__,
        )


def _restore_domain_error(
    code: DomainCode,
    message: str,
    hint: str | None,
    path: str,
    request_hash: str,
    details: DomainDetails | None,
    cause: BaseException | None,
) -> DomainError:
    error = DomainError(code, message, hint, path, request_hash, details)
    return attach_cause(error, cause, DomainError)


def _restore_locale_error(
    code: DomainCode,
    message: str,
    hint: str | None,
    path: str,
    request_hash: str,
    details: DomainDetails | None,
    locale: str | None,
    cause: BaseException | None,
) -> InvalidLocaleError:
    error = InvalidLocaleError(code, message, hint, path, request_hash, details, locale)
    return attach_cause(error, cause, InvalidLocaleError)


class UserErrorState(TypedDict, total=False):
    """The fields of the user errors below that cross a pickle; each class writes and reads its own."""

    code: ErrorCode | None
    issue_code: IssueCode | None
    location: DescriptorLocation | None
    build_reason: str
    build_remediation: str
    dataset: str | None
    product_type: str | None
    constructor_reason: str | None
    validation_errors: tuple[dict[str, object], ...]
    kept_rows: int | None


class _UserErrorFields(TypedDict, total=False):
    """The construction fields every user error shares; a subclass forwards them to UserErrorBase."""

    code: ErrorCode | None
    issue_code: IssueCode | None
    location: DescriptorLocation | None
    build_reason: str | None
    build_remediation: str | None


class UserErrorBase(Exception):
    """Marker base for user-facing errors (no attribute flags)."""

    error_code: ErrorCode | None = None
    # A reason safe to report in Build, without the descriptor hint or driver data.
    build_reason: str | None = None
    build_remediation: str | None = None

    def __init__(
        self,
        message: str,
        *,
        code: ErrorCode | None = None,
        issue_code: IssueCode | None = None,
        location: DescriptorLocation | None = None,
        build_reason: str | None = None,
        build_remediation: str | None = None,
    ) -> None:
        super().__init__(message)
        self.code: ErrorCode | None = code or self.error_code
        self.issue_code = issue_code
        self.location = location
        if build_reason is not None:
            self.build_reason = build_reason
        if build_remediation is not None:
            self.build_remediation = build_remediation

    def locate_if_missing(
        self,
        location: DescriptorLocation,
        *,
        message: str | None = None,
        build_reason: str | None = None,
        build_remediation: str | None = None,
    ) -> None:
        """Keep the original site when a failure passes through enclosing statements.

        The message and Build facts belong to the located site, so they are replaced only together with the location.
        """
        if self.location is not None:
            return
        self.location = location
        if message is not None:
            self.args = (message,)
        if build_reason is not None:
            self.build_reason = build_reason
        if build_remediation is not None:
            self.build_remediation = build_remediation

    def rebase_descriptor_path(self, descriptor_path: str) -> None:
        """Name the step that a failure came from; an unlocated failure is located at the setup root."""
        location = self.location or DescriptorLocation(element_tag="setup")
        self.location = replace(location, descriptor_path=descriptor_path)

    def pickle_state(self) -> UserErrorState:
        """What crosses a process: a pickle (multiprocess generate) and the facts of a bounded worker reply.

        A subclass with a field of its own extends this and restore_pickle_state.
        """
        state: UserErrorState = {"code": self.code, "issue_code": self.issue_code, "location": self.location}
        if self.build_reason is not None:
            state["build_reason"] = self.build_reason
        if self.build_remediation is not None:
            state["build_remediation"] = self.build_remediation
        return state

    def restore_pickle_state(self, state: UserErrorState) -> None:
        """The inverse of pickle_state: assign each named field that the state holds, and no other attribute."""
        self.code = state.get("code", self.code)
        self.issue_code = state.get("issue_code", self.issue_code)
        self.location = state.get("location", self.location)
        # Absent when unset: assigning None would add an instance attribute that shadows the class default.
        if (build_reason := state.get("build_reason")) is not None:
            self.build_reason = build_reason
        if (build_remediation := state.get("build_remediation")) is not None:
            self.build_remediation = build_remediation

    def __reduce__(self) -> tuple[object, tuple[object, ...]]:
        return _restore_user_error, (type(self), str(self.args[0]), self.pickle_state(), self.__cause__)


class UserRuntimeError(UserErrorBase, RuntimeError):
    """User-facing RuntimeError (stable class for multiprocessing pickling)."""


class UserValueError(UserErrorBase, ValueError):
    """User-facing ValueError (stable class for multiprocessing pickling)."""


class InvalidDatasetError(UserValueError):
    """Typed user error for unsupported datasets."""

    error_code = ErrorCode.INVALID_DATASET

    def __init__(self, message: str, *, dataset: str | None = None):
        super().__init__(message)
        self.dataset = dataset

    def pickle_state(self) -> UserErrorState:
        state = super().pickle_state()
        state["dataset"] = self.dataset
        return state

    def restore_pickle_state(self, state: UserErrorState) -> None:
        super().restore_pickle_state(state)
        self.dataset = state.get("dataset", self.dataset)


class DateTimeConversionError(UserValueError):
    """Typed user error for datetime conversion failures."""

    error_code = ErrorCode.DATETIME_CONVERSION_FAILED


class EntityInitError(UserValueError):
    """Typed user error for entity initialization failures."""

    error_code = ErrorCode.ENTITY_INIT_FAILED


class InvalidSourceError(UserValueError):
    """Typed user error for invalid source configuration."""

    error_code = ErrorCode.INVALID_SOURCE


class MissingSourceError(InvalidSourceError, FileNotFoundError):
    """Keep missing-resource catch compatibility alongside the source identity."""


class MissingMemstoreProductError(InvalidSourceError, KeyError):
    """A declared in-memory source has not received the requested product."""

    guidance = (
        "Generate the requested product into the memstore before reading it. A product writes the entity named by "
        "targetEntity, else its name; a source reads sourceEntity, else type, else its name. A nested product "
        "reaches the store only after the outermost <generate> ends, so read it after that <generate>, not from a "
        "sibling inside it."
    )

    def __init__(self, message: str, *, product_type: str | None = None) -> None:
        super().__init__(message)
        self.product_type = product_type

    def pickle_state(self) -> UserErrorState:
        state = super().pickle_state()
        state["product_type"] = self.product_type
        return state

    def restore_pickle_state(self, state: UserErrorState) -> None:
        super().restore_pickle_state(state)
        self.product_type = state.get("product_type", self.product_type)


class RuleEvaluationError(UserRuntimeError):
    """Typed user error for rule/condition evaluation failures."""

    error_code = ErrorCode.RULE_EVAL_FAILED


class ExportConfigError(UserValueError):
    """Typed user error for exporter configuration errors."""

    error_code = ErrorCode.EXPORT_CONFIG


class IncludeError(UserValueError):
    """Typed user error for include/descriptor include errors."""

    error_code = ErrorCode.INCLUDE_ERROR


class MissingIncludeError(IncludeError, FileNotFoundError):
    """Keep missing-resource catch compatibility alongside the include identity."""


class GeneratorConfigError(UserValueError):
    """Typed user error for generator configuration errors."""

    error_code = ErrorCode.GENERATOR_CONFIG
    constructor_reason: str | None = None

    def __init__(
        self, message: str, *, constructor_reason: str | None = None, **fields: Unpack[_UserErrorFields]
    ) -> None:
        super().__init__(message, **fields)
        self.constructor_reason = constructor_reason

    def pickle_state(self) -> UserErrorState:
        state = super().pickle_state()
        state["constructor_reason"] = self.constructor_reason
        return state

    def restore_pickle_state(self, state: UserErrorState) -> None:
        super().restore_pickle_state(state)
        self.constructor_reason = state.get("constructor_reason", self.constructor_reason)


class ConditionEvaluationError(UserValueError):
    """Typed user error for condition parsing/evaluation errors."""

    error_code = ErrorCode.CONDITION_EVAL_FAILED


class ParserValidationError(UserValueError):
    """Typed user error for descriptor/parser validation failures."""

    validation_errors: tuple[dict[str, object], ...] = ()
    error_code = ErrorCode.PARSER_VALIDATION

    def __init__(
        self,
        message: str,
        *,
        validation_errors: tuple[dict[str, object], ...] = (),
        **fields: Unpack[_UserErrorFields],
    ) -> None:
        super().__init__(message, **fields)
        self.validation_errors = validation_errors

    def pickle_state(self) -> UserErrorState:
        state = super().pickle_state()
        state["validation_errors"] = self.validation_errors
        return state

    def restore_pickle_state(self, state: UserErrorState) -> None:
        super().restore_pickle_state(state)
        self.validation_errors = state.get("validation_errors", self.validation_errors)


class MissingDescriptorError(ParserValidationError, FileNotFoundError):
    """Keep missing-resource catch compatibility alongside the parser identity."""


class SourceOutsideProjectError(ParserValidationError):
    """A project file path that bounded execution refuses (#859 sources, #869 write targets)."""


class ClientConfigError(UserValueError):
    """Typed user error for client configuration failures."""

    error_code = ErrorCode.CLIENT_CONFIG


class TaskConfigError(UserValueError):
    """Typed user error for task/statement configuration failures."""

    error_code = ErrorCode.TASK_CONFIG
    # The rows a where= condition kept, when that count is above the bounded limit (I800).
    kept_rows: int | None = None

    def __init__(self, message: str, *, kept_rows: int | None = None, **fields: Unpack[_UserErrorFields]) -> None:
        super().__init__(message, **fields)
        self.kept_rows = kept_rows

    def pickle_state(self) -> UserErrorState:
        state = super().pickle_state()
        state["kept_rows"] = self.kept_rows
        return state

    def restore_pickle_state(self, state: UserErrorState) -> None:
        super().restore_pickle_state(state)
        self.kept_rows = state.get("kept_rows", self.kept_rows)


class OperationError(UserRuntimeError):
    """Typed user error for operation execution failures."""

    error_code = ErrorCode.OPERATION_ERROR


class RuntimeConfigError(UserValueError):
    """Typed user error for runtime configuration failures."""

    error_code = ErrorCode.RUNTIME_CONFIG


def is_user_error(err: BaseException) -> bool:
    return isinstance(err, (UserErrorBase, DomainError))


def _restore_user_error(
    error_type: type[UserErrorBase], message: str, state: UserErrorState, cause: BaseException | None
) -> UserErrorBase:
    if not issubclass(error_type, UserErrorBase):  # a forged pickle can name any class here
        raise TypeError(f"pickled user error names a class that is not a user error: {error_type!r}")
    error = error_type(message)
    error.restore_pickle_state(state)
    return attach_cause(error, cause, UserErrorBase)


@dataclass(frozen=True)
class NormalizedDbError:
    """Passive native database facts; raw statements and driver messages stay private."""

    code: str | None
    category: str | None
    message: str

    def __str__(self) -> str:
        category = f" ({self.category})" if self.category else ""
        code = f" [{self.code}]" if self.code else ""
        return f"{self.message}{category}{code}"


class ExternalFailureCause(Exception):
    """Passive native cause classification for the private bounded-process transport."""

    def __init__(self, vendor_type: str, cause_types: tuple[str, ...]) -> None:
        super().__init__(vendor_type, cause_types)
        self.vendor_type = vendor_type
        self.cause_types = cause_types

    def __str__(self) -> str:
        return f"External operation failed ({self.vendor_type})"
