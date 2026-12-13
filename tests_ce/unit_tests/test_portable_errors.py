"""Portable errors retain truthful identity across parsing and process boundaries."""

import logging
import multiprocessing
import pickle
from xml.etree.ElementTree import fromstring

import pytest
from pydantic import BaseModel, model_validator

from datamimic_ce.engine.dsl.parsers.flow.commands.echo_parser import EchoParser
from datamimic_ce.engine.dsl.vocabulary.constants.attribute_constants import META_SELECTOR
from datamimic_ce.errors import (
    DescriptorLocation,
    ErrorCode,
    IssueCode,
    ParserValidationError,
    UserErrorBase,
    parser_validation_error,
    task_warning,
)
from datamimic_ce.errors.base import attach_cause
from datamimic_ce.errors.catalog import ISSUE_DEFINITIONS, IssueSeverity
from datamimic_ce.errors.formatters import issue_text


def _spawn_error(queue):
    try:
        raise ValueError("original failure")
    except ValueError as cause:
        error = parser_validation_error(
            code=IssueCode.PARSER_INVALID_TAG,
            expected="setup",
            actual="wrong",
            location=DescriptorLocation("wrong", descriptor_path="datamimic.xml"),
        )
        error.__cause__ = cause
        queue.put(error)


def test_attach_cause_keeps_identity_cause_and_context_state():
    cause = ValueError("cause")
    error = RuntimeError("wrapped")

    attached = attach_cause(error, cause, RuntimeError)

    assert attached is error
    assert attached.__cause__ is cause
    assert attached.__context__ is None
    assert attached.__suppress_context__ is True


def test_enclosing_statements_preserve_the_first_descriptor_location():
    error = parser_validation_error(code=IssueCode.PARSER_INVALID_TAG, expected="setup", actual="wrong")
    origin = DescriptorLocation(
        "key", attribute="script", descriptor_path="child.xml", line=3, include_chain=("main.xml",)
    )

    error.locate_if_missing(origin)
    error.locate_if_missing(DescriptorLocation("generate", attribute="count", descriptor_path="main.xml"))

    assert error.location is origin


def test_factory_keeps_identity_location_and_cause_through_pickle_and_spawn():
    context = multiprocessing.get_context("spawn")
    queue = context.Queue()
    process = context.Process(target=_spawn_error, args=(queue,))
    process.start()
    error = queue.get(timeout=30)
    process.join(timeout=30)
    assert process.exitcode == 0
    assert type(error) is ParserValidationError
    assert isinstance(error, ValueError)
    assert error.code is ErrorCode.PARSER_VALIDATION
    assert error.issue_code is IssueCode.PARSER_INVALID_TAG
    assert error.location == DescriptorLocation("wrong", descriptor_path="datamimic.xml")
    assert type(error.__cause__) is ValueError
    assert str(error.__cause__) == "original failure"
    restored = pickle.loads(pickle.dumps(error))
    assert restored.__dict__ == error.__dict__
    assert str(restored.__cause__) == "original failure"
    queue.close()


def test_catalog_templates_reject_missing_and_extra_fields():
    assert "setup" in issue_text(IssueCode.PARSER_INVALID_TAG, expected="setup", actual="wrong")
    with pytest.raises(ValueError, match="missing="):
        issue_text(IssueCode.PARSER_INVALID_TAG, expected="setup")
    with pytest.raises(ValueError, match="extra="):
        issue_text(IssueCode.PARSER_INVALID_TAG, expected="setup", actual="wrong", extra=True)


