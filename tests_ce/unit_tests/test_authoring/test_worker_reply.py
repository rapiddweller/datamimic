# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

"""The bounded worker reply is a versioned data envelope; the parent rebuilds no Python object graph (#837)."""

import json
from datetime import datetime, timedelta, tzinfo
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from datamimic_ce.authoring.adapters import dryrun
from datamimic_ce.authoring.adapters.bounded_executor import _decode_reply
from datamimic_ce.authoring.adapters.worker_messages import (
    _MAX_CAUSE_TYPES,
    MAX_ERROR_CHAIN,
    NATIVE_CAUSE_TYPES,
    USER_ERROR_TYPES,
    CountBoundaryKind,
    DomainErrorFacts,
    ExternalCauseFacts,
    NativeCauseFacts,
    ProductBudget,
    UnsupportedErrorState,
    UserErrorFacts,
    WorkerFailure,
    WorkerSuccess,
    _cause_facts,
    error_chain,
    exception_hint_chain,
    facts_hint_chain,
)
from datamimic_ce.authoring.adapters.worker_reply import (
    MAX_REPLY_BYTES,
    ReplyRefused,
    UnencodableReason,
    decode_worker_reply,
    encode_worker_reply,
    unencodable_reply,
)
from datamimic_ce.authoring.domain.capture import SmokeExportCapture
from datamimic_ce.authoring.domain.diagnostics import AuthoringSystemDiagnosticCode
from datamimic_ce.authoring.domain.requests import BoundedExecutionRequest
from datamimic_ce.errors import (
    DescriptorLocation,
    DomainError,
    DomainErrorCode,
    ErrorCode,
    ExternalFailureCause,
    GeneratorConfigError,
    InvalidLocaleError,
    IssueCode,
    MissingMemstoreProductError,
    TaskConfigError,
    UserErrorBase,
    generator_config_error,
    task_config_error,
)

_SUCCESS = WorkerSuccess(
    captured={"items": ({"id": 1},)},
    budgets=(
        ProductBudget(
            name="items",
            parent_name=None,
            requested_per_parent=1,
            explicit_count=True,
            count_kind=CountBoundaryKind.STATIC,
            source_rows_per_parent=None,
            source_exhaustible=False,
            memstore_source=None,
            source_offset=0,
            cyclic=False,
            output_multiplier=1,
            bounded_without_cap=True,
            cap_applied=False,
            reason="one literal row",
        ),
    ),
    smoke_diagnostics=(),
    smoke_export=SmokeExportCapture.not_requested(),
)


def _document(message=_SUCCESS) -> dict:
    return json.loads(encode_worker_reply(message))


def _payload(document: dict) -> bytes:
    return json.dumps(document).encode("utf-8")


def _refusal(payload: bytes) -> str:
    with pytest.raises(ReplyRefused) as refused:
        decode_worker_reply(payload)
    evidence = _decode_reply(payload, BoundedExecutionRequest(xml="<setup/>"), Path(__file__).parent)
    [diagnostic] = evidence.diagnostics
    # The message stays the one users already see; the reason makes it actionable.
    assert diagnostic.code is AuthoringSystemDiagnosticCode.SERIALIZATION
    assert diagnostic.message == "Bounded child returned invalid capture evidence."
    assert diagnostic.actual == {"reason": refused.value.reason}
    return refused.value.reason


def test_a_valid_success_reply_round_trips_with_version_one() -> None:
    document = _document()
    assert document["version"] == 1 and document["kind"] == "success"
    assert decode_worker_reply(_payload(document)) == _SUCCESS


@pytest.mark.parametrize(
    ("version", "reason"),
    [
        (2, "reply version is not supported; this parent reads version 1 only"),
        (0, "reply version is not supported; this parent reads version 1 only"),
        ("1", "reply version is not supported; this parent reads version 1 only"),
        (True, "reply version is not supported; this parent reads version 1 only"),
        (None, "reply version is not supported; this parent reads version 1 only"),
    ],
)
def test_an_unknown_version_is_refused_before_any_other_field(version, reason) -> None:
    document = _document()
    document["version"] = version
    # Another field is malformed as well: the version check runs first and names the version.
    document["success"]["budgets"] = "not budgets"
    assert _refusal(_payload(document)) == reason


