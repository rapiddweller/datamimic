"""Keep unused exporter implementations out of the IO facade."""

from __future__ import annotations

import importlib
import json
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from typing import get_type_hints

from datamimic_ce.engine.dsl.model.values.scalar.key_model import KeyModel
from datamimic_ce.engine.dsl.model.values.variables.variable_model import VariableModel
from datamimic_ce.engine.io import api as io_api
from datamimic_ce.engine.io.contracts import (
    ColumnRow,
    MemstoreRow,
    RandomRowsByColumnsClient,
    SmokeExportRequest,
)

ROOT = Path(__file__).resolve().parents[2]

CONCRETE_EXPORTERS = {
    "DatabaseExporter": "datamimic_ce.engine.io.exporters.database.database_exporter",
    "ConsoleExporter": "datamimic_ce.engine.io.exporters.diagnostics.console_exporter",
    "LogExporter": "datamimic_ce.engine.io.exporters.diagnostics.log_exporter",
    "MongoDBExporter": "datamimic_ce.engine.io.exporters.database.mongodb_exporter",
    "XMLExporter": "datamimic_ce.engine.io.exporters.formats.xml_exporter",
}

INTERNAL_EXPORT_HELPERS = {
    "consume_exporters": "datamimic_ce.engine.io.exporters.session",
    "convert_xml_dict_to_json_dict": "datamimic_ce.engine.io.exporters.core.serialization",
}

INTERNAL_IO_TYPES = {
    "ExporterConfig": "datamimic_ce.engine.io.exporters.core.exporter_config",
    "ExporterStateManager": "datamimic_ce.engine.io.exporters.core.exporter_state_manager",
    "UnifiedBufferedExporter": "datamimic_ce.engine.io.exporters.core.unified_buffered_exporter",
    "create_exporter_list": "datamimic_ce.engine.io.exporters.registry",
}

IO_ONLY_CLIENT_AND_COLLECTION_BINDINGS = {
    "database_count_query_length": "datamimic_ce.engine.io.clients.operations",
    "database_get_by_page_with_type": "datamimic_ce.engine.io.clients.operations",
    "database_get_random_rows_by_columns": "datamimic_ce.engine.io.clients.operations",
    "is_mongodb_client": "datamimic_ce.engine.io.clients.operations",
    "is_rdbms_client": "datamimic_ce.engine.io.clients.operations",
    "resolve_source_collection": "datamimic_ce.engine.io.data_sources.boundary.entities",
}

IO_INTERNAL_SOURCE_BINDINGS = {
    "load_source_rows": "datamimic_ce.engine.io.files.readers",
    "weighted_csv_has_header": "datamimic_ce.engine.io.files.readers",
    "rdbms_count_source_query": "datamimic_ce.engine.io.clients.operations",
}


def test_io_root_hides_client_and_collection_operations_but_keeps_owners() -> None:
    for name, owner_name in IO_ONLY_CLIENT_AND_COLLECTION_BINDINGS.items():
        assert name not in io_api.__all__
        assert not hasattr(io_api, name)
        assert hasattr(importlib.import_module(owner_name), name)


def test_io_source_helpers_stay_internal_to_their_owners() -> None:
    for name, owner_name in IO_INTERNAL_SOURCE_BINDINGS.items():
        assert name not in io_api.__all__
        assert not hasattr(io_api, name)
        assert hasattr(importlib.import_module(owner_name), name)


def test_io_root_uses_named_reads_and_separate_sql_commands() -> None:
    operations = importlib.import_module("datamimic_ce.engine.io.clients.operations")
    commands = importlib.import_module("datamimic_ce.engine.io.clients.commands")
    router = importlib.import_module("datamimic_ce.engine.io.data_sources.router")
    for name in ("database_count_table_length", "database_get_by_page_with_query", "is_database_client"):
        assert not hasattr(io_api, name)
        assert hasattr(operations, name)
    assert io_api.execute_sql_script is commands.execute_sql_script
    assert io_api.read_rows is router.read_rows
    assert io_api.count_source is router.count_source
    assert get_type_hints(io_api.read_rows)["request"] == io_api.GenerateSourceRequest | io_api.NamedQuery
    assert get_type_hints(io_api.count_source)["request"] == io_api.CountSourceRequest | io_api.NamedTable


