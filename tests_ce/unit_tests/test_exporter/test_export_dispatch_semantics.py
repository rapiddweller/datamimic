from __future__ import annotations

from decimal import Decimal
from types import MappingProxyType, SimpleNamespace

import pytest

from datamimic_ce.engine.dsl.api import (
    ExportOperation,
    GenerateStatement,
)
from datamimic_ce.engine.dsl.model.generation.generate_model import GenerateModel
from datamimic_ce.engine.io.api import Exporter, ExportSession, Memstore, buffered_exporter_names, new_export_settings
from datamimic_ce.engine.io.contracts import ExecutedExport, ExportMetadata
from datamimic_ce.engine.io.exporters import registry as exporter_registry
from datamimic_ce.engine.io.exporters import session as export_session_module
from datamimic_ce.engine.io.exporters.core.exporter_config import ExporterConfig
from datamimic_ce.engine.io.exporters.database.database_exporter import DatabaseExporter
from datamimic_ce.engine.io.exporters.database.mongodb_exporter import MongoDBExporter
from datamimic_ce.engine.io.exporters.diagnostics.console_exporter import ConsoleExporter
from datamimic_ce.engine.io.exporters.diagnostics.test_result_exporter import TestResultExporter
from datamimic_ce.engine.io.exporters.formats.csv_exporter import CSVExporter
from datamimic_ce.engine.io.exporters.formats.json_exporter import JsonExporter
from datamimic_ce.engine.io.exporters.formats.txt_exporter import TXTExporter
from datamimic_ce.engine.io.exporters.formats.xml_exporter import XMLExporter
from datamimic_ce.engine.io.exporters.registry import create_exporter_list
from datamimic_ce.engine.runtime.contexts.products import NestedExport
from datamimic_ce.engine.runtime.tasks.generate import export_order
from datamimic_ce.errors import ExportConfigError, IssueCode, MissingMemstoreProductError
from tests_ce.unit_tests.test_exporter.exporter_test_util import MockSetupContext


def _statement() -> GenerateStatement:
    return GenerateStatement(GenerateModel(name="products", count="1"), None)


def _prepared_export(stmt, rows, children=None) -> NestedExport:
    return NestedExport(stmt, ExecutedExport(stmt.name, stmt.export_uri, ()), rows, children or [])


def _register(session, stmt, with_operation, without_operation) -> ExecutedExport:
    export = ExecutedExport(stmt.name, stmt.export_uri, ())
    session._registrations[str(id(stmt)), export] = (
        stmt.full_name,
        {"with_operation": with_operation, "without_operation": without_operation},
    )
    return export


def _session(stmt: GenerateStatement, with_operation: list, without_operation: list) -> ExportSession:
    session = ExportSession(worker_id=1, context=None)
    _register(session, stmt, with_operation, without_operation)
    return session


def test_lazy_capture_rejects_wrong_exporter_type() -> None:
    context = SimpleNamespace(test_result_exporter=Exporter())

    with pytest.raises(TypeError, match="Test capture requires TestResultExporter"):
        exporter_registry.capture_test_results(context, None)


def _deliver(context, targets, entity, rows):
    export_session_module.deliver_products(SimpleNamespace(_context=context), None, [(entity, targets, rows)])


def test_memstore_write_rejects_wrong_exporter_type() -> None:
    manager = SimpleNamespace(contain=lambda _target: True, get_memstore=lambda _target: Exporter())
    context = SimpleNamespace(memstore_manager=manager)

    with pytest.raises(TypeError, match="Memstore target requires Memstore exporter"):
        _deliver(context, {"mem"}, "rows", [])


def test_capture_preserves_read_only_product_order_and_native_row_identity() -> None:
    exporter = TestResultExporter()
    context = SimpleNamespace(test_result_exporter=exporter)
    native = object()
    row = {"value": native, "amount": Decimal("1.25")}
    rows = [row]
    products = MappingProxyType({"parent| rows |detail ": rows, "empty": []})

    exporter_registry.capture_test_results(context, products)
    first = exporter.get_result()["detail"]
    assert list(exporter.get_result()) == ["detail", "empty"]
    assert first is not rows and first[0] is row
    assert first[0]["value"] is native
    assert first[0]["amount"] is row["amount"]

    exporter_registry.capture_test_results(context, products)
    current = exporter.get_result()["detail"]
    assert first == [row]
    assert current is not first and current == [row, row]
    assert all(item is row for item in current)
    assert rows == [row]


