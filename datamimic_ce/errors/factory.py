# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License.
# See LICENSE file for the full text of the license.

from __future__ import annotations

import os
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, contextmanager
from contextvars import ContextVar, Token
from dataclasses import dataclass
from pathlib import Path, PurePosixPath, PureWindowsPath
from types import TracebackType
from typing import overload

from datamimic_ce.errors.base import (
    ClientConfigError,
    ConditionEvaluationError,
    DateTimeConversionError,
    DomainError,
    EntityInitError,
    ExportConfigError,
    GeneratorConfigError,
    IncludeError,
    InvalidDatasetError,
    InvalidLocaleError,
    InvalidSourceError,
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
    attach_cause,
)
from datamimic_ce.errors.catalog import IssueCode
from datamimic_ce.errors.codes import ErrorCode
from datamimic_ce.errors.context import DescriptorLocation
from datamimic_ce.errors.descriptor_contracts import DescriptorCarrierLike
from datamimic_ce.errors.formatters import (
    client_config_message,
    condition_evaluation_message,
    dataset_message,
    datetime_conversion_message,
    descriptor_hint,
    descriptor_hint_if_missing,
    entity_init_error_message,
    export_config_message,
    generator_config_message,
    include_message,
    invalid_locale_message,
    invalid_source_message,
    issue_sentence,
    operation_message,
    parser_validation_message,
    rule_error_message,
    runtime_config_message,
    task_config_message,
    warning_message,
)


# The warnings of one run, for a caller that reports them by code and fields (authoring, #404), not as log text.
@dataclass(frozen=True)
class CollectedWarning:
    """One catalog warning by code and, for a script warning, the script file name and line."""

    code: IssueCode
    script: str | None = None
    line: int | None = None


@dataclass(frozen=True)
class _WarningState:
    emitted: set[tuple[int, str]]
    collected: list[CollectedWarning] | None


# Workers outside the runtime lifecycle retain process-local deduplication.
_process_warning_state = _WarningState(set(), None)
_warning_state: ContextVar[_WarningState | None] = ContextVar("warning_state", default=None)


def _current_warning_state() -> _WarningState:
    state = _warning_state.get()
    return _process_warning_state if state is None else state


class _TaskWarningScope(AbstractContextManager[None]):
    def __init__(self, state: _WarningState) -> None:
        self._state = state

    def __enter__(self) -> None:
        self._token: Token[_WarningState | None] = _warning_state.set(self._state)

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        _warning_state.reset(self._token)


def task_warning_scope() -> AbstractContextManager[None]:
    """Give each run its own warning history without rewriting frozen exceptions."""
    return _TaskWarningScope(_WarningState(set(), _current_warning_state().collected))


@contextmanager
def collect_task_warnings() -> Iterator[list[CollectedWarning]]:
    """Collect each catalog warning emitted in this scope, also one that the log shows only once."""
    found: list[CollectedWarning] = []
    with _TaskWarningScope(_WarningState(_current_warning_state().emitted, found)):
        yield found


def task_warning(*, code: IssueCode, once: bool = True, **kwargs: object) -> None:
    """Emit a catalog warning once per rendered message in this run (or process outside a run).

    ``once=False`` always emits.

    The warning analog of ``task_config_error`` — same catalog, same drift-gated templating, same
    maintenance — differing only in that a warning is logged, not raised (severity is data on the
    IssueDefinition; a non-WARNING code here is a wiring bug)."""
    import logging

    from datamimic_ce.errors.catalog import get_issue_definition
    from datamimic_ce.errors.codes import IssueSeverity
    from datamimic_ce.errors.formatters import DEFAULT_LOGGER_NAME

    logger = logging.getLogger(DEFAULT_LOGGER_NAME)

    if get_issue_definition(code).severity is not IssueSeverity.WARNING:
        raise ValueError(f"{code} is not a WARNING-severity issue; raise it with the error factory instead.")
    warning_state = _current_warning_state()
    collected = warning_state.collected
    if collected is not None:
        script, line = kwargs.get("script"), kwargs.get("line")
        collected.append(
            CollectedWarning(code, script if isinstance(script, str) else None, line if isinstance(line, int) else None)
        )
    msg = warning_message(code=code, **kwargs)
    key = (os.getpid(), msg)
    emitted_warnings = warning_state.emitted
    if not once or key not in emitted_warnings:
        if once:
            emitted_warnings.add(key)
        logger.warning("%s", msg)