def test_memstore_client_protocol_is_a_public_io_contract() -> None:
    import inspect

    from datamimic_ce.engine.io import contracts

    assert io_api.RandomRowsByColumnsClient is RandomRowsByColumnsClient
    assert "RandomRowsByColumnsClient" in io_api.__all__
    assert "RandomRowsByColumnsClient" in contracts.__all__
    assert "MemstoreRow" in contracts.__all__
    assert "ColumnRow" in contracts.__all__

    signature = inspect.signature(RandomRowsByColumnsClient.get_random_rows_by_columns)
    assert list(signature.parameters) == ["self", "table_name", "column_names"]
    assert signature.parameters["table_name"].kind is inspect.Parameter.POSITIONAL_ONLY
    assert signature.parameters["column_names"].kind is inspect.Parameter.POSITIONAL_ONLY
    assert get_type_hints(RandomRowsByColumnsClient.get_random_rows_by_columns)["return"] == list[ColumnRow]

    root = json.loads((ROOT / "architecture-contract.json").read_text(encoding="utf-8"))
    root_io = next(component for component in root["components"] if component["id"] == "COMP-IO")
    assert "datamimic_ce.engine.io.api:RandomRowsByColumnsClient" in root_io["public"]
    inner = json.loads((ROOT / "docs/architecture/inner/io/architecture-contract.json").read_text(encoding="utf-8"))
    inner_api = next(component for component in inner["components"] if component["id"] == "IO-API")
    inner_contracts = next(component for component in inner["components"] if component["id"] == "IO-CONTRACTS")
    assert "datamimic_ce.engine.io.api:RandomRowsByColumnsClient" in inner_api["public"]
    assert "datamimic_ce.engine.io.contracts:RandomRowsByColumnsClient" in inner_contracts["public"]


def test_io_root_exposes_only_the_runtime_used_row_iterator() -> None:
    selection = importlib.import_module("datamimic_ce.engine.io.data_sources.selection")
    assert "select_row_iterator" in io_api.__all__
    assert io_api.select_row_iterator is selection.select_row_iterator
    assert "select_rows" not in io_api.__all__

    contract = json.loads((ROOT / "docs/architecture/inner/io/architecture-contract.json").read_text(encoding="utf-8"))
    io_api_component = next(component for component in contract["components"] if component["id"] == "IO-API")
    assert "datamimic_ce.engine.io.api:select_row_iterator" in io_api_component["public"]


def test_io_api_does_not_reexport_unused_concrete_exporters() -> None:
    for name, module_name in CONCRETE_EXPORTERS.items():
        assert name not in io_api.__all__
        assert not hasattr(io_api, name)
        assert hasattr(importlib.import_module(module_name), name)


def test_io_api_keeps_export_helpers_internal() -> None:
    for name, module_name in INTERNAL_EXPORT_HELPERS.items():
        assert name not in io_api.__all__
        assert not hasattr(io_api, name)
        assert hasattr(importlib.import_module(module_name), name)


def test_io_api_keeps_registry_and_exporter_implementation_types_internal() -> None:
    for name, module_name in INTERNAL_IO_TYPES.items():
        assert name not in io_api.__all__
        assert not hasattr(io_api, name)
        assert hasattr(importlib.import_module(module_name), name)


def test_io_api_exposes_exporter_context_support_type() -> None:
    owner = importlib.import_module("datamimic_ce.engine.io.exporters.core.exporter_context")
    assert "MemstoreProvider" in io_api.__all__
    assert io_api.MemstoreProvider is owner.MemstoreProvider
    contract = json.loads((ROOT / "architecture-contract.json").read_text(encoding="utf-8"))
    io_public = next(component["public"] for component in contract["components"] if component["id"] == "COMP-IO")
    assert all(not entry.startswith("datamimic_ce.engine.io.exporters.core.") for entry in io_public)


def test_smoke_export_request_uses_native_payload_annotations() -> None:
    annotations = get_type_hints(SmokeExportRequest)
    assert annotations["rows"] == list[dict[str, object]]
    assert annotations["params"] == dict[str, object]

    contracts = importlib.import_module("datamimic_ce.engine.io.contracts")
    assert "SmokeExportRows" not in contracts.__all__
    assert "SmokeExportParameters" not in contracts.__all__
    assert not hasattr(contracts, "SmokeExportRows")
    assert not hasattr(contracts, "SmokeExportParameters")


