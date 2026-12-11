from inspect import signature
from typing import get_type_hints

from datamimic_ce.engine.io import api as io_api
from datamimic_ce.engine.io.exporters.core.exporter_context import ExportSettings, MemstoreProvider
from datamimic_ce.engine.io.source_scope import SourceScope


def test_export_factory_accepts_a_source_scope_instead_of_live_clients():
    assert not hasattr(io_api, "ExporterContext")
    parameters = signature(io_api.open_exports).parameters
    assert list(parameters) == ["worker_id", "sources", "settings", "stores", "capture"]
    hints = get_type_hints(io_api.open_exports)
    assert hints["sources"] is SourceScope
    assert hints["settings"] is ExportSettings
    assert hints["stores"] is MemstoreProvider
    assert hints["return"] is io_api.ExportSession