def test_a_missing_version_is_refused() -> None:
    document = _document()
    del document["version"]
    assert _refusal(_payload(document)) == "reply version is not supported; this parent reads version 1 only"


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        (lambda d: d["success"].pop("budgets"), "reply field success.budgets is missing"),
        (lambda d: d["success"].update(read_files=[1]), "reply field success.read_files.0 is malformed"),
        (lambda d: d.update(kind="other"), "reply field kind is malformed"),
        (lambda d: d.update(success=None), "reply field success is malformed"),
        (lambda d: d.update(failure={}), "reply field failure is malformed"),
    ],
)
def test_missing_or_malformed_fields_are_refused_with_their_path(change, reason) -> None:
    document = _document()
    change(document)
    assert _refusal(_payload(document)) == reason


def test_the_byte_limit_is_checked_before_parsing() -> None:
    payload = encode_worker_reply(_SUCCESS)
    oversized = payload[:-1] + b" " * (MAX_REPLY_BYTES - len(payload) + 1) + payload[-1:]
    assert len(oversized) == MAX_REPLY_BYTES + 1
    assert _refusal(oversized) == "reply exceeds its byte limit"
    at_limit = payload[:-1] + b" " * (MAX_REPLY_BYTES - len(payload)) + payload[-1:]
    assert decode_worker_reply(at_limit) == _SUCCESS


@pytest.mark.parametrize(
    ("payload", "reason"),
    [
        (b"\x80\x04K\x01.", "reply is not a JSON document"),
        (b"[1]", "reply is not a JSON object"),
        (b'{"version": 1, "version": 1}', "reply contains a duplicate key"),
        (b'{"version": 1, "kind": "success", "x": NaN}', "reply contains a non-finite number"),
        (b"[" * 100_000, "reply is not a JSON document"),
    ],
    ids=["pickle", "array", "duplicate_key", "nan", "deep"],
)
def test_non_documents_are_refused(payload, reason) -> None:
    assert _refusal(payload) == reason


def test_an_indirect_missing_ancestor_is_refused() -> None:
    """A parent that exists but whose own parent does not must not escape as KeyError (#856 review)."""
    document = _document()
    child = dict(document["success"]["budgets"][0])
    child["name"] = "child"
    child["parent_name"] = "parent"
    parent = dict(child)
    parent["name"] = "parent"
    parent["parent_name"] = "missing"
    document["success"]["budgets"] = [child, parent]
    document["success"]["captured"] = {"child": [], "parent": []}
    assert _refusal(_payload(document)) == "reply capture evidence is inconsistent"


def test_a_duplicate_row_key_is_refused() -> None:
    payload = encode_worker_reply(_SUCCESS).replace(b'{"id":1}', b'{"id":1,"id":2}')
    assert _refusal(payload) == "reply contains a duplicate key"


def _failure_document(error: BaseException) -> dict:
    return _document(WorkerFailure(message="failed", fix_hint="repair", error=error_chain(error)))


@pytest.mark.parametrize(
    ("position", "field", "value"),
    [(0, "error_type", "NotAnError"), (0, "error_type", "object"), (1, "error_type", "builtins.KeyboardInterrupt")],
)
def test_an_unregistered_error_type_is_refused(position, field, value) -> None:
    error = task_config_error(code=IssueCode.TASK_ASSERT_FAILED, condition="c", extra="")
    error.__cause__ = KeyError("k")
    document = _failure_document(error)
    document["failure"]["error"][position][field] = value
    assert _refusal(_payload(document)) == "reply names an unregistered error type"