def test_capture_retains_earlier_writes_when_later_rows_fail_concatenation() -> None:
    exporter = TestResultExporter()
    context = SimpleNamespace(test_result_exporter=exporter)
    row = {"value": object()}

    with pytest.raises(TypeError, match="concatenate"):
        exporter_registry.capture_test_results(context, {"first": [row], "broken": (row,), "last": []})

    assert list(exporter.get_result()) == ["first"]
    assert exporter.get_result()["first"][0] is row


def test_capture_preserves_native_mapping_error() -> None:
    failure = RuntimeError("items failure")

    class BrokenItems(dict):
        def items(self):
            raise failure

    context = SimpleNamespace(test_result_exporter=TestResultExporter())
    with pytest.raises(RuntimeError) as caught:
        exporter_registry.capture_test_results(context, BrokenItems())
    assert caught.value is failure


@pytest.mark.parametrize(
    "targets", [{"unknown", "first", "second"}, {"first()", "'second'", "first.update"}, {"first()", "'first'"}]
)
def test_memstore_uses_first_known_target_with_native_rows(targets) -> None:
    entity = "rows"
    stores = {name: Memstore(name) for name in ["first", "second"]}
    manager = SimpleNamespace(contain=stores.__contains__, get_memstore=stores.__getitem__)
    context = SimpleNamespace(memstore_manager=manager)
    native = object()
    row = {"value": native}
    rows = [row]

    _deliver(context, targets, entity, rows)
    first = stores["first"].get_data_by_type(entity)
    assert first is not rows and first[0] is row and first[0]["value"] is native
    with pytest.raises(MissingMemstoreProductError):
        stores["second"].get_all_data_by_type(entity)

    _deliver(context, {"first"}, entity, rows)
    current = stores["first"].get_data_by_type(entity)
    assert first == [row]
    assert current is not first and current == [row, row]
    assert all(item is row for item in current)


def test_memstore_registers_missing_product_as_empty() -> None:
    store = Memstore("mem")
    manager = SimpleNamespace(contain=lambda _target: True, get_memstore=lambda _target: store)
    context = SimpleNamespace(memstore_manager=manager)

    _deliver(context, {"mem"}, "rows", [])

    assert store.get_data_by_type("rows") == []


def test_delivery_skips_unknown_memstore_before_getting_exporter() -> None:
    def get_memstore(_name):
        raise AssertionError("an unconfigured target must not be resolved")

    context = SimpleNamespace(memstore_manager=SimpleNamespace(contain=lambda _: False, get_memstore=get_memstore))
    _deliver(context, {"unknown"}, "rows", [])


def test_memstore_preserves_previous_rows_when_concatenation_fails() -> None:
    store = Memstore("mem")
    row = {"value": object()}
    store.consume(("rows", [row]))
    previous = store.get_data_by_type("rows")
    manager = SimpleNamespace(contain=lambda _target: True, get_memstore=lambda _target: store)
    context = SimpleNamespace(memstore_manager=manager)

    with pytest.raises(TypeError, match="concatenate"):
        _deliver(context, {"mem"}, "rows", (row,))

    assert store.get_data_by_type("rows") is previous
    assert previous[0] is row


def test_mongodb_upsert_replaces_rows_for_subsequent_plain_exporter(monkeypatch: pytest.MonkeyPatch) -> None:
    stmt = _statement()
    mongo = object.__new__(MongoDBExporter)
    captured_upsert: list[tuple] = []

    def upsert(_self: MongoDBExporter, product: tuple) -> tuple:
        captured_upsert.append(product)
        return "products", [{"id": 1, "state": "modified"}]

    monkeypatch.setattr(MongoDBExporter, "upsert", upsert)
    result = TestResultExporter()
    source_rows = [{"id": 1, "state": "original"}]

    export_order.export_product_by_page(
        _prepared_export(stmt, source_rows),
        _session(stmt, [(mongo, ExportOperation.UPSERT)], [result]),
    )

    assert captured_upsert == [("products", source_rows)]
    assert result.get_result() == {"products": [{"id": 1, "state": "modified"}]}


