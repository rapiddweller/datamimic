"""Malformed captures cannot reach smoke or acceptance consumers."""

import json
from collections.abc import Callable
from datetime import UTC
from pathlib import Path

import pytest

from datamimic_ce.authoring.adapters import dryrun
from datamimic_ce.authoring.adapters.worker_messages import (
    CountBoundaryKind,
    ExternalCauseFacts,
    NativeCauseFacts,
    ProductBudget,
    UserErrorFacts,
    WorkerFailure,
    WorkerSuccess,
    error_chain,
    validated_worker_success,
)
from datamimic_ce.authoring.adapters.worker_reply import ReplyRefused, decode_worker_reply, encode_worker_reply
from datamimic_ce.authoring.domain.capture import SmokeExportCapture

# Forged replies are refused before the parent hashes any file the run read, so this root is never read.
_WORKSPACE = Path(__file__).parent


def _budget():
    return ProductBudget(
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
    )


def _success(**fields):
    return WorkerSuccess(
        **{
            "captured": {"items": ({"id": 1},)},
            "budgets": (_budget(),),
            "smoke_diagnostics": (),
            "smoke_export": SmokeExportCapture.not_requested(),
            **fields,
        }
    )


@pytest.mark.parametrize("rows", [(1,), ({"id": 1}, 2)])
def test_smoke_rejects_all_malformed_rows_before_export(rows) -> None:
    with pytest.raises(ValueError, match="row"):
        dryrun._smoke_export({"items": rows}, {})


def _receive_payload(payload: bytes):
    try:
        return decode_worker_reply(payload)
    except ValueError:
        from datamimic_ce.authoring.adapters.bounded_executor import _decode_reply
        from datamimic_ce.authoring.domain.diagnostics import AuthoringSystemDiagnosticCode
        from datamimic_ce.authoring.domain.requests import BoundedExecutionRequest

        evidence = _decode_reply(payload, BoundedExecutionRequest(xml="<setup/>"), _WORKSPACE)
        assert not evidence.ok
        assert evidence.diagnostics[0].code is AuthoringSystemDiagnosticCode.SERIALIZATION
        return None


def _receive(message):
    return _receive_payload(encode_worker_reply(message))


def _forged(message, change: Callable[[dict], None]):
    """A reply a well-behaved child would not write: the parent sees only these bytes."""
    document = json.loads(encode_worker_reply(message))
    change(document)
    return _receive_payload(json.dumps(document).encode("utf-8"))


def test_valid_worker_capture_keeps_every_row() -> None:
    result = _receive(_success())
    assert isinstance(result, WorkerSuccess)
    assert result.captured == {"items": ({"id": 1},)}


@pytest.mark.parametrize("rows", [[1], [{"id": 1}, 2]])
def test_parent_rejects_malformed_rows_before_any_consumer(rows) -> None:
    def change(document):
        document["success"]["captured"]["items"] = rows

    assert _forged(_success(), change) is None


def test_parent_rejects_missing_capture_provenance() -> None:
    assert _receive(_success(budgets=())) is None


def test_parent_rejects_negative_provenance_count() -> None:
    def change(document):
        document["success"]["budgets"][0]["requested_per_parent"] = -1

    assert _forged(_success(), change) is None


@pytest.mark.parametrize(
    "field,value",
    [("source_offset", -1), ("output_multiplier", 0), ("explicit_count", "true"), ("count_kind", "unknown")],
)
def test_parent_revalidates_native_budget_fields(field, value):
    def change(document):
        document["success"]["budgets"][0][field] = value

    assert _forged(_success(), change) is None


def test_parent_rejects_missing_success_fields():
    def change(document):
        del document["success"]["budgets"]

    assert _forged(_success(), change) is None


def test_parent_rejects_duplicate_or_orphan_provenance():
    assert _receive(_success(budgets=(_budget(), _budget()))) is None

    def change(document):
        document["success"]["budgets"][0]["parent_name"] = "missing"

    assert _forged(_success(), change) is None