def _append_descriptor_hint(message: str, ctx: DescriptorCarrierLike | None, descriptor_name: str | None) -> str:
    hint = descriptor_hint_if_missing(message, ctx, descriptor_name)
    if not hint:
        return message
    normalized = message.rstrip()
    if normalized.endswith((".", "!", "?", ":", ";")):
        normalized = normalized[:-1].rstrip()
    return f"{normalized}{hint}"


def tag_user_error(err: Exception) -> Exception:
    """Wrap an exception as a user-facing config error (for log UX)."""
    if isinstance(err, (UserErrorBase, DomainError)):
        # WHY: preserve typed user errors rather than re-wrapping and losing context.
        return err
    # WHY: avoid dynamic class creation without a proven multiprocessing requirement.
    cls = UserValueError if isinstance(err, ValueError) else UserRuntimeError
    return attach_cause(cls(str(err)), err, cls)


@overload
def user_error(
    message: str,
    *,
    ctx: DescriptorCarrierLike | None = None,
    descriptor_name: str | None = None,
    exc_type: type[ValueError],
) -> ValueError: ...


@overload
def user_error(
    message: str,
    *,
    ctx: DescriptorCarrierLike | None = None,
    descriptor_name: str | None = None,
    exc_type: type[RuntimeError] = RuntimeError,
) -> RuntimeError: ...


def user_error(
    message: str,
    *,
    ctx: DescriptorCarrierLike | None = None,
    descriptor_name: str | None = None,
    exc_type: type[ValueError] | type[RuntimeError] = RuntimeError,
) -> ValueError | RuntimeError:
    """Create a user-facing error with descriptor context attached."""
    if exc_type in (RuntimeError, ValueError):
        # Allowed base exception types; we always wrap into the stable user-facing variants below.
        pass
    elif issubclass(exc_type, UserErrorBase):
        # WHY: typed user errors must be created via factories (SPOT) to keep codes/templates consistent.
        raise ValueError("Use factory helpers for typed user errors (invalid exc_type).")
    else:
        # WHY: keep the user-facing wrapper taxonomy small and stable (pickling + log UX).
        raise ValueError("user_error supports only ValueError/RuntimeError.")
    # WHY: stable mapping to static user error wrappers keeps behavior deterministic.
    cls = UserValueError if issubclass(exc_type, ValueError) else UserRuntimeError
    return cls(f"{message}{descriptor_hint(ctx, descriptor_name)}")


def invalid_dataset_error(
    *,
    dataset: str | None,
    entity: str | None = None,
    ctx: DescriptorCarrierLike | None = None,
    descriptor_name: str | None = None,
) -> InvalidDatasetError:
    msg = dataset_message(dataset=dataset, entity=entity)
    msg = f"{msg}{descriptor_hint(ctx, descriptor_name)}"
    return InvalidDatasetError(msg, dataset=dataset)


def datetime_conversion_error(
    *,
    element_tag: str,
    name: str,
    in_fmt: str | None,
    out_fmt: str | None,
    cause: str,
    input_empty: bool = False,
    ctx: DescriptorCarrierLike | None = None,
    descriptor_name: str | None = None,
    location: DescriptorLocation | None = None,
) -> DateTimeConversionError:
    msg = datetime_conversion_message(
        element_tag=element_tag,
        name=name,
        in_fmt=in_fmt,
        out_fmt=out_fmt,
        cause=cause,
        input_empty=input_empty,
    )
    msg = f"{msg}{descriptor_hint(ctx, descriptor_name)}"
    return DateTimeConversionError(msg, location=location)


