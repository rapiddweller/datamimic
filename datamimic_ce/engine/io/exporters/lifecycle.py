"""IO-owned completion and cleanup for buffered exports."""

import shutil
from pathlib import Path

from datamimic_ce.engine.io.contracts import ExecutedExport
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

    for exporter in ready:
        exporter.save_exported_result()


def cleanup_exporter_chunks(descriptor_dir: Path, task_id: str) -> None:
    for temp_dir in descriptor_dir.glob(f"temp_result_{task_id}_pid_*_exporter_*"):
        shutil.rmtree(temp_dir)
