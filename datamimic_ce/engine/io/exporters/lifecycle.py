"""IO-owned completion and cleanup for buffered exports."""

import re
import shutil
from pathlib import Path

from datamimic_ce.engine.io.contracts import ExecutedExport
from datamimic_ce.engine.io.exporters.core.unified_buffered_exporter import ExporterError
from datamimic_ce.engine.io.exporters.registry import buffered_exporters
from datamimic_ce.engine.io.exporters.session import ExportSession
from datamimic_ce.errors import IssueCode, export_config_error, is_user_error


def complete_exports(scope: ExportSession, actual: dict[ExecutedExport, set[int]]) -> None:
    """Finish every contributing worker's chunks before publishing any artifact."""
    ready = []
    for export, workers in actual.items():
        exporters = buffered_exporters(scope._context, export.product_name, export.export_uri, export.targets)
        ready.extend(exporters)
        for worker in sorted(workers):
            for exporter in exporters:
                try:
                    exporter.finalize_chunks(worker)
                except Exception as error:
                    if is_user_error(error):
                        raise
                    raise export_config_error(
                        code=IssueCode.EXPORT_FLUSH_FAILED, detail=type(error).__name__
                    ) from error

    moved: set[Path] = set()
    try:
        for exporter in ready:
            exporter.save_exported_result(moved)
    except Exception as error:
        published = tuple(path for item in ready for path in item.published_files)
        if not published:
            raise
        raise ExporterError(
            f"Export failed after publishing {len(published)} file(s). Check existing output before retrying.",
            published_files=published,
        ) from error


def cleanup_exporter_chunks(descriptor_dir: Path, task_id: str) -> None:
    prefix = descriptor_dir / f"temp_result_{task_id}_pid_"
    chunk = re.compile(rf"{re.escape(prefix.name)}[0-9]+_exporter_")
    for temp_dir in prefix.parent.glob("*_exporter_*"):
        if chunk.match(temp_dir.name):
            shutil.rmtree(temp_dir)