def test_exporter_registry_has_only_exact_memstore_visibility() -> None:
    io_contract = json.loads(
        (ROOT / "docs/architecture/inner/io/architecture-contract.json").read_text(encoding="utf-8")
    )
    io_components = {component["id"]: component for component in io_contract["components"]}
    assert io_components["IO-MEMSTORE"]["public"] == [
        "datamimic_ce.engine.io.memstore:Memstore",
        "datamimic_ce.engine.io.memstore:create_memstore",
        "datamimic_ce.engine.io.memstore:read_memstore_rows",
    ]
    assert any(item["component"] == "memstore" for item in io_components["IO-EXPORTERS"]["requires"])
    contract = json.loads(
        (ROOT / "docs/architecture/inner/io/exporters/architecture-contract.json").read_text(encoding="utf-8")
    )
    components = {component["id"]: component for component in contract["components"]}
    assert "EXPORTERS-MEMORY" not in components
    registry = components["EXPORTERS-REGISTRY"]
    assert all(item["component"] != "memory" for item in registry["requires"])
    assert all("Memstore" not in symbol for symbol in registry["public"])


def test_nested_exporter_contract_keeps_internal_owners() -> None:
    contract = json.loads(
        (ROOT / "docs/architecture/inner/io/exporters/architecture-contract.json").read_text(encoding="utf-8")
    )
    components = {component["id"]: component for component in contract["components"]}
    assert {
        "datamimic_ce.engine.io.exporters.core.exporter_config:ExporterConfig",
        "datamimic_ce.engine.io.exporters.core.exporter_state_manager:ExporterStateManager",
        "datamimic_ce.engine.io.exporters.core.unified_buffered_exporter:UnifiedBufferedExporter",
    } <= set(components["EXPORTERS-CORE"]["public"])
    assert (
        "datamimic_ce.engine.io.exporters.registry:create_exporter_list" in components["EXPORTERS-REGISTRY"]["public"]
    )


def test_smoke_export_open_values_keep_their_container_shapes() -> None:
    hints = get_type_hints(SmokeExportRequest)
    assert hints["params"] == dict[str, object]
    assert hints["rows"] == list[dict[str, object]]

    contract = json.loads((ROOT / "architecture-contract.json").read_text(encoding="utf-8"))
    rule = next(rule for rule in contract["rules"] if rule["id"] == "IO-API-TYPES")
    selectors = [
        {key: value for key, value in item.items() if key not in {"qualified_name", "position"}}
        for item in rule["allowed_positions"]
        if item["qualified_name"] == "datamimic_ce.engine.io.api.smoke_export" and item["position"] == "request"
    ]
    assert len(selectors) == 4
    assert {"field_path": "params", "annotation": "dict[str, object]"} in selectors
    assert {"field_path": "params", "annotation": "dict[str, object]", "container_depth": 1} in selectors
    assert {"field_path": "rows", "annotation": "list[dict[str, object]]"} in selectors
    assert {"field_path": "rows", "annotation": "list[dict[str, object]]", "container_depth": 2} in selectors


def test_io_native_payload_permissions_keep_exact_shapes_and_depths() -> None:
    assert get_type_hints(io_api.GenerateSourceRows)["rows"] == list[dict[str, object]]
    assert get_type_hints(io_api.read_reference)["return"] == list[dict[str, object]]
    assert get_type_hints(io_api.TestResultExporter.get_result)["return"] == dict[str, list[object]]
    assert get_type_hints(io_api.MemstoreSource.get_all_data_by_type)["return"] == list[MemstoreRow]
    assert get_type_hints(io_api.MemstoreSource.get_data_by_type)["return"] == list[MemstoreRow]
    assert get_type_hints(io_api.Memstore.get_all_data_by_type)["return"] == list[MemstoreRow]
    assert get_type_hints(io_api.Memstore.get_data_by_type)["return"] == list[MemstoreRow]
    assert not hasattr(io_api, "RdbmsConnectionConfig")
    assert not hasattr(io_api, "MongoDBConnectionConfig")
    assert not hasattr(io_api, "MongoDBConnectionValues")
    assert not hasattr(io_api, "validate_client_declaration")
    assert get_type_hints(io_api.Memstore.removeNotExistingIds)["client"] is RandomRowsByColumnsClient
    assert get_type_hints(RandomRowsByColumnsClient.get_random_rows_by_columns)["return"] == list[ColumnRow]
    assert get_type_hints(io_api.deliver_products)["capture"] == (Mapping[str, list[dict[str, object]]] | None)
    assert not hasattr(io_api, "capture_test_results")
    assert not hasattr(io_api, "consume_memstore_target")