def entity_init_error(
    *,
    var_name: str,
    entity: str,
    cause: str,
    ctx: DescriptorCarrierLike | None = None,
    descriptor_name: str | None = None,
) -> EntityInitError:
    msg = entity_init_error_message(var_name=var_name, entity=entity, cause=cause)
    msg = f"{msg}{descriptor_hint(ctx, descriptor_name)}"
    return EntityInitError(msg)


def invalid_source_error(
    *,
    code: IssueCode,
    guidance: str | None = None,
    ctx: DescriptorCarrierLike | None = None,
    descriptor_name: str | None = None,
    location: DescriptorLocation | None = None,
    **kwargs: object,
) -> InvalidSourceError:
    msg = invalid_source_message(code=code, guidance=guidance, **kwargs)
    msg = _append_descriptor_hint(msg, ctx, descriptor_name)
    if code is IssueCode.SOURCE_FILE_NOT_FOUND:
        return MissingSourceError(msg, issue_code=code, location=location)
    return InvalidSourceError(msg, issue_code=code, location=location)


_OUTSIDE_SOURCE_REMEDIATION = (
    "Write the source relative to the project directory, without '..', or copy the file into the project."
)
_OUTSIDE_WORKSPACE_REASON = "A workspace resource resolves outside the authoring workspace."
_OUTSIDE_WORKSPACE_REMEDIATION = (
    "Write the resource relative to the project directory, without '..', or copy the file into the project."
)


def source_outside_reason(source: str) -> str | None:
    """Why a source value, as written, leaves the project, or None when it does not. Bounded execution still checks
    the resolved path against the workspace on its own (symbolic links included); this is the reportable reason."""
    posix = source.replace("\\", "/")
    path = PurePosixPath(posix)
    if PureWindowsPath(source).drive:
        return "a drive or UNC path"
    if path.is_absolute():
        return "an absolute path"
    if os.pardir in path.parts:
        return "a path that leaves the project with '..'"
    return None


def source_leaves_project(source: str) -> bool:
    """Whether a source value, as written, names a path outside the project. Reports show only the file name of such
    a value, and lint does not check it."""
    return source_outside_reason(source) is not None


# Sources resolve against the entry's directory, so resolved containment catches a parent escape and a symbolic-link
# escape. These forms stay outside whichever host resolves them: a drive or UNC value is a literal relative name on
# POSIX, and an absolute value is host-specific. In bounded execution the reader scope therefore refuses them before
# the read, including for included steps. A parent part that resolves back inside is not refused: containment is the
# decision, and this predicate only names the reason and the shown name when containment actually refuses a value.
# Normal runtime reads keep their filesystem behavior and never activate this policy.
_PRE_READ_OUTSIDE_REASONS = ("an absolute path", "a drive or UNC path")

# The bounded executor opens this scope explicitly in its private child. It is not a global or environment switch:
# outside it, a source read only locates an error that the normal filesystem read already raised (#858). A lower-layer
# ContextVar keeps `errors` independent of the engine's resource-reader context while crossing the worker boundary.
_source_containment: ContextVar[bool] = ContextVar("source_containment", default=False)


@contextmanager
def bounded_source_read_scope() -> Iterator[None]:
    """Activate the #859 source-containment policy for one bounded authoring execution.

    `authoring dry-run`, bounded `authoring run` and Build run inside it; `datamimic run`, `run-project`'s real run
    and the Python API do not. The token is context-local, so nesting and worker processes cannot leak the policy.
    """
    token = _source_containment.set(True)
    try:
        yield
    finally:
        _source_containment.reset(token)


def _outside_source_text(source: str) -> tuple[str, str, str] | None:
    reason = source_outside_reason(source)
    if reason is None:
        return None
    shown = shown_source_path(source)
    return shown, reason, f"Source '{shown}' is {reason}."


