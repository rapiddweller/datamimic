import hashlib
import logging
import os
import pathlib
import shutil
import time
from abc import ABC, abstractmethod
from pathlib import Path

from datamimic_ce.engine.dsl.vocabulary.constants.exporter_constants import EXPORTER_OUTPUT_DIR
from datamimic_ce.engine.io.contracts import Exporter
from datamimic_ce.engine.io.exporters.core.exporter_config import ExporterConfig
from datamimic_ce.engine.io.exporters.core.exporter_state_manager import ExporterStateManager
from datamimic_ce.errors import DescriptorLocation, check_file_target, is_user_error

logger = logging.getLogger("DATAMIMIC")


class ExporterError(Exception):
    """A failed export can leave successfully moved files at their destinations."""

    def __init__(self, *args: object, published_files: tuple[Path, ...] = ()) -> None:
        super().__init__(*args)
        self.published_files = published_files


class BufferFileError(ExporterError):
    """Exception raised for errors related to buffer file operations."""

    pass


class ExportError(ExporterError):
    """Exception raised during data export/upload."""

    pass


class UnifiedBufferedExporter(Exporter, ABC):
    """
    Abstract exporter that collects data until chunk size is reached.
    Manages chunking by grouping entities into files based on user-defined chunk size.
    Supports multiple formats (e.g., JSON, CSV, XML) and storage backends.
    """

    MAX_RETRIES = 3
    RETRY_DELAY = 0.1  # seconds

    def __init__(self, exporter_type: str, config: ExporterConfig):
        if config.chunk_size is not None and config.chunk_size <= 0:
            raise ValueError("Chunk size must be a positive integer or None for unlimited size.")

        self.published_files: list[Path] = []
        self._exporter_type = exporter_type
        self.product_name = config.product_name  # Name of the product being exported
        self._encoding = config.encoding or config.default_encoding
        self._mp = config.use_mp  # Multiprocessing flag
        self._task_id = config.task_id  # Task ID for tracking
        self._descriptor_dir = config.descriptor_dir  # Directory for storing temp files
        self._chunk_size = config.chunk_size  # Max entities per chunk
        # exportUri: a validated output-directory prefix; falls back to the task_id dir when unset.
        self._export_uri = config.export_uri
        self._finalized_buffer_files: set[Path] = set()  # finalize runs once per buffer file
        # Same-named products in conditional branches may write to different destinations.
        suffix = hashlib.sha256(config.export_uri.encode()).hexdigest()[:16] if config.export_uri else None
        self._buffer_product_name = f"{self.product_name}_uri_{suffix}" if suffix else self.product_name

    @property
    def encoding(self) -> str:
        return self._encoding

    @property
    def chunk_size(self) -> int | None:
        return self._chunk_size

    def _get_buffer_tmp_dir(self, worker_id: int) -> Path:
        """
        Get the temporary buffer directory for the current worker.
        """
        buffer_temp_dir = (
            self._descriptor_dir / f"temp_result_{self._task_id}_pid_{worker_id}_exporter_"
            f"{self._exporter_type}_product_{self._buffer_product_name}"
        )
        # Create directory if it doesn't exist
        pathlib.Path(buffer_temp_dir).mkdir(parents=True, exist_ok=True)

        return buffer_temp_dir

    def _get_buffer_file(self, worker_id: int, chunk_index: int) -> Path:
        """
        Get the buffer file for the current chunk index.
        """
        if not self._chunk_size:
            filename = f"{self.product_name}.{self.get_file_extension()}"
        else:
            filename = f"{self.product_name}_{chunk_index}.{self.get_file_extension()}"
        buffer_file = self._get_buffer_tmp_dir(worker_id) / filename

        return buffer_file

    def _write_batch_with_retry(self, batch: list[dict], worker_id: int, chunk_idx: int) -> None:
        """Write a batch of data with retry mechanism."""
        buffer_file: Path = self._get_buffer_file(worker_id, chunk_idx)
        self._finalized_buffer_files.discard(buffer_file)  # new rows reopen the file
        original_size = buffer_file.stat().st_size if buffer_file.exists() else None
        for attempt in range(self.MAX_RETRIES):
            try:
                self._write_data_to_buffer(batch, worker_id, chunk_idx)
                return
            except Exception as e:
                if is_user_error(e):
                    raise
                if original_size is None:
                    buffer_file.unlink(missing_ok=True)
                else:
                    os.truncate(buffer_file, original_size)
                logger.error(f"Attempt {attempt + 1} failed to write batch: {e}")
                if attempt == self.MAX_RETRIES - 1:
                    raise BufferFileError(f"Failed to write batch after {self.MAX_RETRIES} attempts: {e}") from e
                time.sleep(self.RETRY_DELAY * (attempt + 1))

    @abstractmethod
    def _write_data_to_buffer(self, data: list[dict], worker_id: int, chunk_idx: int) -> None:
        """Writes data to the current buffer file."""
        pass

    @staticmethod
    def _validate_product(product: tuple) -> tuple[list[dict], dict | None]:
        """
        Validates the structure of a product tuple.

        :param product: Tuple in the form of (name, data) or (name, data, extra).
        :return: Tuple unpacked as (data, extra).
        :raises ValueError: If product structure is invalid.
        """
        # Check the type and length of product
        if not isinstance(product, tuple):
            raise ValueError("Product must be a tuple of (name, data) or (name, data, extra)")

        if len(product) not in {2, 3}:
            raise ValueError("Product must be a tuple of (name, data) or (name, data, extra)")

        name, data = product[:2]  # Always present
        extra = product[2] if len(product) == 3 else None

        # Check for None name or data
        if name is None or data is None:
            raise ValueError("Product must contain non-None name and data")

        # Check that extra, if present, is a dictionary
        if extra is not None and not isinstance(extra, dict):
            raise ValueError("Extra data, if present, must be a dictionary")

        return data, extra

    def consume(self, product: tuple, stmt_full_name: str, exporter_state_manager: ExporterStateManager) -> None:
        """
        Store data into buffer files.
        """

        # Validate product structure
        data, extra = self._validate_product(product)
        logger.debug(f"Storing data for '{self.product_name}' with {len(data)} records")

        # Get exporter state storage
        exporter_state_key = f"product_{stmt_full_name}_{self._buffer_product_name}_{self.get_file_extension()}"
        state_storage = exporter_state_manager.get_storage(exporter_state_key)

        # Determine writing batch size
        batch_size = min(1000, self._chunk_size or len(data))

        idx = 0
        total_data = len(data)

        # Load state from storage
        global_counter = state_storage.global_counter
        current_counter = state_storage.current_counter
        logger.debug(
            f"Storing {total_data} records for PID {exporter_state_manager.worker_id}, initial count {current_counter}"
        )

        # Write data in batches
        while idx < total_data:
            space_left = self._chunk_size - current_counter if self._chunk_size else total_data - idx
            current_batch_size = min(batch_size, space_left)
            batch = data[idx : idx + current_batch_size]

            self._write_batch_with_retry(batch, exporter_state_manager.worker_id, state_storage.chunk_index)

            current_counter += len(batch)
            global_counter += len(batch)

            idx += len(batch)
            # Finalize chunk and rotate
            if self._chunk_size and current_counter >= self._chunk_size and idx < total_data:
                # Rotate chunk only if there is more data to process
                exporter_state_manager.rotate_chunk(exporter_state_key)
                # Reload state from storage after rotation
                current_counter = state_storage.current_counter

        # Save state to storage
        exporter_state_manager.save_state(exporter_state_key, global_counter, current_counter)

    @abstractmethod
    def get_file_extension(self) -> str:
        """Return file extension for data content."""
        pass

    @abstractmethod
    def count_buffered_rows(self, worker_id: int) -> int:
        """Count rows present in finalized buffer files for smoke verification."""
        pass

    @abstractmethod
    def _get_content_type(self) -> str:
        """Return MIME type for data content."""
        pass

    def finalize_chunks(self, worker_id: int) -> None:
        """Finalize remaining chunks with error handling."""
        try:
            pattern = f"*.{self.get_file_extension()}"
            for buffer_file in self._get_buffer_tmp_dir(worker_id).glob(pattern):
                if buffer_file in self._finalized_buffer_files:
                    continue
                self._finalize_buffer_file(buffer_file)
                self._finalized_buffer_files.add(buffer_file)
        except Exception as e:
            if is_user_error(e):
                raise
            logger.error(f"Failed to finalize chunks: {e}")
            raise ExportError(f"Failed to finalize chunks: {e}") from e

    def save_exported_result(self) -> None:
        """Move finalized files, recording the actual destination after each successful move."""
        logger.info(f"Saving exported result for product {self.product_name} with {self._exporter_type} exporter")

        # exportUri names the output subdirectory (EE parity: prefix replaces the task_id dir); default
        # keeps the task_id dir so concurrent runs stay isolated.
        exporter_dir_path = self._descriptor_dir / EXPORTER_OUTPUT_DIR / (self._export_uri or self._task_id)
        exporter_dir_path = (
            check_file_target(
                exporter_dir_path,
                DescriptorLocation("generate", attribute="exportUri"),
                declared=self._export_uri or self._task_id,
            )
            or exporter_dir_path
        )

        exporter_dir_path.mkdir(parents=True, exist_ok=True)

        # Only move files with the correct extension
        all_buffer_tmp_dirs = self._descriptor_dir.glob(
            f"temp_result_{self._task_id}_pid_*_exporter_{self._exporter_type}_product_{self._buffer_product_name}"
        )
        for buffer_tmp_dir in all_buffer_tmp_dirs:
            for file in buffer_tmp_dir.glob(f"*.{self.get_file_extension()}"):
                target_path = exporter_dir_path / file.name
                version = 1
                # If file exists, create versioned file
                while target_path.exists():
                    logger.warning(f"File {target_path} already exists. Creating version {version}")
                    base_name = file.stem  # Gets filename without extension
                    target_path = exporter_dir_path / f"{base_name}_{version}{file.suffix}"
                    version += 1

                self.published_files.append(Path(shutil.move(file, target_path)))

    @abstractmethod
    def _finalize_buffer_file(self, buffer_file: Path) -> None:
        """Finalizes the current buffer file."""
        pass