def test_runtime_memstore_readback_accepts_the_typed_live_list() -> None:
    from datamimic_ce.engine.runtime import contracts as runtime_contracts
    from datamimic_ce.engine.runtime.lifecycle.runner import RuntimeRunSession
    from datamimic_ce.engine.runtime.tasks.setup.setup_task import SetupTask

    expected = Sequence[object] | None
    assert get_type_hints(runtime_contracts.RunSession.memstore_rows)["return"] == expected
    assert get_type_hints(RuntimeRunSession.memstore_rows)["return"] == expected
    assert get_type_hints(SetupTask.memstore_rows)["return"] == expected


def test_io_native_payload_selector_exactness() -> None:
    contract = json.loads((ROOT / "architecture-contract.json").read_text(encoding="utf-8"))
    rule = next(rule for rule in contract["rules"] if rule["id"] == "IO-API-TYPES")
    expected = [
        {
            "qualified_name": "datamimic_ce.engine.io.api.smoke_export",
            "position": "request",
            "field_path": "params",
            "annotation": "dict[str, object]",
        },
        {
            "qualified_name": "datamimic_ce.engine.io.api.smoke_export",
            "position": "request",
            "field_path": "params",
            "annotation": "dict[str, object]",
            "container_depth": 1,
        },
        {
            "qualified_name": "datamimic_ce.engine.io.api.smoke_export",
            "position": "request",
            "field_path": "rows",
            "annotation": "list[dict[str, object]]",
        },
        {
            "qualified_name": "datamimic_ce.engine.io.api.smoke_export",
            "position": "request",
            "field_path": "rows",
            "annotation": "list[dict[str, object]]",
            "container_depth": 2,
        },
        {
            "qualified_name": "datamimic_ce.engine.io.api.load_connection_profile",
            "position": "return",
            "field_path": "",
            "annotation": "dict[str, str]",
        },
    ]
    for name, position, annotation in [
        ("TestResultExporter.get_result", "return", "dict[str, list[object]]"),
        ("MemstoreSource.get_all_data_by_type", "return", "list[MemstoreRow]"),
        ("MemstoreSource.get_data_by_type", "return", "list[MemstoreRow]"),
        ("read_reference", "return", "list[dict[str, object]]"),
        ("ExportSession.prepare_page", "rows", "list[dict[str, object]]"),
    ]:
        selector = {
            "qualified_name": f"datamimic_ce.engine.io.api.{name}",
            "position": position,
            "field_path": "",
            "annotation": annotation,
        }
        expected.extend([selector, {**selector, "container_depth": 2}])

    for name, annotation, depth in (
        ("Memstore.get_all_data_by_type", "list[MemstoreRow]", 2),
        ("Memstore.get_data_by_type", "list[MemstoreRow]", 2),
        ("read_memstore_rows", "list[MemstoreRow] | None", 2),
    ):
        item = {
            "qualified_name": f"datamimic_ce.engine.io.api.{name}",
            "position": "return",
            "field_path": "",
            "annotation": annotation,
        }
        expected.extend([item, {**item, "container_depth": depth}])
    expected.append(
        {
            "qualified_name": "datamimic_ce.engine.io.api.RandomRowsByColumnsClient.get_random_rows_by_columns",
            "position": "return",
            "field_path": "",
            "annotation": "list[ColumnRow]",
            "container_depth": 2,
        }
    )
    for name, position, annotation, path, shape in [
        ("read_rows", "return", "list[dict[str, object]]", "rows", {}),
        ("read_reference", "return", "list[dict[str, object]]", "", {"container_depth": 2}),
        ("read_rows", "return", "list[dict[str, object]]", "rows", {"container_depth": 2}),
        ("read_values", "return", "Iterable[object] | None", "", {"container_depth": 1}),
        ("deliver_products", "capture", "Mapping[str, list[dict[str, object]]] | None", "", {}),
        ("deliver_products", "capture", "Mapping[str, list[dict[str, object]]] | None", "", {"mapping_depth": 2}),
        (
            "deliver_products",
            "capture",
            "Mapping[str, list[dict[str, object]]] | None",
            "",
            {"mapping_depth": 2, "container_depth": 3},
        ),
    ]:
        expected.append(
            dict(
                qualified_name=f"datamimic_ce.engine.io.api.{name}",
                position=position,
                annotation=annotation,
                field_path=path,
                **shape,
            )
        )

    def canonical(items):
        return sorted({json.dumps(item, sort_keys=True) for item in items})

    assert canonical(rule["allowed_positions"]) == canonical(expected)
    assert len(rule["allowed_positions"]) == len(set(map(lambda item: json.dumps(item, sort_keys=True), expected)))
    assert "docs/architecture/refactoring-study/experiment-2/amendment-203-variable-query-rows.md" in rule["provenance"]


