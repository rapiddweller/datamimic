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
    _staging_name: str = field(default_factory=lambda: f"temp_result_{token_hex(12)}", init=False)

    @property
    def buffer_root(self) -> Path:
        """Workers share the parent's staging name. Only a file export creates the directory."""
        return self.descriptor_dir / self._staging_name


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