def test_warning_codes_are_severity_checked_and_deduplicated(caplog, monkeypatch):
    logger = logging.getLogger("DATAMIMIC")
    monkeypatch.setattr(logger, "propagate", False)
    logger.addHandler(caplog.handler)
    try:
        with caplog.at_level(logging.WARNING, logger="DATAMIMIC"):
            task_warning(code=IssueCode.ECHO_PLACEHOLDER_UNRESOLVED, value="portable-unique", error_clause="")
            task_warning(code=IssueCode.ECHO_PLACEHOLDER_UNRESOLVED, value="portable-unique", error_clause="")
            task_warning(
                code=IssueCode.ECHO_PLACEHOLDER_UNRESOLVED, value="portable-unique", error_clause="", once=False
            )
    finally:
        logger.removeHandler(caplog.handler)
    assert sum("portable-unique" in record.message for record in caplog.records) == 2
    with pytest.raises(ValueError, match="WARNING"):
        task_warning(code=IssueCode.PARSER_INVALID_TAG, expected="setup", actual="wrong")
    with pytest.raises(ValueError, match="WARNING"):
        parser_validation_error(code=IssueCode.ECHO_PLACEHOLDER_UNRESOLVED, value="x", error_clause="")
    assert len({definition.code for definition in ISSUE_DEFINITIONS}) == len(ISSUE_DEFINITIONS)
    for definition in ISSUE_DEFINITIONS:
        assert definition.code.value.startswith("W") == (definition.severity is IssueSeverity.WARNING)


def test_parser_model_error_without_field_path_has_no_none_prefix():
    class RejectModel(BaseModel):
        @model_validator(mode="after")
        def reject(self):
            raise ValueError("root constraint violated")

    parser = EchoParser(fromstring("<echo/>"), {})
    with pytest.raises(ParserValidationError) as caught:
        parser.validate_attributes(RejectModel)
    assert isinstance(caught.value, UserErrorBase)
    assert caught.value.issue_code is IssueCode.PARSER_VALIDATION_FAILED
    assert "None:" not in str(caught.value)
    assert caught.value.location.element_tag == "echo"
    assert caught.value.__cause__ is not None


def test_parser_invalid_tag_uses_shared_factory():
    with pytest.raises(ParserValidationError) as caught:
        EchoParser(fromstring("<wrong/>"), {})
    assert caught.value.issue_code is IssueCode.PARSER_INVALID_TAG
    assert "[E011/I602]" in str(caught.value)


def test_expression_error_is_typed_and_keeps_original_cause():
    from datamimic_ce.engine.runtime.scripting.evaluation import evaluate_python
    from datamimic_ce.errors import TaskConfigError

    with pytest.raises(TaskConfigError) as caught:
        evaluate_python("missing_value + 1", {}, {})
    assert caught.value.issue_code is IssueCode.TASK_EXPRESSION_EVAL_FAILED
    assert type(caught.value.__cause__) is NameError
    assert "scope" in str(caught.value)


def test_generate_unknown_target_uses_catalog(tmp_path):
    from datamimic_ce.engine.runtime.api import run
    from datamimic_ce.engine.runtime.contracts import RunRequest
    from datamimic_ce.errors import ExportConfigError

    path = tmp_path / "datamimic.xml"
    path.write_text(
        '<setup rngSeed="7"><generate name="rows" count="1" target="MissingTarget">'
        '<key name="id" constant="1"/></generate></setup>'
    )
    with pytest.raises(ExportConfigError) as caught:
        run(RunRequest(descriptor_path=path, test_mode=True))
    assert caught.value.issue_code is IssueCode.EXPORT_TARGET_NOT_FOUND
    assert str(tmp_path) not in str(caught.value)


def test_datetime_invalid_weights_use_catalog():
    from datamimic_ce.domains.shared.literal_generators.temporal.datetime_generator import DateTimeGenerator
    from datamimic_ce.errors import GeneratorConfigError

    with pytest.raises(GeneratorConfigError) as caught:
        DateTimeGenerator(hour_weights=[1])
    assert caught.value.issue_code is IssueCode.DATETIME_WEIGHTS_LENGTH


def test_mongodb_selector_error_uses_normalized_facts():
    from datamimic_ce.engine.io.clients.mongodb_client import MongoDBClient
    from datamimic_ce.engine.io.connection_config.mongodb_connection_config import MongoDBConnectionConfig
    from datamimic_ce.errors import InvalidSourceError

    client = MongoDBClient(MongoDBConnectionConfig(host="localhost", port=27017, database="test"))
    with pytest.raises(InvalidSourceError) as caught:
        client.update({META_SELECTOR: '{find: "customers", filter: BROKEN}'}, [])
    assert caught.value.issue_code is IssueCode.SOURCE_MONGO_SELECTOR_INVALID
    assert caught.value.__cause__ is not None
    assert "BROKEN" not in str(caught.value)