def _outside_source_error(
    message: str,
    *,
    location: DescriptorLocation | None,
    build_reason: str,
    remediation: str = _OUTSIDE_SOURCE_REMEDIATION,
) -> SourceOutsideProjectError:
    return SourceOutsideProjectError(
        message,
        issue_code=IssueCode.PARSER_VALIDATION_FAILED,
        location=location,
        build_reason=build_reason,
        build_remediation=remediation,
    )


def source_outside_project_error(
    source: str,
    element_tag: str,
    *,
    line: int | None,
    descriptor_path: str | None = None,
    include_chain: tuple[str, ...] = (),
) -> SourceOutsideProjectError:
    """The located refusal of a source value whose own text leaves the project (#859). The reason and the shown name
    come from the same predicate as every other report of an outside source, so no host path is carried."""
    text = _outside_source_text(source)
    if text is None:
        raise ValueError("source does not leave the project")
    shown, reason, build_reason = text
    location = DescriptorLocation(
        element_tag,
        attribute="source",
        descriptor_path=descriptor_path,
        line=line,
        include_chain=include_chain,
    )
    return _outside_source_error(
        parser_validation_message(
            code=IssueCode.PARSER_VALIDATION_FAILED,
            details=f"Source '{shown}' is {reason}; write a project-relative source.",
            guidance=_OUTSIDE_SOURCE_REMEDIATION,
            location=location,
        ),
        location=location,
        build_reason=build_reason,
    )


def source_outside_workspace_error() -> SourceOutsideProjectError:
    """The contained reader's refusal before it locates a statement: no source text, so no claim about the reason."""
    return _outside_source_error(
        parser_validation_message(
            code=IssueCode.PARSER_VALIDATION_FAILED,
            details=_OUTSIDE_WORKSPACE_REASON,
            guidance=_OUTSIDE_WORKSPACE_REMEDIATION,
        ),
        location=None,
        build_reason=_OUTSIDE_WORKSPACE_REASON,
        remediation=_OUTSIDE_WORKSPACE_REMEDIATION,
    )


_OUTSIDE_WRITE_REASON = "a path that resolves outside the private bounded workspace"
_OUTSIDE_WRITE_REMEDIATION = (
    "Write file targets relative to the project directory, or use run-project for real outside output."
)

FileTargetCheck = Callable[[Path, DescriptorLocation, str], Path]
_file_target_check: ContextVar[FileTargetCheck | None] = ContextVar("dm_file_target_check", default=None)


def current_file_target_check() -> FileTargetCheck | None:
    """Capture the active bounded checker for callbacks that may run in another thread."""
    return _file_target_check.get()


@contextmanager
def file_target_scope(check: FileTargetCheck) -> Iterator[None]:
    """Install bounded authoring's file-target check without changing normal runtime behavior."""
    token = _file_target_check.set(check)
    try:
        yield
    finally:
        _file_target_check.reset(token)


def check_file_target(
    path: Path, location: DescriptorLocation, *, declared: str, base: Path | None = None
) -> Path | None:
    check = _file_target_check.get()
    if check is None:
        return None
    return check(path if base is None else base / path, location, declared)


def _shown_write_target(path: str) -> str:
    """Only a file name may leave a refused write; the value can name a host path or an alias inside the project."""
    return PureWindowsPath(path).name  # splits at either separator and after a drive