def test_export_session_keeps_native_xml_rows_and_converted_scalar_rows() -> None:
    from datamimic_ce.engine.io.contracts import ExportMetadata
    from datamimic_ce.engine.io.exporters.session import PreparedPage, consume_exporters
    from datamimic_ce.engine.runtime.contexts.products import NestedExport
    from datamimic_ce.engine.runtime.tasks.generate import export_order

    assert get_type_hints(io_api.ExportSession.prepare_page)["rows"] == list[dict[str, object]]
    assert get_type_hints(consume_exporters)["xml_rows"] == list[dict[str, object]]
    assert get_type_hints(io_api.ExportSession.prepare_page)["return"] is PreparedPage
    assert get_type_hints(io_api.ExportSession.prepare_page)["metadata"] is ExportMetadata
    assert get_type_hints(io_api.ExportSession.dispatch_page)["page"] is PreparedPage
    assert get_type_hints(export_order.export_product_by_page)["export"] is NestedExport
    assert get_type_hints(NestedExport)["rows"] == list[dict[str, object]]


def test_memstore_and_exporter_have_truthful_canonical_definitions() -> None:
    import inspect

    from datamimic_ce.engine.io import contracts, memstore

    assert io_api.Memstore is memstore.Memstore
    assert io_api.Exporter is contracts.Exporter
    assert memstore.Memstore.__module__ == "datamimic_ce.engine.io.memstore"
    assert contracts.Exporter.__module__ == "datamimic_ce.engine.io.contracts"
    assert repr(memstore.Memstore) == "<class 'datamimic_ce.engine.io.memstore.Memstore'>"
    assert repr(contracts.Exporter) == "<class 'datamimic_ce.engine.io.contracts.Exporter'>"
    assert Path(inspect.getfile(memstore.Memstore)) == ROOT / "datamimic_ce/engine/io/memstore.py"
    assert Path(inspect.getfile(contracts.Exporter)) == ROOT / "datamimic_ce/engine/io/contracts.py"
    assert Path(memstore.__spec__.origin) == ROOT / "datamimic_ce/engine/io/memstore.py"
    assert Path(contracts.__spec__.origin) == ROOT / "datamimic_ce/engine/io/contracts.py"
    assert not (ROOT / "datamimic_ce/engine/io/exporters/memory/memstore.py").exists()
    assert not (ROOT / "datamimic_ce/engine/io/exporters/core/exporter.py").exists()


def test_variable_source_native_return_is_the_exact_public_owner() -> None:
    owner = importlib.import_module("datamimic_ce.engine.io.data_sources.variable")
    assert io_api.read_values is owner.read_values
    assert "read_values" in io_api.__all__
    assert get_type_hints(io_api.read_values)["return"] == Iterable[object] | None
    assert "read_variable_source" not in io_api.__all__
    assert "read_variable_query" not in io_api.__all__


def test_variable_source_request_keeps_the_required_dsl_name_type() -> None:
    name_type = get_type_hints(io_api.VariableSourceRequest)["name"]
    assert name_type is str
    for model in (VariableModel, KeyModel):
        name_field = model.model_fields["name"]
        assert name_field.is_required()
        assert name_field.annotation is name_type