def test_source_json_diagnostics_keep_logical_name_and_cause(tmp_path):
    from datamimic_ce.engine.io.files.readers import FileUtil
    from datamimic_ce.errors import InvalidSourceError

    path = tmp_path / "source.json"
    path.write_text("{malformed")
    with pytest.raises(InvalidSourceError) as caught:
        FileUtil.read_json(path)
    assert caught.value.issue_code is IssueCode.SOURCE_INVALID_JSON
    assert caught.value.__cause__ is not None
    assert "source.json" in str(caught.value)
    assert str(tmp_path) not in str(caught.value)


def test_missing_source_file_is_portable_and_keeps_native_cause(tmp_path):
    from datamimic_ce.engine.io.files.readers import FileUtil
    from datamimic_ce.errors import MissingSourceError

    with pytest.raises(FileNotFoundError) as caught:
        FileUtil.read_csv_to_dict_list(tmp_path / "missing.csv", ",")
    err = caught.value
    assert type(err) is MissingSourceError
    assert err.issue_code is IssueCode.SOURCE_FILE_NOT_FOUND
    assert isinstance(err, FileNotFoundError)
    assert type(err.__cause__) is FileNotFoundError
    assert "missing.csv" in str(err)
    assert str(tmp_path) not in str(err)


def test_converter_failure_retains_specific_type(tmp_path):
    from datamimic_ce.engine.runtime.api import run
    from datamimic_ce.engine.runtime.contracts import RunRequest
    from datamimic_ce.errors import DateTimeConversionError

    path = tmp_path / "datamimic.xml"
    path.write_text(
        '<setup rngSeed="7"><generate name="rows" count="1">'
        '<key name="bad" constant="text" inDateFormat="%Y"/></generate></setup>'
    )
    with pytest.raises(DateTimeConversionError) as caught:
        run(RunRequest(descriptor_path=path, test_mode=True))
    assert caught.value.code is ErrorCode.DATETIME_CONVERSION_FAILED
    assert caught.value.__cause__ is not None


def test_error_locations_do_not_publish_absolute_host_paths():
    location = DescriptorLocation("key", descriptor_path="/private/secret/task/datamimic.xml")
    error = parser_validation_error(
        code=IssueCode.PARSER_INVALID_TAG, expected="setup", actual="wrong", location=location
    )
    assert location.descriptor_path == "datamimic.xml"
    assert "/private/secret" not in str(error)
    assert "datamimic.xml" in str(error)


def test_domain_error_pickle_preserves_explicit_cause():
    from datamimic_ce.errors import DomainError, DomainErrorCode

    try:
        try:
            raise ValueError("domain cause")
        except ValueError as cause:
            raise DomainError(DomainErrorCode.INVALID_REQUEST, "bad input", None, "/field", "hash") from cause
    except DomainError as error:
        restored = pickle.loads(pickle.dumps(error))
    assert type(restored) is DomainError
    assert str(restored.__cause__) == "domain cause"


def test_catalog_rejects_mismatched_warning_severity():
    from datamimic_ce.errors.catalog import IssueDefinition

    with pytest.raises(ValueError, match="severity"):
        IssueDefinition(
            code=IssueCode.ECHO_PLACEHOLDER_UNRESOLVED,
            name="bad",
            title="bad",
            template="bad",
            cause="bad",
            resolution="bad",
        )


def test_every_transferred_issue_has_a_ce_caller_with_matching_template_fields():
    import ast
    from pathlib import Path

    from datamimic_ce.errors.catalog import get_issue_definition
    from datamimic_ce.errors.formatters import _template_fields

    root = Path(__file__).parents[2] / "datamimic_ce"
    seen = set()
    for path in root.rglob("*.py"):
        if "errors" in path.relative_to(root).parts:
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if not isinstance(node, ast.Call):
                continue
            issue = next((keyword.value for keyword in node.keywords if keyword.arg == "code"), None)
            if not (
                isinstance(issue, ast.Attribute) and isinstance(issue.value, ast.Name) and issue.value.id == "IssueCode"
            ):
                continue
            code = IssueCode[issue.attr]
            seen.add(code)
            provided = {keyword.arg for keyword in node.keywords} - {
                "code",
                "ctx",
                "descriptor_name",
                "location",
                "guidance",
                "validation_errors",
                "once",
                "shown_in_build",
                "kept_rows",
                "build_reason",
                "build_remediation",
            }
            expected = _template_fields(get_issue_definition(code).template)
            if code in {IssueCode.TASK_SCRIPT_ERROR, IssueCode.GENERATOR_CREATE_FAILED}:
                expected -= {"descriptor"}
            assert provided == expected, (path, node.lineno, code)
    assert seen
    assert seen == set(IssueCode)