def outside_write_error(
    path: str | bytes | os.PathLike[str] | os.PathLike[bytes], *, location: DescriptorLocation | None = None
) -> SourceOutsideProjectError:
    """A bounded write target that resolves outside the private workspace (#869).

    The audit hook knows the path but not the statement; the runtime attaches the active statement's location. Only
    the file name crosses the worker boundary: the write target may name a host path.
    """
    text = os.fsdecode(path)
    shown = _shown_write_target(text)
    reason = source_outside_reason(text) or _OUTSIDE_WRITE_REASON
    details = f"File target '{shown}' is {reason}; write a project-relative target."
    return _outside_source_error(
        parser_validation_message(
            code=IssueCode.PARSER_VALIDATION_FAILED,
            details=details,
            guidance=_OUTSIDE_WRITE_REMEDIATION,
            location=location,
        ),
        location=location,
        build_reason=f"File target '{shown}' is {reason}.",
        remediation=_OUTSIDE_WRITE_REMEDIATION,
    )


def outside_target_project_error(
    target: str,
    element_tag: str,
    *,
    line: int | None,
    attribute: str,
    descriptor_path: str | None = None,
    include_chain: tuple[str, ...] = (),
) -> SourceOutsideProjectError:
    """The located refusal of a declared file target that leaves the private bounded workspace (#869).

    The value may name a host path, so the report shows only its file name. The issue code is the same I605 the
    outside-source refusal uses: both reject a project file path that bounded execution must not reach.
    """
    location = DescriptorLocation(
        element_tag,
        attribute=attribute,
        descriptor_path=descriptor_path,
        line=line,
        include_chain=include_chain,
    )
    return outside_write_error(target, location=location)


def locate_source_outside_project(
    error: SourceOutsideProjectError, *, source: str | None, element_tag: str, line: int | None
) -> None:
    """Give the reader's refusal the active statement's location, but only when the value itself leaves the project.
    A resolved escape through a symbolic link keeps its earlier, untyped diagnostic: the predicate states no reason
    that the written value does not carry."""
    text = _outside_source_text(source or "")
    if text is None:
        return
    shown, reason, build_reason = text
    location = DescriptorLocation(element_tag, attribute="source", line=line)
    error.locate_if_missing(
        location,
        message=parser_validation_message(
            code=IssueCode.PARSER_VALIDATION_FAILED,
            details=f"Source '{shown}' is {reason}; write a project-relative source.",
            guidance=_OUTSIDE_SOURCE_REMEDIATION,
            location=location,
        ),
        build_reason=build_reason,
        build_remediation=_OUTSIDE_SOURCE_REMEDIATION,
    )


def shown_source_path(source: str) -> str:
    """The source value as a report may show it: the project-relative path, or only the file name when the value
    leaves the project, because that value can name a host path."""
    if source_leaves_project(source):
        return PureWindowsPath(source).name  # splits at either separator and after a drive
    return PurePosixPath(source.replace("\\", "/")).as_posix()


class _LocatedSourceReadScope(AbstractContextManager[None]):
    def __init__(self, element_tag: str, *, line: int | None, source: str | None) -> None:
        self._element_tag = element_tag
        self._line = line
        self._source = source

    def __enter__(self) -> None:
        # Only bounded authoring refuses host-path syntax before the read, for included steps as well as the entry.
        # A normal run may read that file, as it did before #859. On POSIX a drive or UNC value resolves to a literal
        # name inside the workspace, so bounded containment alone would report a missing file. A '..' value is left
        # to containment, which knows whether it still resolves inside the project.
        if _source_containment.get() and source_outside_reason(self._source or "") in _PRE_READ_OUTSIDE_REASONS:
            raise source_outside_project_error(
                self._source or "",
                self._element_tag,
                line=self._line,
            )
        return None

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        if isinstance(exc_value, MissingSourceError) and exc_value.location is None:
            exc_value.locate_if_missing(
                DescriptorLocation(self._element_tag, attribute="source", line=self._line),
                build_reason=issue_sentence(
                    IssueCode.SOURCE_FILE_NOT_FOUND, name=shown_source_path(self._source or "")
                ),
            )
        elif isinstance(exc_value, SourceOutsideProjectError) and _source_containment.get():
            # A normal run never re-labels a read as an outside-source refusal; the bounded child may.
            locate_source_outside_project(
                exc_value, source=self._source, element_tag=self._element_tag, line=self._line
            )


