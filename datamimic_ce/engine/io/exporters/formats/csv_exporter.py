# DATAMIMIC
# Copyright (c) 2023-2025 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License.
# See LICENSE file for the full text of the license.
# For questions and support, contact: info@rapiddweller.com
import ast
import base64
import csv
import logging
import os
from pathlib import Path

from datamimic_ce.engine.io.exporters.core.exporter_config import ExporterConfig
from datamimic_ce.engine.io.exporters.core.unified_buffered_exporter import UnifiedBufferedExporter

logger: logging.Logger = logging.getLogger("DATAMIMIC")


class CSVExporter(UnifiedBufferedExporter):
    """
    Export generated data to CSV saved on Minio server
    """

    def __init__(self, config: ExporterConfig, params: dict):
        fieldnames = params.get("fieldnames")
        # fieldnames may arrive as a string literal from the DSL target params
        if isinstance(fieldnames, str):
            try:
                fieldnames = ast.literal_eval(fieldnames)
            except Exception as e:
                raise ValueError(f"Error parsing fieldnames {fieldnames}: {e}") from e
        self.fieldnames = fieldnames or []
        # Retrieve delimiter/quoting from params or use setup defaults
        self.delimiter = params.get("delimiter") or config.default_separator or ","
        self.quotechar = params.get("quotechar") or '"'
        self.quoting = params.get("quoting") or csv.QUOTE_MINIMAL
        self.line_terminator = params.get("line_terminator") or config.default_line_separator or os.linesep or "\n"
        super().__init__("csv", config)

    def _write_data_to_buffer(self, data: list[dict], worker_id: int, chunk_idx: int) -> None:
        """Writes data to the current buffer file in CSV format."""
        try:
            buffer_file = self._get_buffer_file(worker_id, chunk_idx)
            if buffer_file is None:
                return
            with self.buffer_io_path(buffer_file) as io_file:
                write_header = not io_file.exists() or io_file.stat().st_size == 0
                if not self.fieldnames and data:
                    self.fieldnames = list(data[0].keys())
                fieldnames = self.fieldnames
                if not write_header:
                    with io_file.open(newline="", encoding=self._encoding) as csvfile:
                        fieldnames = next(csv.reader(csvfile, delimiter=self.delimiter, quotechar=self.quotechar))
                with io_file.open("a", newline="", encoding=self._encoding) as csvfile:
                    writer = csv.DictWriter(
                        csvfile,
                        fieldnames=fieldnames,
                        delimiter=self.delimiter,
                        quotechar=self.quotechar,
                        quoting=self.quoting,
                        extrasaction="ignore",
                    )
                    if write_header and fieldnames:
                        writer.writeheader()
                    for record in data:
                        if any(isinstance(v, bytes | bytearray) for v in record.values()):
                            # binary cell -> base64 text (csv would otherwise write the b'...' repr)
                            record = {
                                k: base64.b64encode(v).decode("ascii") if isinstance(v, bytes | bytearray) else v
                                for k, v in record.items()
                            }
                        writer.writerow(record)
            logger.debug(f"Wrote {len(data)} records to buffer file: {buffer_file}")
        except Exception as e:
            logger.error(f"Error writing data to buffer: {e}")
            raise

    def get_file_extension(self) -> str:
        """Defines the file suffix based on the format."""
        return "csv"

    def _get_content_type(self) -> str:
        """Returns the MIME type for the data content."""
        return "text/csv"

    def count_buffered_rows(self, worker_id: int) -> int:
        count = 0
        for buffer_file in self._buffer_glob(self._get_buffer_tmp_dir(worker_id), "*.csv"):
            with (
                self.buffer_io_path(buffer_file) as io_file,
                io_file.open(newline="", encoding=self.encoding) as csvfile,
            ):
                count += sum(
                    1
                    for _ in csv.DictReader(
                        csvfile,
                        delimiter=self.delimiter,
                        quotechar=self.quotechar,
                        quoting=self.quoting,
                    )
                )
        return count

    def _finalize_buffer_file(self, buffer_file: Path) -> None:
        # No finalization needed for CSV files
        pass