def test_sql_read_error_normalizes_vendor_details(tmp_path):
    from datamimic_ce.engine.io.clients.rdbms_client import RdbmsClient
    from datamimic_ce.engine.io.connection_config.rdbms_connection_config import RdbmsConnectionConfig
    from datamimic_ce.errors import OperationError

    client = RdbmsClient(
        RdbmsConnectionConfig(
            dbms="sqlite",
            database=str(tmp_path / "test.db"),
            host=None,
            port=None,
            user=None,
            password=None,
            db_schema=None,
        ),
        task_id="portable-errors",
    )
    with pytest.raises(OperationError) as caught:
        client.get("SELECT secret_customer_value FROM no_such_table")
    assert caught.value.issue_code is IssueCode.OPERATION_EXECUTION_FAILED
    assert caught.value.__cause__ is not None
    assert "secret_customer_value" not in str(caught.value)
    assert str(tmp_path) not in str(caught.value)
    client.engine.dispose()


def test_sql_insert_type_failure_suggests_column_without_values(tmp_path):
    import traceback

    from sqlalchemy import text

    from datamimic_ce.engine.io.clients.rdbms_client import RdbmsClient
    from datamimic_ce.engine.io.connection_config.rdbms_connection_config import RdbmsConnectionConfig
    from datamimic_ce.errors import OperationError

    client = RdbmsClient(
        RdbmsConnectionConfig(
            dbms="sqlite",
            database=str(tmp_path / "types.db"),
            host=None,
            port=None,
            user=None,
            password=None,
            db_schema=None,
        ),
        task_id="portable-type-errors",
    )
    with client._create_engine().begin() as connection:
        connection.execute(text("CREATE TABLE records (active BOOLEAN, label TEXT NOT NULL)"))
    client.insert("records", [{"active": True, "label": "valid"}])
    row = {"active": "private-value", "label": "other-private-value"}
    with pytest.raises(OperationError) as caught:
        client.insert("records", [row])
    message = str(caught.value)
    assert "column active: text value for boolean column" in message
    assert "declarations" in message
    formatted = "".join(traceback.format_exception(caught.value))
    assert "private-value" not in formatted
    assert "other-private-value" not in formatted
    with pytest.raises(OperationError) as constraint:
        client.insert("records", [{"active": True, "label": None}])
    assert "Possible incompatible field types" not in str(constraint.value)
    with pytest.raises(OperationError) as missing:
        client.insert("records", [{"active": 1, "label": "a"}, {"label": "b"}])
    assert "Possible incompatible field types" not in str(missing.value)
    client.engine.dispose()


@pytest.mark.parametrize("valid_boolean", [0, 1, 0.0, 1.0])
def test_sql_type_hint_skips_valid_boolean_numeric_and_escapes_schema_names(tmp_path, valid_boolean):
    from sqlalchemy import text

    from datamimic_ce.engine.io.clients.rdbms_client import RdbmsClient
    from datamimic_ce.engine.io.connection_config.rdbms_connection_config import RdbmsConnectionConfig
    from datamimic_ce.errors import OperationError

    client = RdbmsClient(
        RdbmsConnectionConfig(
            dbms="sqlite",
            database=str(tmp_path / "types.db"),
            host=None,
            port=None,
            user=None,
            password=None,
            db_schema=None,
        ),
        task_id="portable-type-errors",
    )
    with client._create_engine().begin() as connection:
        connection.execute(text('CREATE TABLE "bad\ntable" (active BOOLEAN, "bad\ncolumn" DATE)'))
    with pytest.raises(OperationError) as caught:
        client.insert("bad\ntable", [{"active": valid_boolean, "bad\ncolumn": "private-date"}])
    message = str(caught.value)
    assert "table <table>: column <column>: text value for date column" in message
    assert "active" not in message
    assert "bad\n" not in message
    assert "private-date" not in message
    client.engine.dispose()


