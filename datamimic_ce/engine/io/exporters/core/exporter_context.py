import os
from dataclasses import dataclass, field
from pathlib import Path
from secrets import token_hex
from typing import Protocol

from datamimic_ce.engine.io.contracts import Exporter
from datamimic_ce.engine.io.exporters.core.unified_buffered_exporter import UnifiedBufferedExporter
from datamimic_ce.engine.io.exporters.diagnostics.test_result_exporter import TestResultExporter
from datamimic_ce.engine.io.source_scope import SourceScope


class MemstoreProvider(Protocol):
    def contain(self, memstore_id: str) -> bool: ...

    def get_memstore(self, memstore_id: str) -> Exporter: ...

    def get_memstores_list(self) -> list[str]: ...


@dataclass(frozen=True)
class ExportSettings:
    descriptor_dir: Path
    encoding: str
    separator: str
    line_separator: str
    multiprocess: bool
    staging_name: str

    @property
    def buffer_root(self) -> Path:
        """Workers share the parent's staging name. Only a file export creates the directory."""
        return self.descriptor_dir / self.staging_name


def new_export_settings(
    descriptor_dir: Path, encoding: str, separator: str, line_separator: str, multiprocess: bool
) -> ExportSettings:
    """Pick a short staging name that no project entry uses, so cleanup can never remove project data."""
    while True:
        name = f"b{token_hex(6)}"
        with UnifiedBufferedExporter.buffer_io_path(descriptor_dir / name) as io_root:
            if not os.path.lexists(io_root):
                return ExportSettings(descriptor_dir, encoding, separator, line_separator, multiprocess, name)


@dataclass(frozen=True)
class ExporterContext:
    """IO's inputs for exporter construction and completion."""

    sources: SourceScope
    settings: ExportSettings
    memstore_manager: MemstoreProvider
    test_result_exporter: TestResultExporter | None
    capture_after_merge: bool = False
    buffers: dict[tuple[str, str, str], list[tuple[dict[str, object], UnifiedBufferedExporter]]] = field(
        default_factory=dict, init=False, compare=False
    )

    @property
    def task_id(self) -> str:
        return self.sources.task_id
