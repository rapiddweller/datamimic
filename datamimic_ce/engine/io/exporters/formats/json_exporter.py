import base64
import json
import logging
import os
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

from datamimic_ce.engine.io.contracts import BSON_OBJECT_ID, derives_from_optional_type
from datamimic_ce.engine.io.exporters.core.exporter_config import ExporterConfig
from datamimic_ce.engine.io.exporters.core.unified_buffered_exporter import UnifiedBufferedExporter

logger = logging.getLogger("DATAMIMIC")

_ARRAY_START = "["
_ARRAY_END = b"]"
_SEPARATOR = ","


class DateTimeEncoder(json.JSONEncoder):
    """Custom JSON encoder for engine value types the stdlib encoder rejects."""

    def default(self, o: object) -> str:
        if isinstance(o, datetime | date):  # datetime is a date subclass; both isoformat
            return o.isoformat()
        if isinstance(o, Decimal):
            return str(o)
        if isinstance(o, bytes | bytearray):
            return base64.b64encode(o).decode("ascii")  # binary field -> base64 text
        if derives_from_optional_type(o, BSON_OBJECT_ID):
            return str(o)
        return super().default(o)


class JsonExporter(UnifiedBufferedExporter):
    """
    Exports generated data to JSON or NDJSON format, saved on object storage.
    Supports chunking and format configuration.
    """

    def __init__(self, config: ExporterConfig, params: dict):
        self.use_ndjson = params.get("use_ndjson")
        super().__init__("json", config)

    def _write_data_to_buffer(self, data: list[dict], worker_id: int, chunk_idx: int) -> None:
        """Writes data to the current buffer file in NDJSON format."""
        try:
            buffer_file = self._get_buffer_file(worker_id, chunk_idx)
            # Open buffer file in append mode
            with self.buffer_io_path(buffer_file) as io_file, io_file.open("a+", encoding=self.encoding) as file:
                # Handle chunk size == 1
                if self.chunk_size == 1:
                    # Write in JSON format
                    if data:
                        # Write single record directly; an .ndjson file holds one record on one line
                        json.dump(data[0], file, cls=DateTimeEncoder, indent=None if self.use_ndjson else 4)
                        file.write("\n")
                # Write in NDJSON format
                elif self.use_ndjson:
                    # Write records one at a time
                    for record in data:
                        json.dump(record, file, cls=DateTimeEncoder)
                        file.write("\n")
                        del record  # Free memory after each record
                else:
                    file.seek(0, os.SEEK_END)
                    if file.tell() == 0:
                        file.write(_ARRAY_START + "\n")
                    else:
                        file.seek(file.tell() - 1, os.SEEK_SET)
                        last_char = file.read(1)
                        if last_char != _ARRAY_START:
                            file.write(_SEPARATOR + "\n")

                    # Write records one at a time
                    for i, record in enumerate(data):
                        json.dump(record, file, cls=DateTimeEncoder)
                        if i < len(data) - 1:
                            file.write(_SEPARATOR + "\n")
                        else:
                            file.write("\n")
                        del record  # Free memory after each record
                logger.debug(f"Wrote {len(data)} records to buffer file: {buffer_file}")
            # Log the number of records written
            logger.debug(f"Wrote {len(data)} records to buffer file: {buffer_file}")
        except Exception as e:
            logger.error(f"Error occurred while writing to buffer file: {e}")
            raise e

    def _finalize_buffer_file(self, buffer_file: Path) -> None:
        """Finalizes the buffer file by ensuring it is a valid JSON array and write to output."""
        if not self.use_ndjson and (self.chunk_size is None or self.chunk_size > 1):
            with self.buffer_io_path(buffer_file) as io_file, io_file.open("r+b") as file:
                file.seek(0, os.SEEK_END)  # Move to the end of file
                if file.tell() == 0:
                    # File is empty, nothing to do
                    return

                # Read backwards to find the last non-whitespace character
                position = file.tell() - 1
                while position >= 0:
                    file.seek(position)
                    last_char = file.read(1)
                    if last_char.strip(b" \n\r\t"):
                        break
                    position -= 1
                else:
                    # File contains only whitespace
                    return

                if last_char == _ARRAY_END:
                    # File is already finalized
                    logger.debug(f"Buffer file {buffer_file} is already finalized.")
                    return
                elif last_char == _SEPARATOR.encode("ascii"):
                    # Remove the last comma
                    file.seek(position)
                    file.truncate()
                    logger.debug(f"Removed trailing comma from buffer file {buffer_file}.")

                # Append the closing bracket
                file.write(_ARRAY_END)
                file.flush()
                logger.debug(f"Appended closing bracket to buffer file {buffer_file}.")

    def get_file_extension(self) -> str:
        """Defines the file suffix based on the format."""
        return "ndjson" if self.use_ndjson else "json"

    def _get_content_type(self) -> str:
        """Returns the content type based on the format."""
        return "application/x-ndjson" if self.use_ndjson else "application/json"

    def count_buffered_rows(self, worker_id: int) -> int:
        count = 0
        for buffer_file in self._buffer_glob(self._get_buffer_tmp_dir(worker_id), f"*.{self.get_file_extension()}"):
            with self.buffer_io_path(buffer_file) as io_file, io_file.open(encoding=self.encoding) as file:
                if self.chunk_size != 1 and self.use_ndjson:
                    count += sum(1 for line in file if line.strip())
                    continue
                payload = json.load(file)
                if isinstance(payload, list):
                    count += len(payload)
                elif isinstance(payload, dict):
                    count += 1
                else:
                    raise ValueError(f"Unexpected JSON export root type: {type(payload).__name__}")
        return count