def test_a_native_cause_must_end_the_chain() -> None:
    error = task_config_error(code=IssueCode.TASK_ASSERT_FAILED, condition="c", extra="")
    error.__cause__ = KeyError("k")
    document = _failure_document(error)
    chain = document["failure"]["error"]
    document["failure"]["error"] = [chain[0], chain[1], chain[0]]
    assert _refusal(_payload(document)).startswith("reply field failure")


def test_a_field_of_another_error_class_is_refused() -> None:
    error = task_config_error(code=IssueCode.TASK_ASSERT_FAILED, condition="c", extra="")
    document = _failure_document(error)
    document["failure"]["error"][0]["dataset"] = "forged"
    assert _refusal(_payload(document)).startswith("reply field failure.error.0")


class _OwnZone(tzinfo):
    def utcoffset(self, dt):
        return timedelta(hours=1)


def test_an_unencodable_capture_value_becomes_an_unencodable_reply() -> None:
    # A str subclass never gets here: the typed message already holds a plain str, as the pickle did.
    for value in (datetime(2026, 1, 1, tzinfo=ZoneInfo("UTC")), datetime(2026, 1, 1, tzinfo=_OwnZone())):
        message = WorkerSuccess(
            captured={"items": ({"id": value},)},
            budgets=_SUCCESS.budgets,
            smoke_diagnostics=(),
            smoke_export=SmokeExportCapture.not_requested(),
        )
        payload = encode_worker_reply(message)
        assert json.loads(payload) == {"version": 1, "kind": "unencodable", "reason": "unsupported_capture_value"}
        assert _refusal(payload) == "the child could not encode its evidence: unsupported_capture_value"


def test_an_unregistered_user_error_has_no_facts() -> None:
    class ProjectError(UserErrorBase):
        pass

    with pytest.raises(UnsupportedErrorState):
        error_chain(ProjectError("m"))
    payload = unencodable_reply(UnencodableReason.ERROR)
    assert _refusal(payload) == "the child could not encode its evidence: unsupported_error_state"


def _user_error_subclasses(base: type) -> set[type]:
    found = set()
    for subclass in base.__subclasses__():
        if subclass.__module__.startswith("datamimic_ce."):
            found |= {subclass, *_user_error_subclasses(subclass)}
    return found


def test_every_ce_user_error_class_is_registered_and_its_pickle_state_crosses() -> None:
    assert _user_error_subclasses(UserErrorBase) | {UserErrorBase} == set(USER_ERROR_TYPES.values())
    for error_type in USER_ERROR_TYPES.values():
        error = error_type("message")
        error.issue_code = IssueCode.TASK_ASSERT_FAILED
        error.location = DescriptorLocation("generate", attribute="count", line=3)
        error.build_reason = "reason"
        error.build_remediation = "remediation"
        [facts] = error_chain(error)
        assert isinstance(facts, UserErrorFacts) and facts.registered_type is error_type
        state = error.pickle_state()
        assert facts.model_dump(include=set(state) - {"location", "validation_errors"}) == {
            key: value for key, value in state.items() if key not in {"location", "validation_errors"}
        }
        assert facts.location.descriptor_location() == error.location


def test_a_user_error_facts_round_trip_keeps_every_field() -> None:
    error = task_config_error(
        code=IssueCode.TASK_TOTAL_ROW_BUDGET_EXCEEDED,
        limit=5,
        location=DescriptorLocation("generate", attribute="where", descriptor_path="steps/a.xml", line=2, column=4),
    )
    error.kept_rows = 9
    error.build_reason = "safe reason"
    decoded = decode_worker_reply(
        encode_worker_reply(WorkerFailure(message="m", fix_hint="h", error=error_chain(error)))
    )
    [facts] = decoded.error
    assert facts == UserErrorFacts.of(error)
    assert (facts.kept_rows, facts.build_reason, facts.issue_code) == (9, "safe reason", error.issue_code)


