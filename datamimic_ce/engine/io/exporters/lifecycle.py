"""IO-owned completion and cleanup for buffered exports."""

import os
from pathlib import Path

from datamimic_ce.engine.io.contracts import ExecutedExport
from datamimic_ce.engine.io.exporters.core.exporter_context import ExportSettings
from datamimic_ce.engine.io.exporters.core.unified_buffered_exporter import (
    ExporterError,
    FileIdentity,
    UnifiedBufferedExporter,
)
from datamimic_ce.engine.io.exporters.registry import buffered_exporters
from datamimic_ce.engine.io.exporters.session import ExportSession
from datamimic_ce.errors import IssueCode, export_config_error, is_user_error


def complete_exports(scope: ExportSession, actual: dict[ExecutedExport, set[int]]) -> None:
    """Finish every contributing worker's chunks before publishing any artifact."""
    ready: dict[UnifiedBufferedExporter, set[int]] = {}
    for export, workers in actual.items():
        exporters = buffered_exporters(scope._context, export.product_name, export.export_uri, export.targets)
        for worker in sorted(workers):
            for exporter in exporters:
                finalized = ready.setdefault(exporter, set())
                if worker in finalized:
                    continue
                try:
                    exporter.finalize_chunks(worker)
                    finalized.add(worker)
                except Exception as error:
                    if is_user_error(error):
                        raise
                    raise export_config_error(
                        code=IssueCode.EXPORT_FLUSH_FAILED, detail=type(error).__name__
                    ) from error

    moved: set[FileIdentity] = set()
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


def cleanup_exporter_chunks(settings: ExportSettings) -> None:
    """Discard only this invocation's private staging directory."""
    root = settings.buffer_root.absolute()
    with UnifiedBufferedExporter.buffer_io_path(root) as io_root:
        if not io_root.exists() or io_root.is_symlink():
            return
        # The bounded executor must see each absolute target. rmtree uses relative
        # names with directory descriptors, which that executor cannot verify.
        for directory, subdirs, files in os.walk(io_root, topdown=False):
            for name in files:
                (Path(directory) / name).unlink()
            for name in subdirs:
                child = Path(directory) / name
                if child.is_symlink():
                    child.unlink()
                else:
                    child.rmdir()
        io_root.rmdir()