def test_sql_type_hint_marks_additional_mismatches_as_omitted():
    from sqlalchemy import Boolean, Column, MetaData, Table

    from datamimic_ce.engine.io.clients.rdbms_client import _write_type_guidance

    table = Table("records", MetaData(), *(Column(f"field{i}", Boolean) for i in range(6)))
    guidance = _write_type_guidance(table, [{f"field{i}": "private" for i in range(6)}])
    assert guidance is not None
    assert "additional possible mismatches omitted" in guidance
    assert "private" not in guidance


def test_mongo_driver_error_normalizes_vendor_details(monkeypatch):
    from pymongo.errors import OperationFailure

    from datamimic_ce.engine.io.clients.mongodb_client import MongoDBClient
    from datamimic_ce.engine.io.connection_config.mongodb_connection_config import MongoDBConnectionConfig
    from datamimic_ce.errors import OperationError

    class FailedConnection:
        def __enter__(self):
            raise OperationFailure("private credential material")

        def __exit__(self, *args):
            return False

    monkeypatch.setattr("pymongo.MongoClient", lambda **kwargs: FailedConnection())
    client = MongoDBClient(MongoDBConnectionConfig(host="localhost", port=27017, database="test"))
    with pytest.raises(OperationError) as caught:
        client.get("find:'customers',filter:{}")
    assert caught.value.issue_code is IssueCode.OPERATION_EXECUTION_FAILED
    assert type(caught.value.__cause__) is OperationFailure
    assert "private credential material" not in str(caught.value)


def test_export_dispatch_keeps_specific_user_error_identity(monkeypatch):
    from datamimic_ce.engine.io.exporters.core.exporter_state_manager import ExporterStateManager
    from datamimic_ce.engine.io.exporters.diagnostics.test_result_exporter import TestResultExporter
    from datamimic_ce.engine.io.exporters.session import consume_exporters

    error = parser_validation_error(code=IssueCode.PARSER_INVALID_TAG, expected="key", actual="wrong")
    exporter = TestResultExporter()

    def fail(*args):
        raise error

    monkeypatch.setattr(exporter, "consume", fail)
    with pytest.raises(ParserValidationError) as caught:
        consume_exporters(("rows", []), [], "rows", [], [exporter], ExporterStateManager(1))
    assert caught.value is error


def test_runtime_descriptor_and_factory_entity_failures_are_coded(tmp_path):
    from datamimic_ce.engine.runtime.api import create_run_session
    from datamimic_ce.engine.runtime.contracts import FactoryConfig, RunRequest
    from datamimic_ce.errors import ParserValidationError, TaskConfigError

    with pytest.raises(ParserValidationError) as missing:
        create_run_session(RunRequest(descriptor_path=tmp_path / "absent.xml"))
    assert missing.value.issue_code is IssueCode.PARSER_DESCRIPTOR_NOT_FOUND
    descriptor = tmp_path / "model.xml"
    descriptor.write_text("<setup/>")
    with pytest.raises(TaskConfigError) as entity:
        create_run_session(RunRequest(descriptor_path=descriptor, factory_config=FactoryConfig("missing", 1))).execute()
    assert entity.value.issue_code is IssueCode.TASK_ENTITY_NOT_FOUND


def test_mongo_shape_errors_use_existing_selector_identity():
    from datamimic_ce.engine.io.clients.mongodb_client import MongoDBClient
    from datamimic_ce.engine.io.connection_config.mongodb_connection_config import MongoDBConnectionConfig
    from datamimic_ce.errors import InvalidSourceError

    client = MongoDBClient(MongoDBConnectionConfig(host="localhost", port=27017, database="test"))
    with pytest.raises(InvalidSourceError) as shape:
        client.update({META_SELECTOR: "find:'rows'"}, [])
    assert shape.value.issue_code is IssueCode.SOURCE_MONGO_SELECTOR_INVALID
    with pytest.raises(InvalidSourceError) as namespace:
        client.insert(" ", [], False)
    assert namespace.value.issue_code is IssueCode.SOURCE_MONGO_SELECTOR_INVALID


