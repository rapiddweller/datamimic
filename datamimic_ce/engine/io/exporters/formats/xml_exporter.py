# DATAMIMIC
# Copyright (c) 2023-2025 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License.
# See LICENSE file for the full text of the license.
# For questions and support, contact: info@rapiddweller.com


import codecs
import logging
from datetime import datetime
from pathlib import Path

import xmltodict
from lxml import etree

from datamimic_ce.engine.io.exporters.core.exporter_config import ExporterConfig
from datamimic_ce.engine.io.exporters.core.unified_buffered_exporter import ExporterError, UnifiedBufferedExporter

logger = logging.getLogger("DATAMIMIC")


class XMLExporter(UnifiedBufferedExporter):
    """
    Export generated data to XML saved on object storage.
    Supports chunking and handles data conversion to XML format.
    """

    def __init__(self, config: ExporterConfig, params: dict):
        """Initialize the XMLExporter. root_element/item_element default to 'list'/'item'."""
        self.root_element = params.get("root_element") or "list"
        self.item_element = params.get("item_element") or "item"
        self._flattened_buffer_files: set[Path] = set()
        super().__init__("xml", config)

    def get_file_extension(self) -> str:
        """Defines the file suffix based on the format."""
        return "xml"

    def _get_content_type(self) -> str:
        """Returns the MIME type for the data content."""
        return "application/xml"

    def _write_data_to_buffer(self, data: list[dict[str, object]], worker_id: int, chunk_idx: int) -> None:
        """
        Writes data to the current buffer file in XML format.

        Parameters:
            data (List[Dict[str, Any]]): List of data records to write.
        """
        try:
            # Convert list of dicts to XML string
            items_xml = ""
            for record in data:
                # Ensure all values are strings and handle attributes
                sanitized_record = self._sanitize_record(record)
                item_xml = xmltodict.unparse(
                    {self.item_element: sanitized_record},
                    attr_prefix="@",
                    cdata_key="#text",
                    full_document=False,
                )
                items_xml += item_xml + "\n"  # Add newline for readability

            buffer_file = self._get_buffer_file(worker_id, chunk_idx)

            if buffer_file is None:
                return
            else:
                # If buffer does not exist or is empty, start with the root element
                with self.buffer_io_path(buffer_file) as io_file:
                    if not io_file.exists() or io_file.stat().st_size == 0:
                        with io_file.open("w", encoding=self.encoding) as xmlfile:
                            xmlfile.write(f"{self._declaration()}<{self.root_element}>\n")
                    logger.debug(f"Created root element in buffer file: {buffer_file}")

                    # Append items to the root element
                    with io_file.open("a", encoding=self.encoding) as xmlfile:
                        xmlfile.write(items_xml)
                logger.debug(f"Wrote {len(data)} records to buffer file: {buffer_file}")

        except Exception as e:
            logger.error(f"Error writing data to buffer: {e}")
            raise ExporterError(f"Error writing data to buffer: {e}") from e

    @staticmethod
    def _sanitize_record(data: dict[str, object]) -> dict[str, object]:
        """
        Recursively sanitize the record by converting values to strings,
        handling attributes, and formatting datetime objects.

        Parameters:
            data (dict): The data record to sanitize.

        Returns:
            dict: Sanitized data with string values and attribute prefixes.
        """

        def sanitize_value(recursion_data: object) -> object:
            if isinstance(recursion_data, dict):
                sanitized: dict[str, object] = {}
                for rec_key, rec_value in recursion_data.items():
                    if rec_value is None:
                        # Set None values as empty strings
                        sanitized[rec_key] = ""
                    else:
                        sanitized[rec_key] = sanitize_value(rec_value)
                return sanitized
            elif isinstance(recursion_data, list):
                return [sanitize_value(item) for item in recursion_data]
            elif isinstance(recursion_data, datetime):
                return recursion_data.strftime("%Y-%m-%d")
            elif isinstance(recursion_data, float):
                return str(recursion_data)
            elif isinstance(recursion_data, bool):
                return str(recursion_data).lower()
            else:
                return str(recursion_data)

        return {key: sanitize_value(value) for key, value in data.items()}

    def _finalize_buffer_file(self, buffer_file: Path) -> None:
        """Finalizes the current buffer file by closing the root element."""
        try:
            with self.buffer_io_path(buffer_file) as io_file, io_file.open("r+", encoding=self.encoding) as xmlfile:
                # run to the endpoint to check last line, if last line is not close root add close root
                last_line = list(xmlfile)[-1]
                if last_line != f"</{self.root_element}>":
                    xmlfile.write(f"</{self.root_element}>")
            logger.debug(f"Finalized XML file: {buffer_file}")
        except Exception as e:
            #  logger.error/exception provide structured logs; remove duplicate stdout trace
            logger.error(f"Error finalizing buffer file: {e}")
            raise ExporterError(f"Error finalizing buffer file: {e}") from e

        is_single_item = self._is_single_item(buffer_file)
        # Special case when xml only have one item
        # remove <list> and <item>, leave only inside data
        if is_single_item:
            try:
                parser = etree.XMLParser(resolve_entities=False, no_network=True, recover=True)
                with self.buffer_io_path(buffer_file) as io_file, io_file.open("rb") as stream:
                    tree = etree.parse(stream, parser, base_url=str(buffer_file))
                root = tree.getroot()
                item = next(child for child in root if child.tag == self.item_element)
                item_content = etree.tostring(item[0], encoding="unicode")
            except Exception as e:
                logger.error(f"Error finalizing buffer file: {e}")
                raise ExporterError(f"Error finalizing buffer file: {e}") from e
            try:
                with self.buffer_io_path(buffer_file) as io_file, io_file.open("w", encoding=self.encoding) as xmlfile:
                    xmlfile.write(self._declaration() + item_content)
                self._flattened_buffer_files.add(buffer_file)
            except Exception as e:
                logger.error(f"Error finalizing buffer file: {e}")
                raise ExporterError(f"Error finalizing buffer file: {e}") from e

    def count_buffered_rows(self, worker_id: int) -> int:
        count = 0
        for buffer_file in self._buffer_glob(self._get_buffer_tmp_dir(worker_id), "*.xml"):
            parser = etree.XMLParser(resolve_entities=False, no_network=True)
            with self.buffer_io_path(buffer_file) as io_file, io_file.open("rb") as stream:
                root = etree.parse(stream, parser, base_url=str(buffer_file)).getroot()
            if buffer_file in self._flattened_buffer_files:
                count += 1
                continue
            count += sum(1 for child in root if child.tag == self.item_element)
        return count

    def _declaration(self) -> str:
        # XML without a declaration is read as UTF-8, so only a non-UTF-8 encoding must be declared.
        if codecs.lookup(self.encoding).name == codecs.lookup("utf-8").name:
            return ""
        return f'<?xml version="1.0" encoding="{self.encoding}"?>\n'

    def _is_single_item(self, buffer_file: Path) -> bool:
        """Check if the root contains one configured item with one child."""
        try:
            parser = etree.XMLParser(resolve_entities=False, no_network=True, recover=True)
            with self.buffer_io_path(buffer_file) as io_file, io_file.open("rb") as stream:
                tree = etree.parse(stream, parser, base_url=str(buffer_file))
            root = tree.getroot()

            items = [child for child in root if child.tag == self.item_element]
            is_single_item = len(items) == 1 and len(items[0]) == 1
            return is_single_item
        except etree.ParseError as e:
            logger.error(f"Error parsing XML file: {e}")
            raise ExporterError(f"Error parsing XML file: {e}") from e
        except Exception as e:
            logger.error(f"Unexpected error while processing XML file: {e}")
            raise ExporterError(f"Unexpected error while processing XML file: {e}") from e