@pytest.mark.parametrize("locale", [False, True])
def test_domain_error_facts_keep_their_fields_and_collapse_causes(locale) -> None:
    fields = {
        "code": ErrorCode.INVALID_LOCALE if locale else DomainErrorCode.SCHEMA_VALIDATION_FAILED,
        "message": "m",
        "hint": "h",
        "path": "/p",
        "request_hash": "r",
        "details": {"errors": [{"message": "x", "path": ["a", 0]}]},
    }
    error = InvalidLocaleError(**fields, locale="xx_XX") if locale else DomainError(**fields)
    inner = KeyError("k")
    middle = ValueError("v")
    middle.__cause__ = inner
    with pytest.raises(DomainError):
        raise error from middle  # a frozen Domain error takes its cause only through raise
    decoded = decode_worker_reply(
        encode_worker_reply(WorkerFailure(message="m", fix_hint="h", error=error_chain(error)))
    )
    top, cause = decoded.error
    assert isinstance(top, DomainErrorFacts) and top.registered_type is type(error)
    assert top.model_dump(exclude={"kind", "error_type", "locale"}) == {**fields, "code": fields["code"]}
    assert top.locale == ("xx_XX" if locale else None)
    assert cause == ExternalCauseFacts(
        vendor_type="builtins.ValueError", cause_types=("builtins.ValueError", "builtins.KeyError")
    )


def test_worker_rejects_non_json_domain_details_without_changing_the_error() -> None:
    details = {"private": object()}
    error = DomainError(DomainErrorCode.INVALID_REQUEST, "m", None, "/p", "r", details)
    with pytest.raises(UnsupportedErrorState):
        error_chain(error)
    assert error.details is details


class _ProjectValueError(ValueError):
    pass


_ProjectValueError.__module__ = "project_lib"


@pytest.mark.parametrize(
    ("cause", "expected"),
    [
        (KeyError("k"), NativeCauseFacts(error_type="builtins.KeyError")),
        # A standard-library cause outside the registry crosses as its nearest registered ancestor (#837).
        (UnicodeDecodeError("utf-8", b"\xff", 0, 1, "bad"), NativeCauseFacts(error_type="builtins.ValueError")),
        (ModuleNotFoundError("m"), NativeCauseFacts(error_type="builtins.ImportError")),
        (
            _ProjectValueError("p"),
            ExternalCauseFacts(
                vendor_type="project_lib._ProjectValueError", cause_types=("project_lib._ProjectValueError",)
            ),
        ),
        (
            ExternalFailureCause("vendor.Error", ("vendor.Error", "builtins.OSError")),
            ExternalCauseFacts(vendor_type="vendor.Error", cause_types=("vendor.Error", "builtins.OSError")),
        ),
    ],
    ids=["registered", "stdlib_subclass", "stdlib_import", "project_class", "external"],
)
def test_the_transport_check_classifies_each_cause(cause, expected) -> None:
    error = task_config_error(code=IssueCode.TASK_EXPRESSION_EVAL_FAILED, expr="e", error="E")
    error.__cause__ = cause
    assert error_chain(error)[1] == expected
    assert set(NATIVE_CAUSE_TYPES) >= {expected.error_type} if isinstance(expected, NativeCauseFacts) else True


def test_an_external_vendor_is_kept_when_its_chain_closes_immediately() -> None:
    """The vendor type is established before the loop, so no empty list is indexed (#861)."""
    cause = _ProjectValueError("p")
    cause.__cause__ = cause
    error = task_config_error(code=IssueCode.TASK_EXPRESSION_EVAL_FAILED, expr="e", error="E")
    error.__cause__ = cause
    assert error_chain(error)[1] == ExternalCauseFacts(
        vendor_type="project_lib._ProjectValueError", cause_types=("project_lib._ProjectValueError",)
    )


