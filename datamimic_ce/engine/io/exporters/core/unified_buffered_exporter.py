import hashlib
import logging
import ntpath
import os
import shutil
import time
from abc import ABC, abstractmethod
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from datamimic_ce.engine.dsl.vocabulary.constants.exporter_constants import EXPORTER_OUTPUT_DIR
from datamimic_ce.engine.io.contracts import Exporter
from datamimic_ce.engine.io.exporters.core.exporter_config import ExporterConfig
from datamimic_ce.engine.io.exporters.core.exporter_state_manager import ExporterStateManager
from datamimic_ce.errors import DescriptorLocation, check_file_target, is_user_error

logger = logging.getLogger("DATAMIMIC")

# Device and file index. Path equality is not file identity: Windows folds the Kelvin sign into "k"
# although both names are distinct files, while APFS aliases composed and decomposed names.
# A filesystem that reports inode 0 (some SMB, FUSE, ReFS) gives no identity, so the path stands in.
FileIdentity = tuple[int, int] | Path


def _file_identity(path: Path, status: os.stat_result) -> FileIdentity:
    return (status.st_dev, status.st_ino) if status.st_ino else path


def _ordinary_error_filename(name: str | bytes | None) -> str | bytes | None:
    if not isinstance(name, str):
        return name
    if name.lower().startswith("\\\\?\\unc\\"):
        return "\\\\" + name[8:]
    if name.startswith("\\\\?\\"):
        return name[4:]
    return name