def test_buffered_finalize_failure_is_coded_and_keeps_specific_cause(monkeypatch):
    from types import SimpleNamespace

    from datamimic_ce.engine.io.contracts import ExecutedExport
    from datamimic_ce.engine.io.exporters import lifecycle
    from datamimic_ce.engine.io.exporters.core.unified_buffered_exporter import BufferFileError
    from datamimic_ce.errors import ExportConfigError

    class FailedExporter:
        def finalize_chunks(self, worker_id):
            raise BufferFileError("private path details")

    monkeypatch.setattr(lifecycle, "buffered_exporters", lambda *args: [FailedExporter()])
    with pytest.raises(ExportConfigError) as caught:
        lifecycle.complete_exports(SimpleNamespace(_context=None), {ExecutedExport("rows", None, ()): {1}})
    assert caught.value.issue_code is IssueCode.EXPORT_FLUSH_FAILED
    assert type(caught.value.__cause__) is BufferFileError
    assert "private path details" not in str(caught.value)


def test_multiprocessing_platform_guidance_uses_actual_ce_backends():
    definition = next(item for item in ISSUE_DEFINITIONS if item.code is IssueCode.TASK_MP_PLATFORM_UNSUPPORTED)
    assert definition.resolution == "Use multiprocessing (or omit to use multiprocessing)."


def test_pickle_keeps_every_known_user_error_metadata_field():
    from datamimic_ce.errors.base import InvalidDatasetError, MissingMemstoreProductError

    errors = [
        InvalidDatasetError("dataset", dataset="ZZ"),
        MissingMemstoreProductError("missing", product_type="rows"),
        parser_validation_error(
            code=IssueCode.PARSER_VALIDATION_FAILED,
            details="missing name",
            validation_errors=({"loc": ("name",), "type": "missing", "msg": "required"},),
        ),
    ]
    for error in errors:
        error.location = DescriptorLocation("generate", descriptor_path="model.xml", line=2)
        error.__cause__ = ValueError("original")
        restored = pickle.loads(pickle.dumps(error))
        assert type(restored) is type(error)
        assert restored.__dict__ == error.__dict__
        assert type(restored.__cause__) is ValueError
        assert str(restored.__cause__) == "original"


def test_pickle_round_trips_every_field_of_every_user_error_with_its_cause_chain():
    from datamimic_ce.errors import base

    extras = {
        base.InvalidDatasetError: {"dataset": "ZZ"},
        base.MissingMemstoreProductError: {"product_type": "rows"},
        base.ParserValidationError: {"validation_errors": ({"loc": ("name",), "msg": "required"},)},
        base.GeneratorConfigError: {"constructor_reason": "bad arg"},
        base.TaskConfigError: {"kept_rows": 7, "build_reason": "structure only", "build_remediation": "add a key"},
        base.UserValueError: {},
        base.UserRuntimeError: {},
    }
    for cls, fields in extras.items():
        error = cls("message")
        error.issue_code = IssueCode.PARSER_VALIDATION_FAILED
        error.location = DescriptorLocation("generate", descriptor_path="model.xml", line=2)
        for name, value in fields.items():
            setattr(error, name, value)
        # Native exceptions pickle without their own cause, so the second link is a user error.
        error.__cause__ = base.UserValueError("inner")
        error.__cause__.__cause__ = OSError("root")
        restored = pickle.loads(pickle.dumps(error))
        assert type(restored) is cls
        assert restored.__dict__ == error.__dict__
        assert type(restored.__cause__) is base.UserValueError
        assert type(restored.__cause__.__cause__) is OSError
        assert str(restored.__cause__.__cause__) == "root"


def test_restore_assigns_only_the_named_fields_of_a_pickled_state():
    from datamimic_ce.errors import base

    error = base.TaskConfigError("message")
    error.kept_rows = 7
    restorer, (error_type, message, state, cause) = error.__reduce__()
    # A forged state may name any attribute; only the fields that the class declares are restored.
    forged = {**state, "__class__": base.UserRuntimeError, "unexpected": "value"}
    restored = restorer(error_type, message, forged, cause)
    assert type(restored) is base.TaskConfigError
    assert restored.kept_rows == 7
    assert "unexpected" not in restored.__dict__
    assert restored.__dict__ == error.__dict__


def test_restore_refuses_a_class_that_is_not_a_user_error():
    from datamimic_ce.errors import base

    restorer, (_, message, state, cause) = base.UserValueError("message").__reduce__()
    with pytest.raises(TypeError, match="not a user error"):
        restorer(ValueError, message, state, cause)