@pytest.mark.parametrize(
    ("links", "expected"),
    [(1, 1), (15, 15), (16, 16), (17, _MAX_CAUSE_TYPES)],
)
def test_external_cause_types_keep_the_vendor_and_respect_the_cap(links, expected) -> None:
    """The external cause walk, not the separate user-error chain, owns this depth cap (#861)."""
    nodes = [_ProjectValueError(str(index)) for index in range(links)]
    for node, following in zip(nodes, nodes[1:], strict=False):
        node.__cause__ = following
    facts = _cause_facts(nodes[0])
    assert facts.vendor_type == "project_lib._ProjectValueError"
    assert len(facts.cause_types) == expected
    assert facts.cause_types[0] == facts.vendor_type
    assert all(name == facts.vendor_type for name in facts.cause_types)


def test_external_cause_types_deduplicate_by_identity_not_by_type() -> None:
    first = _ProjectValueError("first")
    second = _ProjectValueError("second")
    third = _ProjectValueError("third")
    first.__cause__ = second
    second.__cause__ = third
    third.__cause__ = second
    facts = _cause_facts(first)
    assert facts.cause_types == ("project_lib._ProjectValueError",) * 3


def test_a_long_or_cyclic_chain_is_cut() -> None:
    first = task_config_error(code=IssueCode.TASK_ASSERT_FAILED, condition="c", extra="")
    second = task_config_error(code=IssueCode.TASK_ASSERT_FAILED, condition="c", extra="")
    first.__cause__ = second
    second.__cause__ = first
    assert len(error_chain(first)) == 2
    current = first
    for _ in range(MAX_ERROR_CHAIN + 5):
        nested = task_config_error(code=IssueCode.TASK_ASSERT_FAILED, condition="c", extra="")
        current.__cause__ = nested
        current = nested
    assert len(error_chain(first)) == MAX_ERROR_CHAIN


def _expression_error(cause: BaseException | None, attribute: str = "script") -> TaskConfigError:
    error = task_config_error(
        code=IssueCode.TASK_EXPRESSION_EVAL_FAILED,
        expr="e",
        error="E",
        location=DescriptorLocation("key", attribute=attribute),
    )
    error.__cause__ = cause
    return error


def _kept_rows_error() -> TaskConfigError:
    error = task_config_error(code=IssueCode.TASK_TOTAL_ROW_BUDGET_EXCEEDED, limit=5)
    error.kept_rows = 7
    return error


def _remediated_error() -> UserErrorBase:
    error = _expression_error(None)
    error.build_remediation = "Start the database."
    return error


def _wrapped_memstore_error() -> UserErrorBase:
    error = generator_config_error(reason="outer")
    error.__cause__ = MissingMemstoreProductError("empty", product_type="p")
    return error


@pytest.mark.parametrize(
    "error",
    [
        _expression_error(NameError("n")),
        _expression_error(AttributeError("a")),
        _expression_error(TypeError("t")),
        _expression_error(ValueError("v")),
        _expression_error(UnicodeDecodeError("utf-8", b"\xff", 0, 1, "bad")),
        _expression_error(PermissionError("p")),
        _expression_error(ExternalFailureCause("vendor.Error", ("vendor.Error",))),
        _expression_error(ZeroDivisionError("z")),
        _expression_error(NameError("n"), attribute="count"),
        _expression_error(ValueError("v"), attribute="count"),
        _expression_error(NameError("n"), attribute="where"),
        _kept_rows_error(),
        _remediated_error(),
        _wrapped_memstore_error(),
        generator_config_error(reason="BinaryGenerator lengths must be >= 0"),
        DomainError(DomainErrorCode.INVALID_REQUEST, "m", "the domain hint", "/p", "r"),
        DomainError(DomainErrorCode.INVALID_REQUEST, "m", None, "/p", "r"),
    ],
    ids=lambda error: type(error).__name__,
)
def test_the_parent_hint_from_facts_equals_the_worker_hint_from_the_live_error(error) -> None:
    live = dryrun._runtime_hint(exception_hint_chain(error))
    decoded = decode_worker_reply(
        encode_worker_reply(WorkerFailure(message="m", fix_hint=live, error=error_chain(error)))
    )
    assert dryrun._runtime_hint(facts_hint_chain(decoded.error)) == live