def located_source_read(element_tag: str, *, line: int | None, source: str | None) -> AbstractContextManager[None]:
    """Run one statement's source read so that a missing file, or a refused outside path in bounded execution, names
    the statement: its step (the active descriptor and include chain), element, attribute ``source`` and line, and
    the shown path in the reason Build reports. Every runtime reader of a statement's source file reads inside this
    scope; the innermost scope wins. Only `bounded_source_read_scope` activates the outside-path refusal, so a normal
    run keeps its filesystem behavior. A class-based scope leaves unrelated frozen exceptions alone."""
    return _LocatedSourceReadScope(element_tag, line=line, source=source)


def export_config_error(
    *,
    code: IssueCode,
    guidance: str | None = None,
    ctx: DescriptorCarrierLike | None = None,
    descriptor_name: str | None = None,
    location: DescriptorLocation | None = None,
    **kwargs: object,
) -> ExportConfigError:
    msg = export_config_message(code=code, guidance=guidance, **kwargs)
    msg = _append_descriptor_hint(msg, ctx, descriptor_name)
    return ExportConfigError(msg, issue_code=code, location=location)


def include_error(
    *,
    code: IssueCode,
    guidance: str | None = None,
    ctx: DescriptorCarrierLike | None = None,
    descriptor_name: str | None = None,
    location: DescriptorLocation | None = None,
    **kwargs: object,
) -> IncludeError:
    msg = include_message(code=code, guidance=guidance, **kwargs)
    msg = f"{msg}{descriptor_hint(ctx, descriptor_name)}"
    error_type = MissingIncludeError if code is IssueCode.INCLUDE_FILE_NOT_FOUND else IncludeError
    return error_type(msg, issue_code=code, location=location)


def generator_config_error(
    *,
    code: IssueCode | None = None,
    reason: str | None = None,
    guidance: str | None = None,
    ctx: DescriptorCarrierLike | None = None,
    descriptor_name: str | None = None,
    location: DescriptorLocation | None = None,
    **kwargs: object,
) -> GeneratorConfigError:
    inline_descriptor = code == IssueCode.GENERATOR_CREATE_FAILED
    if inline_descriptor:
        kwargs["descriptor"] = descriptor_hint(ctx, descriptor_name) or kwargs.get("descriptor", "")
    msg = generator_config_message(code=code, reason=reason, guidance=guidance, **kwargs)
    if not inline_descriptor:
        msg = f"{msg}{descriptor_hint(ctx, descriptor_name)}"
    return GeneratorConfigError(msg, issue_code=code, location=location, constructor_reason=reason)


def condition_evaluation_error(
    *,
    code: IssueCode,
    guidance: str | None = None,
    ctx: DescriptorCarrierLike | None = None,
    descriptor_name: str | None = None,
    location: DescriptorLocation | None = None,
    **kwargs: object,
) -> ConditionEvaluationError:
    msg = condition_evaluation_message(code=code, guidance=guidance, **kwargs)
    msg = f"{msg}{descriptor_hint(ctx, descriptor_name)}"
    return ConditionEvaluationError(msg, issue_code=code, location=location)


def parser_validation_error(
    *,
    code: IssueCode,
    guidance: str | None = None,
    ctx: DescriptorCarrierLike | None = None,
    descriptor_name: str | None = None,
    location: DescriptorLocation | None = None,
    validation_errors: tuple[dict[str, object], ...] = (),
    **kwargs: object,
) -> ParserValidationError:
    msg = parser_validation_message(code=code, guidance=guidance, location=location, **kwargs)
    msg = f"{msg}{descriptor_hint_if_missing(msg, ctx, descriptor_name)}"
    error_type = MissingDescriptorError if code is IssueCode.PARSER_DESCRIPTOR_NOT_FOUND else ParserValidationError
    return error_type(msg, issue_code=code, location=location, validation_errors=validation_errors)


