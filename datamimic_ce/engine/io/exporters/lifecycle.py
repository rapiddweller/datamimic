"""IO-owned completion and cleanup for buffered exports."""

import os
import secrets
import shutil
from pathlib import Path

from datamimic_ce.engine.io.exporters.core.exporter_context import ExporterContext
from datamimic_ce.engine.io.exporters.core.unified_buffered_exporter import ExporterError, UnifiedBufferedExporter
from datamimic_ce.engine.io.exporters.registry import create_exporter_list
from datamimic_ce.errors import ExternalFailureCause, IssueCode, export_config_error, is_user_error
from datamimic_ce.errors.base import attach_cause


def _buffered_exporters(
    setup_context: ExporterContext,
    product_name: str,
    export_uri: str | None,
    targets: list[str],
) -> list[UnifiedBufferedExporter]:
    _, without_operation = create_exporter_list(setup_context, product_name, export_uri, targets)
    return [exporter for exporter in without_operation if isinstance(exporter, UnifiedBufferedExporter)]


def finalize_exporter_chunks(
    setup_context: ExporterContext,
    product_name: str,
    export_uri: str | None,
    targets: list[str],
    worker_ids: range,
) -> None:
    """Finalize every worker's chunks before any artifact is published."""
    for exporter in _buffered_exporters(setup_context, product_name, export_uri, targets):
        for worker_id in worker_ids:
            try:
                exporter.finalize_chunks(worker_id)
            except Exception as error:
                if is_user_error(error):
                    raise
                raise export_config_error(code=IssueCode.EXPORT_FLUSH_FAILED, detail=type(error).__name__) from error


def publish_exported_artifacts(
    setup_context: ExporterContext,
    product_name: str,
    export_uri: str | None,
    targets: list[str],
) -> None:
    """Publish only after Runtime completes the separate finalization pass."""
    for exporter in _buffered_exporters(setup_context, product_name, export_uri, targets):
        exporter.save_exported_result()


def create_exporter_buffer_root(descriptor_dir: Path) -> Path:
    """Choose an unused random per-run root without writing to the project."""
    while True:
        root = descriptor_dir / f"b{secrets.token_hex(6)}"
        with UnifiedBufferedExporter.buffer_io_path(root) as io_root:
            if not os.path.lexists(io_root):
                return root


def cleanup_exporter_chunks(buffer_root: Path) -> None:
    """Remove only this run's root, after its workers have finished."""
    with UnifiedBufferedExporter.buffer_io_path(buffer_root) as io_root:
        if not io_root.is_symlink() and io_root.exists():
            shutil.rmtree(io_root)


def normalize_exporter_error_cause_for_transport(error: BaseException) -> None:
    """Normalize exporter-owned causes only in the private worker's transport edition."""
    current = error
    seen = {id(error)}
    while current.__cause__ is not None:
        cause = current.__cause__
        if id(cause) in seen:
            return
        seen.add(id(cause))
        if isinstance(cause, ExporterError):
            cause_types: list[str] = []
            nested: BaseException | None = cause
            nested_seen: set[int] = set()
            while nested is not None and id(nested) not in nested_seen and len(cause_types) < 16:
                nested_seen.add(id(nested))
                cause_types.append(f"{type(nested).__module__}.{type(nested).__name__}")
                nested = nested.__cause__
            attach_cause(current, ExternalFailureCause(cause_types[0], tuple(cause_types)), type(current))
            return
        current = cause