def _ordinary_oserror(error: OSError) -> OSError:
    """Rebuild a native error whose file names carry the extended-length spelling."""
    if error.filename is None and error.filename2 is None:
        return error
    return type(error)(
        error.errno,
        error.strerror,
        _ordinary_error_filename(error.filename),
        None,
        _ordinary_error_filename(error.filename2),
    )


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

    @staticmethod
    @contextmanager
    def buffer_io_path(path: Path) -> Iterator[Path]:
        """Use extended-length Windows paths for staging I/O only; publication and state keep ordinary paths."""
        if os.path is not ntpath:
            yield path
            return
        absolute = os.path.abspath(path)
        if not absolute.startswith("\\\\?\\"):
            absolute = "\\\\?\\UNC\\" + absolute[2:] if absolute.startswith("\\\\") else "\\\\?\\" + absolute
        try:
            yield Path(absolute)
        except OSError as error:
            # Native errors keep the OS spelling, also for a child or ancestor of the supplied path.
            ordinary = _ordinary_oserror(error)
            if ordinary is error:
                raise
            raise ordinary from error

    @classmethod
    def _buffer_glob(cls, directory: Path, pattern: str) -> Iterator[Path]:
        with cls.buffer_io_path(directory) as io_directory:
            for match in io_directory.glob(pattern):
                yield directory / match.relative_to(io_directory)

    def __init__(self, exporter_type: str, config: ExporterConfig):
        if config.chunk_size is not None and config.chunk_size <= 0:
            raise ValueError("Chunk size must be a positive integer or None for unlimited size.")

        self.published_files: list[Path] = []
        self._exporter_type = exporter_type
        self.product_name = config.product_name  # Name of the product being exported
        self._encoding = config.encoding or config.default_encoding
        self._mp = config.use_mp  # Multiprocessing flag
        self._config = config
        self._chunk_size = config.chunk_size  # Max entities per chunk
        self._finalized_buffer_files: dict[Path, FileIdentity] = {}  # preserve worker and chunk order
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
        root = self._config.buffer_root
        if root is None:
            # Standalone smoke checks already run inside their own temporary directory.
            buffer_temp_dir = self._config.descriptor_dir / (
                f"temp_result_{self._config.task_id}_pid_{worker_id}_exporter_"
                f"{self._exporter_type}_product_{self._buffer_product_name}"
            )
        else:
            buffer_temp_dir = root / f"{worker_id}_{self._exporter_type}_{self._buffer_product_name}"
        return buffer_temp_dir

    def _get_buffer_file(self, worker_id: int, chunk_index: int) -> Path:
        """
        Get the buffer file for the current chunk index.
        """
        if not self._chunk_size:
            filename = f"{self.product_name}.{self.get_file_extension()}"
        else:
            filename = f"{self.product_name}_{chunk_index}.{self.get_file_extension()}"
        buffer_dir = self._get_buffer_tmp_dir(worker_id)
        # Only a write creates the directory; counting and finalizing must leave no empty staging behind.
        with self.buffer_io_path(buffer_dir) as io_dir:
            io_dir.mkdir(parents=True, exist_ok=True)
        return buffer_dir / filename

    def _write_batch_with_retry(self, batch: list[dict], worker_id: int, chunk_idx: int) -> None:
        """Write a batch of data with retry mechanism."""
        buffer_file: Path = self._get_buffer_file(worker_id, chunk_idx)
        self._finalized_buffer_files.pop(buffer_file, None)  # new rows reopen the file
        with self.buffer_io_path(buffer_file) as io_file:
            original_size = io_file.stat().st_size if io_file.exists() else None
        for attempt in range(self.MAX_RETRIES):
            try:
                self._write_data_to_buffer(batch, worker_id, chunk_idx)
                return
            except Exception as e:
                if is_user_error(e):
                    raise
                with self.buffer_io_path(buffer_file) as io_file:
                    if original_size is None:
                        io_file.unlink(missing_ok=True)
                    else:
                        os.truncate(io_file, original_size)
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
                state_storage.rotate_chunk()
                # Reload state from storage after rotation
                current_counter = state_storage.current_counter

        # Save state to storage
        state_storage.save_state(global_counter, current_counter)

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
            for buffer_file in self._buffer_glob(self._get_buffer_tmp_dir(worker_id), pattern):
                if buffer_file in self._finalized_buffer_files:
                    continue
                self._finalize_buffer_file(buffer_file)
                with self.buffer_io_path(buffer_file) as io_file:
                    status = io_file.stat()
                self._finalized_buffer_files[buffer_file] = _file_identity(buffer_file, status)
        except Exception as e:
            if is_user_error(e):
                raise
            logger.error(f"Failed to finalize chunks: {e}")
            raise ExportError(f"Failed to finalize chunks: {e}") from e

    def save_exported_result(self, moved: set[FileIdentity]) -> None:
        """Move finalized files, recording the actual destination after each successful move."""
        logger.info(f"Saving exported result for product {self.product_name} with {self._exporter_type} exporter")

        # exportUri names the output subdirectory (EE parity: prefix replaces the task_id dir); default
        # keeps the task_id dir so concurrent runs stay isolated.
        exporter_dir_path = (
            self._config.descriptor_dir / EXPORTER_OUTPUT_DIR / (self._config.export_uri or self._config.task_id)
        )
        exporter_dir_path = (
            check_file_target(
                exporter_dir_path,
                DescriptorLocation("generate", attribute="exportUri"),
                declared=self._config.export_uri or self._config.task_id,
            )
            or exporter_dir_path
        )

        exporter_dir_path.mkdir(parents=True, exist_ok=True)

        for file, identity in self._finalized_buffer_files.items():
            # Distinct target spellings can write to the same physical chunk.
            if identity in moved:
                continue
            target_path = exporter_dir_path / file.name
            version = 1
            # If file exists, create versioned file
            while target_path.exists():
                logger.warning(f"File {target_path} already exists. Creating version {version}")
                base_name = file.stem  # Gets filename without extension
                target_path = exporter_dir_path / f"{base_name}_{version}{file.suffix}"
                version += 1

            with self.buffer_io_path(file) as io_file:
                self.published_files.append(Path(shutil.move(io_file, target_path)))
            moved.add(identity)

    @abstractmethod
    def _finalize_buffer_file(self, buffer_file: Path) -> None:
        """Finalizes the current buffer file."""
        pass