def test_global_capture_limit_counts_nested_parent_and_child_rows():
    from dataclasses import replace

    parent = replace(_budget(), name="parents", requested_per_parent=2)
    child = replace(_budget(), name="parents|children", parent_name="parents", requested_per_parent=2)
    valid = _success(
        captured={"parents": ({"id": 1}, {"id": 2}), "parents|children": ({"id": 1},) * 3}, budgets=(parent, child)
    )
    assert validated_worker_success(valid, max_count=5) == valid
    object.__setattr__(valid, "captured", {**valid.captured, "parents|children": ({"id": 1},) * 4})
    with pytest.raises(ValueError, match="shared total Build limit"):
        validated_worker_success(valid, max_count=5)


def test_parent_rejects_aggregate_capture_above_total_build_limit():
    from dataclasses import replace

    first = _budget()
    second = replace(first, name="other")
    message = _success(captured={"items": ({"id": 1},), "other": ({"id": 2},)}, budgets=(first, second))
    with pytest.raises(ValueError, match="shared total Build limit"):
        validated_worker_success(message, max_count=1)
    with pytest.raises(ReplyRefused, match="reply capture evidence is inconsistent") as refused:
        decode_worker_reply(encode_worker_reply(message), max_count=1)
    assert "shared total Build limit" in str(refused.value.__cause__)


def test_boundary_rejects_missing_product_capture_even_when_provenance_exists():
    assert _receive(_success(captured={})) is None


def test_envelope_keeps_native_values_and_portable_error_metadata():
    from datetime import date, datetime, timedelta, timezone
    from decimal import Decimal
    from uuid import UUID

    from datamimic_ce.authoring.domain.capture import CapturedObjectId
    from datamimic_ce.errors import parser_validation_error
    from datamimic_ce.errors.codes import IssueCode
    from datamimic_ce.errors.context import DescriptorLocation

    row = {
        "decimal": Decimal("1.20"),
        "date": date(2026, 10, 18),
        "time": datetime(2026, 10, 18, tzinfo=UTC),
        "named": datetime(2026, 10, 25, 2, 30, fold=1, tzinfo=timezone(timedelta(hours=2), "CEST")),
        "naive": datetime(2026, 10, 25, 2, 30, 0, 7, fold=1),
        "uuid": UUID(int=7),
        "bytes": b"\x00\xff",
        "tuple": (1, [2.5, None], {"nested": (True,)}),
        "list": [1, "two"],
        "tagged": {"$tuple": "a user key that starts with $"},
        "id": CapturedObjectId(value="507f1f77bcf86cd799439011"),
        "big": 1 << 200,
    }
    received = _receive(_success(captured={"items": (row,)}))
    assert isinstance(received, WorkerSuccess)
    [decoded] = received.captured["items"]
    assert decoded == row
    assert {key: type(value) for key, value in decoded.items()} == {key: type(value) for key, value in row.items()}
    assert type(decoded["tuple"]) is tuple and type(decoded["tuple"][1]) is list
    assert decoded["named"].fold == 1 and decoded["named"].tzname() == "CEST"
    assert decoded["naive"].fold == 1
    assert str(decoded["decimal"]) == "1.20"

    error = parser_validation_error(
        code=IssueCode.PARSER_EXECUTE_INVALID_SOURCE,
        location=DescriptorLocation(element_tag="execute", descriptor_path="nested/model.xml", line=4),
    )
    error.__cause__ = ValueError("invalid source")
    error.validation_errors = ({"loc": ("uri",), "type": "missing", "msg": "Field required"},)
    received_error = _receive(WorkerFailure(message=str(error), fix_hint="Repair source.", error=error_chain(error)))
    assert isinstance(received_error, WorkerFailure)
    top, cause = received_error.error
    assert isinstance(top, UserErrorFacts) and top.registered_type is type(error)
    assert top.location.descriptor_location() == error.location
    assert top.issue_code is error.issue_code
    assert top.code is error.code
    assert tuple(item.as_detail() for item in top.validation_errors) == error.validation_errors
    assert cause == NativeCauseFacts(error_type="builtins.ValueError")
    # The cause text stays in the worker: only its registered type crosses.
    assert b"invalid source" not in encode_worker_reply(received_error)