def _discovered_user_error_classes():
    from datamimic_ce.errors import base

    found, pending = [base.UserErrorBase], [base.UserErrorBase]
    while pending:
        for subclass in pending.pop().__subclasses__():
            # Classes that other tests define in this process are not part of the package contract.
            if subclass not in found and subclass.__module__.startswith("datamimic_ce."):
                found.append(subclass)
                pending.append(subclass)
    return found


@pytest.mark.parametrize("cls", _discovered_user_error_classes(), ids=lambda cls: cls.__name__)
def test_every_user_error_restores_each_field_that_its_pickle_state_writes(cls):
    from datamimic_ce.errors import base

    declared = set(base.UserErrorState.__annotations__)
    error = cls("message")
    # A distinct value per class and field: never a class default, and a swapped field would not compare equal.
    for name in declared:
        if hasattr(error, name):
            setattr(error, name, f"{cls.__name__}.{name}")
    written = set(error.pickle_state())
    assert written, cls
    assert written <= declared, f"{cls.__name__}.pickle_state writes keys outside UserErrorState: {written - declared}"
    restored = pickle.loads(pickle.dumps(error))
    assert type(restored) is cls
    for name in written:
        assert getattr(error, name) == f"{cls.__name__}.{name}"
        assert getattr(restored, name) == getattr(error, name), f"{cls.__name__}.restore_pickle_state drops {name}"
    assert restored.__dict__ == error.__dict__


def test_the_symmetry_check_discovers_every_user_error_of_the_package():
    from datamimic_ce.errors import base

    defined = {
        value
        for value in vars(base).values()
        if isinstance(value, type) and issubclass(value, base.UserErrorBase) and value.__module__ == base.__name__
    }
    assert defined <= set(_discovered_user_error_classes())
    assert len(defined) > 20


@pytest.mark.parametrize("helper_name", ["tag_user_error", "ensure_user_error"])
@pytest.mark.parametrize("native", [ValueError("left", "right"), FileNotFoundError(2, "missing", "model.xml")])
def test_generic_user_wrapper_normalizes_one_message_and_keeps_native_cause(helper_name, native):
    from datamimic_ce.errors import ensure_user_error, tag_user_error
    from datamimic_ce.errors.base import UserRuntimeError, UserValueError

    helper = tag_user_error if helper_name == "tag_user_error" else ensure_user_error
    wrapped = helper(native)
    assert type(wrapped) is (UserValueError if isinstance(native, ValueError) else UserRuntimeError)
    assert wrapped.args == (str(native),)
    assert str(wrapped) == str(native)
    assert wrapped.__cause__ is native
    restored = pickle.loads(pickle.dumps(wrapped))
    assert type(restored) is type(wrapped)
    assert restored.args == wrapped.args
    assert type(restored.__cause__) is type(native)
    assert str(restored.__cause__) == str(native)


@pytest.mark.parametrize("helper_name", ["tag_user_error", "ensure_user_error"])
def test_user_wrapper_keeps_existing_typed_error_identity_and_metadata(helper_name):
    from datamimic_ce.errors import DomainError, DomainErrorCode, ensure_user_error, tag_user_error

    helper = tag_user_error if helper_name == "tag_user_error" else ensure_user_error
    typed = parser_validation_error(
        code=IssueCode.PARSER_INVALID_TAG,
        expected="setup",
        actual="wrong",
        location=DescriptorLocation("wrong", descriptor_path="model.xml"),
    )
    domain = DomainError(DomainErrorCode.INVALID_REQUEST, "invalid", "repair", "/field", "hash", {"x": 1})
    for error in (typed, domain):
        cause = ValueError("native")
        object.__setattr__(error, "__cause__", cause)
        assert helper(error) is error
        assert error.__cause__ is cause
    assert typed.issue_code is IssueCode.PARSER_INVALID_TAG
    assert typed.location.descriptor_path == "model.xml"
    assert domain.to_dict() == {
        "code": DomainErrorCode.INVALID_REQUEST.value,
        "message": "invalid",
        "hint": "repair",
        "path": "/field",
        "request_hash": "hash",
        "details": {"x": 1},
    }


