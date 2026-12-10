from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from datamimic_ce.engine.io.clients.client import RegisteredClient
from datamimic_ce.engine.io.contracts import Exporter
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
    multiprocess: bool | None


@dataclass(frozen=True)
class ExporterContext:
    """IO's inputs for exporter construction and completion."""

    sources: SourceScope
    settings: ExportSettings
    memstore_manager: MemstoreProvider
    test_result_exporter: TestResultExporter | None

    @property
    def task_id(self) -> str:
        return self.sources._task_id

    @property
    def clients(self) -> dict[str, RegisteredClient]:
        return self.sources._clients