def test_xml_receives_original_rows_while_other_buffered_exporters_receive_converted_rows(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stmt = _statement()
    xml_exporter = object.__new__(XMLExporter)
    json_exporter = object.__new__(JsonExporter)
    received_xml: list[tuple] = []
    received_json: list[tuple] = []
    monkeypatch.setattr(XMLExporter, "consume", lambda self, *args: received_xml.append(args))
    monkeypatch.setattr(JsonExporter, "consume", lambda self, *args: received_json.append(args))
    source_rows = [{"payload": {"#text": "original"}}]

    export_order.export_product_by_page(
        _prepared_export(stmt, source_rows),
        _session(stmt, [], [xml_exporter, json_exporter]),
    )

    assert received_xml[0][0] == ("products", source_rows)
    assert received_xml[0][0][1] is source_rows
    assert received_xml[0][0][1][0] is source_rows[0]
    assert received_json[0][0] == ("products", [{"payload": "original"}])


@pytest.mark.parametrize("source_metadata", [{"selector": "id=1"}, {"type": "kind"}])
def test_statement_metadata_reaches_json_but_not_xml_exporters(
    monkeypatch: pytest.MonkeyPatch, source_metadata: dict[str, str]
) -> None:
    model = GenerateModel(name="products", source="db", targetEntity="target", **source_metadata)
    stmt = GenerateStatement(model, None)
    xml_exporter = object.__new__(XMLExporter)
    json_exporter = object.__new__(JsonExporter)
    received_xml: list[tuple] = []
    received_json: list[tuple] = []
    monkeypatch.setattr(XMLExporter, "consume", lambda self, *args: received_xml.append(args))
    monkeypatch.setattr(JsonExporter, "consume", lambda self, *args: received_json.append(args))

    export_order.export_product_by_page(
        _prepared_export(stmt, [{"id": 1}]),
        _session(stmt, [], [xml_exporter, json_exporter]),
    )

    expected_metadata = {"target_entity": "target", **source_metadata}
    assert received_xml[0][0] == ("products", [{"id": 1}])
    assert received_json[0][0] == ("products", [{"id": 1}], expected_metadata)


def test_operation_errors_stay_direct_while_plain_export_errors_wrap_the_cause() -> None:
    stmt = _statement()
    source = {stmt.full_name: [{"id": 1}]}

    with pytest.raises(ValueError, match="Exporter does not support operation") as operation_error:
        export_order.export_product_by_page(
            _prepared_export(stmt, source[stmt.full_name]),
            _session(stmt, [(Exporter(), ExportOperation.UPDATE)], []),
        )
    assert operation_error.value.__cause__ is None

    class BrokenConsoleExporter(ConsoleExporter):
        def consume(self, product: tuple) -> None:
            raise RuntimeError("plain export failed")

    with pytest.raises(ValueError, match="Error in exporter BrokenConsoleExporter: plain export failed") as plain_error:
        export_order.export_product_by_page(
            _prepared_export(stmt, source[stmt.full_name]),
            _session(stmt, [], [BrokenConsoleExporter()]),
        )
    assert isinstance(plain_error.value.__cause__, RuntimeError)


def test_buffered_exporter_scalar_config_preserves_fallbacks_and_explicit_values(tmp_path) -> None:
    setup_context = MockSetupContext(task_id="dispatch", descriptor_dir=tmp_path)
    setup_context.default_separator = "|"
    setup_context.default_line_separator = "\n"
    setup_context.default_encoding = "utf-8"

    setup_context.buffers = {}
    setup_context.settings = new_export_settings(tmp_path, "utf-8", "|", "\n", False)
    _, defaults = create_exporter_list(setup_context, "products", None, ["CSV", "TXT"])
    csv_default, txt_default = defaults
    assert isinstance(csv_default, CSVExporter)
    assert isinstance(txt_default, TXTExporter)
    assert (csv_default.chunk_size, csv_default.encoding, csv_default._config.export_uri, csv_default.delimiter) == (
        None,
        "utf-8",
        None,
        "|",
    )
    assert (txt_default.chunk_size, txt_default.encoding, txt_default._config.export_uri, txt_default.separator) == (
        None,
        "utf-8",
        None,
        "|",
    )

    _, explicit = create_exporter_list(
        setup_context,
        "products",
        "published",
        [
            "CSV(chunk_size=7, encoding='latin-1', delimiter=';', line_terminator='\\r\\n')",
            "TXT(chunk_size=7, encoding='latin-1', separator=';', line_terminator='\\r\\n')",
        ],
    )
    csv_explicit, txt_explicit = explicit
    assert isinstance(csv_explicit, CSVExporter)
    assert isinstance(txt_explicit, TXTExporter)
    assert (
        csv_explicit.chunk_size,
        csv_explicit.encoding,
        csv_explicit._config.export_uri,
        csv_explicit.delimiter,
    ) == (
        7,
        "latin-1",
        "published",
        ";",
    )
    assert (
        txt_explicit.chunk_size,
        txt_explicit.encoding,
        txt_explicit._config.export_uri,
        txt_explicit.separator,
    ) == (
        7,
        "latin-1",
        "published",
        ";",
    )


def test_buffered_exporter_public_names_and_config_scalars(tmp_path) -> None:
    assert buffered_exporter_names() == frozenset({"CSV", "DbUnit", "FixedWidth", "JSON", "TXT", "XLSX", "XML"})

    default = ExporterConfig(
        product_name="products",
        chunk_size=None,
        encoding=None,
        export_uri=None,
        default_encoding="utf-8",
        default_separator="|",
        default_line_separator="\n",
        descriptor_dir=tmp_path,
        task_id="dispatch",
        use_mp=False,
    )
    explicit = ExporterConfig(
        product_name="products",
        chunk_size=7,
        encoding="latin-1",
        export_uri="published",
        default_encoding="utf-8",
        default_separator="|",
        default_line_separator="\n",
        descriptor_dir=tmp_path,
        task_id="dispatch",
        use_mp=False,
        track_serialized_rows=True,
    )
    assert (
        default.product_name,
        default.chunk_size,
        default.encoding,
        default.export_uri,
        default.track_serialized_rows,
    ) == (
        "products",
        None,
        None,
        None,
        False,
    )
    assert (
        explicit.product_name,
        explicit.chunk_size,
        explicit.encoding,
        explicit.export_uri,
        explicit.track_serialized_rows,
    ) == (
        "products",
        7,
        "latin-1",
        "published",
        True,
    )


def test_exporter_factory_preserves_target_parse_and_unknown_operation_errors(tmp_path) -> None:
    setup_context = MockSetupContext(task_id="dispatch", descriptor_dir=tmp_path)
    statement = _statement()
    with pytest.raises(ValueError, match="Failed to parse exporter target.*Non-literal parameter found") as malformed:
        create_exporter_list(setup_context, statement.name, statement.export_uri, ["CSV(chunk_size=runtime_value)"])
    assert isinstance(malformed.value.__cause__, ValueError)

    with pytest.raises(
        ValueError,
        match=r"Unsupported operation 'patch' for client 'db'.*Allowed operations",
    ) as unknown_operation:
        create_exporter_list(setup_context, statement.name, statement.export_uri, ["db.patch"])
    assert unknown_operation.value.__cause__ is None


def test_conversion_failure_precedes_registration_lookup_and_nested_writes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    parent = GenerateStatement(GenerateModel(name="parents", count="1"), None)
    child = GenerateStatement(GenerateModel(name="children", count="1"), parent)
    parent.sub_statements = [child]
    child_result = TestResultExporter()
    session = ExportSession(worker_id=1, context=None)
    _register(session, child, [], [child_result])

    def fail_conversion(_row: dict[str, object]) -> object:
        raise ValueError("unserializable XML row")

    monkeypatch.setattr(export_session_module, "convert_xml_dict_to_json_dict", fail_conversion)

    with pytest.raises(ValueError, match="unserializable XML row"):
        export_order.export_product_by_page(
            _prepared_export(parent, [{"payload": {"#text": "parent"}}], [_prepared_export(child, [{"id": 1}])]),
            session,
        )

    assert child_result.get_result() == {}


def test_export_session_registers_targets_through_registry_factory() -> None:
    result = TestResultExporter()
    setup_context = SimpleNamespace(test_result_exporter=result, capture_after_merge=False)
    session = ExportSession(worker_id=1, context=setup_context)

    export = session.register("products", "products-run", "products", None, {"TestResultExporter"})
    page = session.prepare_page("products-run", export, "products", [{"id": 1}], {})
    session.dispatch_page(page)

    assert result.get_result() == {"products": [{"id": 1}]}


def test_test_result_exporter_accepts_variadic_tuple_tail_and_keeps_rows() -> None:
    result = TestResultExporter()
    rows = [{"id": 1}]

    result.consume(("products", rows, {"target_entity": "orders"}, "extra metadata"))

    captured = result.get_result()
    assert captured == {"products": rows}
    assert captured["products"][0] is rows[0]


def test_prepare_page_preserves_metadata_tuple_shape_and_original_rows() -> None:
    session = ExportSession(worker_id=1, context=None)
    native = object()
    nested = object()
    price = Decimal("1.20")
    rows: list[dict[str, object]] = [
        {"#text": native},
        {"price": price, "child": {"#text": nested}, "items": [{"#text": nested}], "@flag": "x"},
    ]
    metadata: ExportMetadata = {"target_entity": "orders"}
    result = TestResultExporter()
    stmt = _statement()
    export = _register(session, stmt, [], [result])

    plain = session.prepare_page(str(id(stmt)), export, "products", rows, {})
    without_metadata, original_rows = plain._product, plain._rows
    page = session.prepare_page(str(id(stmt)), export, "products", rows, metadata)
    with_metadata, metadata_rows = page._product, page._rows

    converted = [native, {"price": price, "child": nested, "items": [nested]}]
    assert without_metadata == ("products", converted)
    assert with_metadata == ("products", converted, metadata)
    assert with_metadata[2] is metadata
    assert with_metadata[1][0] is native
    assert with_metadata[1][1]["price"] is price
    assert with_metadata[1][1]["child"] is nested
    assert with_metadata[1][1]["items"][0] is nested
    assert original_rows is rows
    assert metadata_rows is rows
    assert metadata_rows[0]["#text"] is native
    assert metadata_rows[1]["child"]["#text"] is nested

    session.dispatch_page(page)
    captured = result.get_result()["products"]
    assert captured == converted
    assert captured[0] is native
    assert captured[1] is with_metadata[1][1]
    assert session.prepare_page(str(id(stmt)), export, "products", [], {})._product == ("products", [])


@pytest.mark.parametrize("rows, error", [([{1: "bad"}], AttributeError), ([object()], TypeError)])
def test_prepare_page_preserves_invalid_raw_row_errors(rows, error) -> None:
    session = ExportSession(worker_id=1, context=None)
    stmt = _statement()
    export = _register(session, stmt, [], [])

    with pytest.raises(error) as raised:
        session.prepare_page(str(id(stmt)), export, "products", rows, {})

    assert raised.value.__cause__ is None


def test_prepare_page_preserves_dictionary_subclass_errors() -> None:
    failure = RuntimeError("native items failure")

    class BrokenDict(dict):
        def items(self):
            raise failure

    session = ExportSession(worker_id=1, context=None)
    stmt = _statement()
    export = _register(session, stmt, [], [])

    with pytest.raises(RuntimeError) as raised:
        session.prepare_page(str(id(stmt)), export, "products", [BrokenDict()], {})

    assert raised.value is failure


def test_missing_registration_fails_before_nested_writes() -> None:
    parent = GenerateStatement(GenerateModel(name="parents", count="1"), None)
    child = GenerateStatement(GenerateModel(name="children", count="1"), parent)
    parent.sub_statements = [child]
    child_result = TestResultExporter()
    session = ExportSession(worker_id=1, context=None)
    _register(session, child, [], [child_result])

    with pytest.raises(KeyError, match=parent.name):
        export_order.export_product_by_page(
            _prepared_export(parent, [{"id": 1}], [_prepared_export(child, [{"id": 2}])]),
            session,
        )

    assert child_result.get_result() == {}


def test_prepared_page_routes_to_exact_registration_and_rejects_another_session() -> None:
    first, second = _statement(), _statement()
    captured_first, captured_second = TestResultExporter(), TestResultExporter()
    session = _session(first, [], [captured_first])
    export = _prepared_export(first, []).export
    page = session.prepare_page(str(id(first)), export, "products", [{"id": 1}], {})
    assert _register(session, second, [], [captured_second]) == export
    other = _session(first, [], [captured_second])
    with pytest.raises(ValueError, match="different export session"):
        other.dispatch_page(page)
    session.dispatch_page(page)
    assert captured_first.get_result() == {"products": [{"id": 1}]}
    assert captured_second.get_result() == {}


@pytest.mark.parametrize(
    ("declaration", "message"),
    [
        *(
            (token, "not a string target name")
            for token in ("123", "-1", "+0", "-1.25", "True", "None", "[1, 2]", "{'a': 1}", "{1}", "(1, 2)")
        ),
        ("factory().orders.upsert()", "Unsupported function type"),
        ("JSON(**{'chunk_size': 2})", "must be named explicitly"),
        ("CSV(';')", "must be named explicitly"),
        ("db.update(*values)", "must be named explicitly"),
        ("JSON(chunk_size=1, chunk_size=2)", "Duplicate target parameter 'chunk_size'"),
        ("db.update(id=1, id=1)", "Duplicate target parameter 'id'"),
    ],
)
def test_malformed_targets_preserve_the_dsl_error_in_lint_and_dispatch(tmp_path, declaration, message):
    from datamimic_ce.authoring.adapters.linter import lint_source
    from datamimic_ce.authoring.adapters.setup_inspection import classify_targets

    xml = f'<setup rngSeed="1"><generate name="orders" count="1" target="{declaration}"/></setup>'
    errors = [d for d in lint_source(xml).diagnostics if d.rule == "DM401"]
    assert len(errors) == 1
    assert message in errors[0].message
    classified = classify_targets([declaration], frozenset())
    assert classified.unreadable
    assert not classified.files and not classified.external and not classified.diagnostics

    context = MockSetupContext(task_id="dispatch", descriptor_dir=tmp_path)
    with pytest.raises(ExportConfigError, match="Failed to parse exporter target") as failure:
        create_exporter_list(context, "orders", None, [declaration])
    assert failure.value.issue_code is IssueCode.EXPORT_TARGET_PARSE_FAILED
    assert isinstance(failure.value.__cause__, ValueError)
    assert message in str(failure.value.__cause__)


def test_capture_keeps_live_mapping_but_does_not_mutate_observed_batches() -> None:
    result = TestResultExporter()
    rows = [{"id": 1, "child": []}]
    result.consume(("rows", rows))
    result.consume(("rows", [{"id": 2}]))
    observed = result.get_result()
    first = observed["rows"]
    result.consume(("rows", [{"id": 3}]))
    second = observed["rows"]
    result.consume(("rows", [{"id": 4}]))
    rows[0]["child"].append(1)
    assert first[0] is rows[0] and first[0]["child"] == [1]
    assert [r["id"] for r in first] == [1, 2]
    assert [r["id"] for r in second] == [1, 2, 3]
    assert [r["id"] for r in observed["rows"]] == [1, 2, 3, 4]
    assert len(rows) == 1


@pytest.mark.parametrize("extra", [("customers",), ({}, "unexpected")])
def test_invalid_product_fails_before_sql_insert(extra) -> None:
    writes = []
    exporter = DatabaseExporter(SimpleNamespace(insert=lambda name, rows: writes.append((name, rows))))

    with pytest.raises(ValueError):
        exporter.consume(("batch", [{"id": 1}], *extra))
    assert writes == []


@pytest.mark.parametrize("extra", [(), (None,), ({},)])
def test_legacy_product_keeps_default_table_and_original_rows(extra) -> None:
    writes = []
    exporter = DatabaseExporter(SimpleNamespace(insert=lambda name, rows: writes.append((name, rows))))
    rows = [{"id": 1}]

    exporter.consume(("batch", rows, *extra))

    assert writes == [("batch", rows)]
    assert writes[0][1] is rows