def test_memstore_error_pickle_preserves_native_args_and_text_repeatedly():
    from datamimic_ce.engine.io.memstore import Memstore
    from datamimic_ce.errors import MissingMemstoreProductError

    with pytest.raises(MissingMemstoreProductError) as caught:
        Memstore("mem").get_data_by_type("missing")
    error = caught.value
    original_args = error.args
    original_text = str(error)
    original_cause_args = error.__cause__.args
    for _ in range(3):
        error = pickle.loads(pickle.dumps(error))
        assert type(error) is MissingMemstoreProductError
        assert isinstance(error, KeyError)
        assert error.args == original_args
        assert str(error) == original_text
        assert error.product_type == "missing"
        assert error.code is ErrorCode.INVALID_SOURCE
        assert type(error.__cause__) is KeyError
        assert error.__cause__.args == original_cause_args


def test_sql_write_diagnostic_survives_cli(tmp_path):
    import os
    import shutil
    import sqlite3
    import subprocess
    import sys
    from pathlib import Path

    fixture = Path(__file__).parent / "test_authoring" / "project_run" / "write_type_error"
    shutil.copy(fixture / "datamimic.xml", tmp_path / "datamimic.xml")
    (tmp_path / "db").mkdir()
    with sqlite3.connect(tmp_path / "db" / "warehouse.sqlite") as connection:
        connection.execute("CREATE TABLE records (active BOOLEAN)")
    result = subprocess.run(
        [str(Path(sys.executable).parent / "datamimic"), "run", "datamimic.xml"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=30,
        env=os.environ.copy(),
        check=False,
    )
    output = result.stdout + result.stderr
    assert result.returncode != 0
    assert "column active: text value for boolean column" in output
    assert "datamimic.xml" in output
    assert "private-value" not in output


def test_factories_pass_diagnostic_fields_at_construction_and_they_survive_pickle():
    from datamimic_ce.errors import base
    from datamimic_ce.errors.factory import generator_config_error, parser_validation_error, task_config_error

    location = DescriptorLocation("generate", attribute="where", line=3)
    task = task_config_error(
        code=IssueCode.TASK_COUNT_ABOVE_BOUNDED_LIMIT, count=9, limit=5, location=location, kept_rows=9
    )
    assert task.kept_rows == 9
    assert task_config_error(code=IssueCode.TASK_COUNT_ABOVE_BOUNDED_LIMIT, count=9, limit=5).kept_rows is None
    parser = parser_validation_error(
        code=IssueCode.PARSER_VALIDATION_FAILED,
        details="bad",
        location=location,
        validation_errors=({"msg": "required"},),
    )
    generator = generator_config_error(reason="bad arg", location=location)
    assert generator.constructor_reason == "bad arg"
    task.build_reason, task.build_remediation = "reason", "fix it"
    for error in (task, parser, generator):
        restored = pickle.loads(pickle.dumps(error))
        assert type(restored) is type(error)
        assert restored.__dict__ == error.__dict__
        assert restored.location == location
    assert isinstance(task, base.TaskConfigError)


def test_locate_if_missing_sets_message_and_build_facts_only_with_a_missing_location():
    from datamimic_ce.errors import base

    site = DescriptorLocation("generate", attribute="source", line=4)
    error = base.SourceOutsideProjectError("old", build_reason="kept", build_remediation="kept fix")
    error.locate_if_missing(site, message="new", build_reason="why", build_remediation="how")
    assert (error.location, str(error), error.build_reason, error.build_remediation) == (site, "new", "why", "how")
    error.locate_if_missing(DescriptorLocation("other"), message="again", build_reason="no", build_remediation="no")
    assert (error.location, str(error), error.build_reason) == (site, "new", "why")


def test_rebase_descriptor_path_keeps_location_and_defaults_to_setup():
    from datamimic_ce.errors import base

    located = base.ParserValidationError("m", location=DescriptorLocation("key", line=5))
    located.rebase_descriptor_path("steps/a.xml")
    assert located.location == DescriptorLocation("key", line=5, descriptor_path="steps/a.xml")
    bare = base.ParserValidationError("m")
    bare.rebase_descriptor_path("datamimic.xml")
    assert bare.location == DescriptorLocation("setup", descriptor_path="datamimic.xml")