def client_config_error(
    *,
    code: IssueCode,
    guidance: str | None = None,
    ctx: DescriptorCarrierLike | None = None,
    descriptor_name: str | None = None,
    location: DescriptorLocation | None = None,
    **kwargs: object,
) -> ClientConfigError:
    msg = client_config_message(code=code, guidance=guidance, **kwargs)
    msg = f"{msg}{descriptor_hint(ctx, descriptor_name)}"
    return ClientConfigError(msg, issue_code=code, location=location)


def runtime_config_error(
    *,
    code: IssueCode,
    guidance: str | None = None,
    ctx: DescriptorCarrierLike | None = None,
    descriptor_name: str | None = None,
    location: DescriptorLocation | None = None,
    **kwargs: object,
) -> RuntimeConfigError:
    msg = runtime_config_message(code=code, guidance=guidance, **kwargs)
    msg = f"{msg}{descriptor_hint(ctx, descriptor_name)}"
    return RuntimeConfigError(msg, issue_code=code, location=location)


def task_config_error(
    *,
    code: IssueCode,
    guidance: str | None = None,
    ctx: DescriptorCarrierLike | None = None,
    descriptor_name: str | None = None,
    location: DescriptorLocation | None = None,
    shown_in_build: bool = False,
    kept_rows: int | None = None,
    **kwargs: object,
) -> TaskConfigError:
    script_error = code == IssueCode.TASK_SCRIPT_ERROR
    if script_error:
        kwargs["descriptor"] = descriptor_hint(ctx, descriptor_name) or kwargs.get("descriptor", "")
    plain = task_config_message(code=code, guidance=guidance, issue_only=False, **kwargs)
    msg = plain if script_error else _append_descriptor_hint(plain, ctx, descriptor_name)
    build_reason = task_config_message(code=code, guidance=None, issue_only=True, **kwargs) if shown_in_build else None
    return TaskConfigError(msg, issue_code=code, location=location, build_reason=build_reason, kept_rows=kept_rows)


def operation_error(
    *,
    code: IssueCode,
    guidance: str | None = None,
    ctx: DescriptorCarrierLike | None = None,
    descriptor_name: str | None = None,
    location: DescriptorLocation | None = None,
    build_reason: str | None = None,
    build_remediation: str | None = None,
    **kwargs: object,
) -> OperationError:
    msg = operation_message(code=code, guidance=guidance, **kwargs)
    msg = f"{msg}{descriptor_hint(ctx, descriptor_name)}"
    return OperationError(
        msg, issue_code=code, location=location, build_reason=build_reason, build_remediation=build_remediation
    )


def rule_evaluation_error(
    *,
    expr: str,
    element_tag: str,
    ctx: DescriptorCarrierLike | None = None,
    descriptor_name: str | None = None,
    kind: str = "condition",
    cause: str | None = None,
) -> RuleEvaluationError:
    msg = rule_error_message(
        expr,
        element_tag=element_tag,
        ctx=ctx,
        descriptor_name=descriptor_name,
        kind=kind,
        cause=cause,
    )
    return RuleEvaluationError(msg)


def ensure_user_error(err: Exception) -> Exception:
    """Return the error if already user-facing, otherwise wrap it."""
    if isinstance(err, (UserErrorBase, DomainError)):
        return err
    return tag_user_error(err)


def invalid_locale_error(locale: str, *, hint: str, path: str, request_hash: str) -> InvalidLocaleError:
    return InvalidLocaleError(
        code=ErrorCode.INVALID_LOCALE,
        message=invalid_locale_message(locale),
        hint=hint,
        path=path,
        request_hash=request_hash,
        locale=locale,
    )


def missing_memstore_product_error(product_type: str | None) -> MissingMemstoreProductError:
    return MissingMemstoreProductError(f"Data naming '{product_type}' is empty in memstore", product_type=product_type)