def test_a_pickled_reducer_is_refused_as_no_json_document(tmp_path):
    import pickle

    from datamimic_ce.authoring.adapters.bounded_executor import _decode_reply
    from datamimic_ce.authoring.domain.diagnostics import AuthoringSystemDiagnosticCode
    from datamimic_ce.authoring.domain.requests import BoundedExecutionRequest

    marker = tmp_path / "escaped"

    class Reducer:
        def __reduce__(self):
            return eval, (f"__import__('pathlib').Path({str(marker)!r}).write_text('escaped')",)

    payload = pickle.dumps(Reducer())
    result = _decode_reply(payload, BoundedExecutionRequest(xml="<setup/>"), tmp_path)
    assert result.diagnostics[0].code is AuthoringSystemDiagnosticCode.SERIALIZATION
    assert result.diagnostics[0].actual == {"reason": "reply is not a JSON document"}
    assert not marker.exists()


@pytest.mark.parametrize("where", ["top", "success"])
def test_parent_rejects_forged_extra_envelope_fields(where):
    def change(document):
        (document if where == "top" else document["success"])["unknown"] = True

    assert _forged(_success(), change) is None


def test_parent_rejects_forged_extra_budget_fields():
    def change(document):
        document["success"]["budgets"][0]["unknown"] = True

    assert _forged(_success(), change) is None


def test_envelope_carries_a_real_parser_validation_cause_by_type(tmp_path):
    from pydantic import ValidationError

    from datamimic_ce.engine.dsl.api import DescriptorParser
    from datamimic_ce.errors import ParserValidationError

    with pytest.raises(ParserValidationError) as caught:
        DescriptorParser.parse_xml(
            '<setup><generate count="1"/></setup>',
            tmp_path / "model.xml",
            None,
            "production",
            profile_loader=lambda *_: {},
        )
    assert isinstance(caught.value.__cause__, ValidationError)
    received = _receive(
        WorkerFailure(message=str(caught.value), fix_hint="Repair key.", error=error_chain(caught.value))
    )
    top, cause = received.error
    assert top.registered_type is ParserValidationError
    assert cause.registered_type is ValidationError
    assert tuple(item.as_detail() for item in top.validation_errors) == caught.value.validation_errors


@pytest.mark.parametrize("tag", ["$unknown", "$eval"])
def test_decoder_refuses_every_unknown_value_tag(tag):
    def change(document):
        document["success"]["captured"]["items"] = [{"id": {tag: "x"}}]

    assert _forged(_success(), change) is None


def test_deep_captures_fail_before_consumers():
    value: object = 1
    for _ in range(70):
        value = [value]

    def change(document):
        document["success"]["captured"]["items"] = [{"value": value}]

    assert _forged(_success(), change) is None
    cyclic: list[object] = []
    cyclic.append(cyclic)
    for item in (cyclic, value):
        with pytest.raises(ValueError):
            dryrun._smoke_export({"items": ({"value": item},)}, {})


def test_vendor_cause_normalization_is_transport_only(tmp_path):
    import pickle

    from sqlalchemy.exc import OperationalError

    from datamimic_ce.engine.io.api import normalize_error_cause_for_transport
    from datamimic_ce.engine.io.clients.rdbms_client import RdbmsClient
    from datamimic_ce.engine.io.connection_config.rdbms_connection_config import RdbmsConnectionConfig
    from datamimic_ce.errors import ExternalFailureCause, OperationError

    client = RdbmsClient(
        RdbmsConnectionConfig(
            dbms="sqlite",
            database=str(tmp_path / "database.sqlite"),
            host=None,
            port=None,
            user=None,
            password=None,
            db_schema=None,
        ),
        task_id="bounded-fault",
    )
    with pytest.raises(OperationError) as caught:
        client.get("SELECT private_column FROM absent")
    error = caught.value
    assert isinstance(error.__cause__, OperationalError)
    assert isinstance(pickle.loads(pickle.dumps(error)).__cause__, OperationalError)
    normalize_error_cause_for_transport(error)
    assert isinstance(error.__cause__, ExternalFailureCause)
    assert error.__cause__.vendor_type == "sqlalchemy.exc.OperationalError"
    assert "private_column" not in str(error.__cause__)
    received = _receive(WorkerFailure(message=str(error), fix_hint="Repair source.", error=error_chain(error)))
    top, cause = received.error
    assert top.registered_type is type(error)
    assert top.code is error.code and top.issue_code is error.issue_code
    assert isinstance(cause, ExternalCauseFacts) and cause.vendor_type == "sqlalchemy.exc.OperationalError"
    client.engine.dispose()