def test_a_smoke_exporter_user_error_gets_its_catalog_remediation(tmp_path, monkeypatch) -> None:
    from datamimic_ce.engine.io import api

    def refuse(request):
        raise task_config_error(code=IssueCode.TASK_TOTAL_ROW_BUDGET_EXCEEDED, limit=5)

    monkeypatch.setattr(api, "smoke_export", refuse)
    diagnostic = dryrun._smoke_exporter(tmp_path, "task", "rows", "rows", [{"id": 1}], "JSON", {}, "|", "\n")
    assert diagnostic.code is IssueCode.TASK_TOTAL_ROW_BUDGET_EXCEEDED
    assert diagnostic.remediation == dryrun._runtime_hint(
        exception_hint_chain(task_config_error(code=IssueCode.TASK_TOTAL_ROW_BUDGET_EXCEEDED, limit=5))
    )


def test_a_forged_constructor_reason_is_refused_and_a_valid_one_crosses() -> None:
    error = generator_config_error(reason="safe constructor reason")
    decoded = decode_worker_reply(
        encode_worker_reply(WorkerFailure(message="m", fix_hint="h", error=error_chain(error)))
    )
    assert decoded.user_error.constructor_reason == "safe constructor reason"
    assert decoded.user_error.registered_type is GeneratorConfigError


_SURROGATES = "name-\udcff-\ud800"  # os.fsdecode of an undecodable byte, and a lone high surrogate


def test_a_lone_surrogate_string_round_trips_exactly() -> None:
    message = WorkerSuccess(
        captured={"items": ({"id": _SURROGATES, "nested": (_SURROGATES, [_SURROGATES])},)},
        budgets=_SUCCESS.budgets,
        smoke_diagnostics=(),
        smoke_export=SmokeExportCapture.not_requested(),
    )
    payload = encode_worker_reply(message)
    assert payload.isascii()
    decoded = decode_worker_reply(payload)
    assert decoded.captured == message.captured
    assert decoded.captured["items"][0]["id"].encode("utf-8", "surrogatepass") == _SURROGATES.encode(
        "utf-8", "surrogatepass"
    )


def test_a_lone_surrogate_from_a_real_bounded_run_is_captured() -> None:
    from datamimic_ce.authoring.adapters.bounded_executor import CeBoundedExecutor

    xml = (
        '<setup rngSeed="7"><generate name="files" count="2">'
        '<key name="name" script="\'report-\\udcff.csv\'"/></generate></setup>'
    )
    evidence = CeBoundedExecutor().execute(BoundedExecutionRequest(xml=xml, max_count=2))
    assert evidence.ok, evidence.diagnostics
    assert [row["name"] for row in evidence.captured.get("files").rows] == ["report-\udcff.csv"] * 2


def test_an_integer_above_the_digit_limit_is_refused_with_its_reason() -> None:
    payload = encode_worker_reply(_SUCCESS).replace(b'{"id":1}', b'{"id":' + b"9" * 5000 + b"}")
    assert _refusal(payload) == "reply contains an integer above the parser's digit limit"


def test_the_reason_names_schema_fields_only_never_reply_keys() -> None:
    document = _document()
    forged_name = "secret-customer-value-" + "x" * 100
    document["success"]["captured"] = {forged_name: "not rows"}
    reason = _refusal(_payload(document))
    assert forged_name not in reason and "secret" not in reason
    assert reason == "reply field success.captured.* is malformed"


def test_a_defect_after_decoding_is_not_reported_as_invalid_evidence(monkeypatch) -> None:
    from datamimic_ce.authoring.adapters import bounded_executor

    def defect(*args, **kwargs):
        raise ValueError("a programming error, not a reply problem")

    monkeypatch.setattr(bounded_executor, "_warning_diagnostics", defect)
    with pytest.raises(ValueError, match="programming error"):
        _decode_reply(encode_worker_reply(_SUCCESS), BoundedExecutionRequest(xml="<setup/>"), Path(__file__).parent)