def test_exporter_owned_transport_normalizer_preserves_native_cause_outside_child():
    import pickle

    from datamimic_ce.engine.io.api import normalize_exporter_error_cause_for_transport
    from datamimic_ce.engine.io.exporters.core.unified_buffered_exporter import ExportError
    from datamimic_ce.errors import ExternalFailureCause, IssueCode, export_config_error

    cause = ExportError("private-output-path")
    cause.__cause__ = OSError("private-filesystem-fact")
    error = export_config_error(code=IssueCode.EXPORT_FLUSH_FAILED, detail="ExportError")
    error.__cause__ = cause
    assert type(pickle.loads(pickle.dumps(error)).__cause__) is ExportError
    normalize_exporter_error_cause_for_transport(error)
    assert isinstance(error.__cause__, ExternalFailureCause)
    assert error.__cause__.vendor_type.endswith(".ExportError")
    assert error.__cause__.cause_types[-1] == "builtins.OSError"
    assert "private-" not in str(error.__cause__)
    received = _receive(WorkerFailure(message=str(error), fix_hint="Repair output.", error=error_chain(error)))
    assert received.user_error.registered_type is type(error)
    assert received.user_error.issue_code is IssueCode.EXPORT_FLUSH_FAILED
    assert b"private-" not in encode_worker_reply(received)


def test_exporter_transport_facts_keep_nested_vendor_types():
    from sqlalchemy.exc import OperationalError

    from datamimic_ce.engine.io.api import (
        normalize_error_cause_for_transport,
        normalize_exporter_error_cause_for_transport,
    )
    from datamimic_ce.engine.io.exporters.core.unified_buffered_exporter import ExportError
    from datamimic_ce.errors import ExternalFailureCause, IssueCode, export_config_error

    cause = ExportError("output")
    cause.__cause__ = OperationalError("private-query", {}, OSError("private-driver-fact"))
    error = export_config_error(code=IssueCode.EXPORT_FLUSH_FAILED, detail="ExportError")
    error.__cause__ = cause
    normalize_exporter_error_cause_for_transport(error)
    normalize_error_cause_for_transport(error)
    assert isinstance(error.__cause__, ExternalFailureCause)
    assert error.__cause__.cause_types == (
        "datamimic_ce.engine.io.exporters.core.unified_buffered_exporter.ExportError",
        "sqlalchemy.exc.OperationalError",
    )
    assert "private-" not in str(error.__cause__)


@pytest.mark.parametrize(
    "accesses",
    [[["", 1]], [["file_csv", 0]], [["file_csv", -1]], [["file_csv", True]], [[1, 1]], [["file_csv", "1"]]],
)
def test_parent_revalidates_observed_source_access_fields(accesses):
    def change(document):
        document["success"]["source_accesses"] = accesses

    assert _forged(_success(), change) is None


def test_reply_with_a_reason_refusal_never_echoes_reply_text() -> None:
    def change(document):
        document["version"] = "<script>"

    with pytest.raises(ReplyRefused) as refused:
        _forged_raw(_success(), change)
    assert "<script>" not in refused.value.reason


def _forged_raw(message, change):
    document = json.loads(encode_worker_reply(message))
    change(document)
    return decode_worker_reply(json.dumps(document).encode("utf-8"))
