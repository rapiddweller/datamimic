# DATAMIMIC
# Copyright (c) 2023-2025 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License.
# See LICENSE file for the full text of the license.
# For questions and support, contact: info@rapiddweller.com

import csv
import json
import logging
import zipfile
from collections.abc import Iterator
from contextlib import contextmanager
from io import BytesIO, StringIO
from pathlib import Path
from typing import TYPE_CHECKING, TypeAlias, TypeGuard
from xml.parsers.expat import ExpatError

import xmltodict
from lxml import etree

from datamimic_ce.engine.dsl.parsers.input.resource import (
    read_resource_bytes,
    resource_reader_active,
    resource_reader_scope,
)
from datamimic_ce.engine.dsl.parsers.input.xml import DTDForbiddenError, parse_xml_file
from datamimic_ce.engine.dsl.vocabulary.source_capabilities import SourceFileFormat
from datamimic_ce.engine.io.contracts import DBUNIT_ROOT
from datamimic_ce.engine.io.files.cache import FileContentStorage
from datamimic_ce.errors import IssueCode, invalid_source_error

if TYPE_CHECKING:
    from pandas import DataFrame

logger = logging.getLogger("DATAMIMIC")

JsonScalar: TypeAlias = bool | int | float | str | None
JsonValue: TypeAlias = JsonScalar | list["JsonValue"] | dict[str, "JsonValue"]


@contextmanager
def packaged_dataset_scope(path: Path, package_root: Path) -> Iterator[None]:
    """Only installed Domain data may use native reads inside a contained run."""
    root = package_root.resolve(strict=True)
    if not resource_reader_active() or not path.resolve().is_relative_to(root):
        yield
        return

    def read_packaged(requested: Path) -> bytes:
        resolved = requested.resolve(strict=True)
        if not resolved.is_relative_to(root):
            raise ValueError("packaged dataset resolves outside its installed root")
        return resolved.read_bytes()

    with resource_reader_scope(read_packaged):
        yield


def _is_csv_rows(value: object) -> TypeGuard[list[tuple[str, ...]]]:
    return isinstance(value, list) and all(
        isinstance(row, tuple) and all(isinstance(cell, str) for cell in row) for row in value
    )


def _is_string_lines(value: object) -> TypeGuard[list[str]]:
    return isinstance(value, list) and all(isinstance(line, str) for line in value)


def _is_json_value(value: object) -> TypeGuard[JsonValue]:
    if value is None or isinstance(value, str | int | float | bool):
        return True
    if isinstance(value, list):
        return all(_is_json_value(item) for item in value)
    if isinstance(value, dict):
        return all(isinstance(key, str) and _is_json_value(value[key]) for key in value)
    return False


def is_json_object(value: JsonValue) -> TypeGuard[dict[str, JsonValue]]:
    return isinstance(value, dict)


def is_json_records(value: JsonValue) -> TypeGuard[list[dict[str, JsonValue]]]:
    return isinstance(value, list) and all(is_json_object(row) for row in value)


class FileUtil:
    @staticmethod
    def read_dbunit_to_dict_list(path: Path, table: str) -> list[dict[str, str | None]]:
        """Read one table from a dbunit flat-XML dataset.

        Flat XML: every child of <dataset> is a row, the element name is the table, its attributes are
        the columns. A dataset holds many tables, so `table` selects one. Rows of one table may carry
        different columns ("ragged") - an absent attribute is a NULL, a present empty string is "". The
        result unifies the columns across the table (column sensing, like DbUnit >= 2.3): every row
        carries every column, an absent one filled with None. This gives faithful table semantics (a
        NULL cell, not a missing key) and lets a batch RDBMS insert see a uniform column set.

        Security: predefined XML character entities are decoded, while DTD declarations and
        custom entities are rejected by the shared runtime XML parser. External DTD references are
        retained for DbUnit compatibility but are never loaded or fetched.
        """
        try:
            root = parse_xml_file(path)
        except FileNotFoundError as error:
            raise invalid_source_error(code=IssueCode.SOURCE_FILE_NOT_FOUND, name=path.name) from error
        except DTDForbiddenError as error:
            raise invalid_source_error(
                code=IssueCode.SOURCE_INVALID_XML,
                name=path.name,
                guidance="DTD declarations with internal subsets and custom XML entities are not allowed.",
            ) from error
        except etree.XMLSyntaxError as error:
            raise invalid_source_error(code=IssueCode.SOURCE_INVALID_XML, name=path.name) from error
        # dbunit's root is <dataset>; anything else is not a dataset
        if root.tag != DBUNIT_ROOT:
            raise invalid_source_error(
                code=IssueCode.SOURCE_INVALID_XML, name=path.name, guidance="Use a <dataset> root for DbUnit data."
            )
        raw = [child.attrib for child in root if child.tag == table]
        if not raw:
            # Table names come from the descriptor and the file; the message names neither.
            raise invalid_source_error(
                code=IssueCode.SOURCE_INVALID_XML,
                name=path.name,
                guidance="The DbUnit dataset has no rows for the table that sourceEntity or name selects.",
            )
        # column sensing: union of columns in first-appearance order, absent -> None
        columns: dict[str, None] = {}
        for attrib in raw:
            columns.update(dict.fromkeys(attrib))
        return [{col: attrib.get(col) for col in columns} for attrib in raw]

    @staticmethod
    def parse_properties(path: Path, encoding: str = "utf-8") -> dict[str, str]:
        """
        Parse properties from file then save into a dict
        :param path:
        :param encoding:
        :return:
        """

        from datamimic_ce.engine.dsl.parsers.input.properties import parse_properties

        return parse_properties(path, encoding)

    @staticmethod
    def _read_raw_csv(file_path: Path, separator: str, encoding: str = "utf-8") -> list[tuple[str, ...]]:
        """
        Read raw csv data
        """
        try:
            rows = FileContentStorage.load_file_with_custom_func(
                str(file_path),
                lambda: [
                    tuple(row)
                    for row in csv.reader(
                        StringIO(read_resource_bytes(file_path).decode(encoding), newline=""), delimiter=separator
                    )
                ],
                variant=("csv", separator, encoding),
            )
            if not _is_csv_rows(rows):
                raise ValueError(f"Cached CSV data at '{file_path.name}' has an invalid shape")
            return rows
        except csv.Error as e:
            raise invalid_source_error(code=IssueCode.SOURCE_INVALID_CSV, name=file_path.name) from e
        except FileNotFoundError as e:
            raise invalid_source_error(code=IssueCode.SOURCE_FILE_NOT_FOUND, name=file_path.name) from e

    @staticmethod
    def read_csv_to_dict_list(file_path: Path, separator: str, encoding: str = "utf-8") -> list[dict[str, str]]:
        """
        Read data from csv and parse into list of dict
        """
        raw_data = FileUtil._read_raw_csv(file_path, separator, encoding)
        if not raw_data:
            return []  # an empty CSV is an empty source, not a crash
        # Column names never carry meaningful surrounding whitespace; a padded/aligned CSV
        # (e.g. migrated legacy entity CSVs: "ean_code     ,name    ,...") would otherwise produce
        # keys like "name    " that a script's field access ("this.name") cannot resolve.
        header = [col.strip() if isinstance(col, str) else col for col in raw_data[0]]
        processed_data = [dict(zip(header, row, strict=False)) for row in raw_data[1:]]
        return processed_data

    @staticmethod
    def read_xlsx_to_dict_list(file_path: Path, sheet_name: str | None = None) -> list[dict[str, object]]:
        """Read the first row of an .xlsx sheet as the header and each following row as a dict.

        Robust to real-world sheets: an empty sheet/file yields []; blank header cells are not turned
        into ``None``-keyed columns; a row shorter than the header pads missing cells with ``None`` and
        cells past the last header column are ignored. A file that is not a valid .xlsx raises a clear
        ValueError rather than a bare BadZipFile.
        """
        from openpyxl import load_workbook
        from openpyxl.utils.exceptions import InvalidFileException

        try:
            workbook = load_workbook(
                BytesIO(read_resource_bytes(file_path)) if resource_reader_active() else file_path,
                read_only=True,
                data_only=True,
            )
        except FileNotFoundError as e:
            raise invalid_source_error(code=IssueCode.SOURCE_FILE_NOT_FOUND, name=file_path.name) from e
        except (InvalidFileException, zipfile.BadZipFile, KeyError) as e:
            raise invalid_source_error(code=IssueCode.SOURCE_INVALID_XLSX, name=file_path.name) from e

        try:
            sheet = workbook[sheet_name] if sheet_name else workbook.active
        except KeyError as e:
            raise ValueError(f"XLSX file '{file_path.name}' has no sheet named '{sheet_name}'") from e
        if sheet is None:
            return []  # no sheet -> empty source

        rows = sheet.iter_rows(values_only=True)
        header = next(rows, None)
        if header is None:
            return []  # empty sheet is an empty source, not a crash
        # Real columns = non-blank header cells, keyed by their column position (skip blank headers so
        # openpyxl's rectangular row padding never produces a None-keyed column).
        columns = [(idx, str(name)) for idx, name in enumerate(header) if name is not None]
        return [{name: (row[idx] if idx < len(row) else None) for idx, name in columns} for row in rows]

    @staticmethod
    def _is_weight_header(row: tuple[str, ...]) -> bool:
        """A first row whose weight is a name, not a number, is a header. An empty weight is no name: a headerless file
        is the standard form, so that row is data and fails as an empty weight does on a later line (#448)."""
        if len(row) < 2:
            return False
        weight: str = row[1]
        return bool(weight.strip()) and not FileUtil._parses_as_float(weight)

    @staticmethod
    def _parses_as_float(value: str) -> bool:
        try:
            float(value)
            return True
        except (TypeError, ValueError):
            return False

    @staticmethod
    def parse_fixed_width_spec(spec: str) -> list[tuple[str, int, bool, str]]:
        """Parse a fixed-width column spec (legacy-DSL grammar): ``name[width]`` (left-aligned,
        space-padded) or ``name[width r pad]`` (right-aligned, e.g. ``price[8r0]`` = width 8,
        zero-padded). Returns ``(name, width, right_aligned, pad_char)`` per column, in order.
        """
        import re

        fields = []
        for token in spec.split(","):
            token = token.strip()
            match = re.fullmatch(r"(\w+)\[(\d+)(r)?(.)?\]", token)
            if not match:
                raise ValueError(f"Invalid fixed-width column spec token: '{token}' in '{spec}'")
            name, width, right_flag, pad = match.groups()
            right_aligned = right_flag is not None
            pad_char = pad if pad is not None else ("0" if right_aligned else " ")
            fields.append((name, int(width), right_aligned, pad_char))
        return fields

    @staticmethod
    def read_fixed_width_to_dict_list(
        file_path: Path, spec: str | None = None, encoding: str = "utf-8"
    ) -> list[dict[str, str]]:
        """Read a fixed-width-column file into a list of dicts.

        Self-describing by default (``spec=None``): the file's first line must be
        ``# name[13],name2[30],...`` (the column spec as a comment) so the reader needs only the
        path - the same convention ``FixedWidthExporter`` writes. Pass ``spec`` explicitly to read
        a file that doesn't carry that header line.
        """
        try:
            lines = FileContentStorage.load_file_with_custom_func(
                str(file_path),
                lambda: read_resource_bytes(file_path).decode(encoding).splitlines(),
                variant=("lines", encoding),
            )
        except FileNotFoundError as error:
            raise invalid_source_error(code=IssueCode.SOURCE_FILE_NOT_FOUND, name=file_path.name) from error
        if not _is_string_lines(lines):
            raise ValueError(f"Cached fixed-width data at '{file_path.name}' has an invalid shape")
        if not lines:
            return []  # an empty file is an empty source, not a crash

        if spec is not None:
            fields = FileUtil.parse_fixed_width_spec(spec)
            data_lines = lines
        else:
            header = lines[0]
            if not header.startswith("#"):
                raise invalid_source_error(
                    code=IssueCode.SOURCE_INVALID_FIXED_WIDTH,
                    name=file_path.name,
                    guidance="The first line must be a '# name[width],...' column spec.",
                )
            try:
                fields = FileUtil.parse_fixed_width_spec(header[1:])
            except ValueError as error:  # its message quotes the header text
                raise invalid_source_error(
                    code=IssueCode.SOURCE_INVALID_FIXED_WIDTH,
                    name=file_path.name,
                    guidance="Each column of the spec line must read name[width] or name[width r pad].",
                ) from error
            data_lines = lines[1:]

        result: list[dict[str, str]] = []
        for line in data_lines:
            row: dict[str, str] = {}
            offset = 0
            for name, width, right_aligned, pad_char in fields:
                raw = line[offset : offset + width]
                row[name] = raw.lstrip(pad_char) if right_aligned else raw.strip()
                offset += width
            result.append(row)
        return result

    @staticmethod
    def read_weight_csv(file_path: Path, separator: str = ",", encoding: str = "utf-8") -> "DataFrame":
        """
        Read a 2-column value|weight csv, header optional (ADR-029): see _is_weight_header.
        """
        import numpy as np
        import pandas as pd

        # Load file content from cache or file
        raw_data = FileUtil._read_raw_csv(file_path, separator, encoding)

        if raw_data and FileUtil._is_weight_header(raw_data[0]):
            raw_data = raw_data[1:]

        try:
            # Convert data to DataFrame, select only 2 columns (data and weight)
            df = pd.DataFrame(raw_data, columns=[0, 1])
            # Convert column 1 to float and replace NaN with 1
            df[1] = df[1].astype(float).fillna(1)
        except ValueError as error:  # an empty or non-number weight, or a line that the separator does not split
            raise invalid_source_error(
                code=IssueCode.SOURCE_INVALID_CSV,
                name=file_path.name,
                guidance="Give each line a value and a number as its weight, and check the separator.",
            ) from error
        # Replace NaN df in the first column with None to avoid nan
        df[0] = df[0].replace(to_replace=np.nan, value=None)
        # Calculate probability using count stat
        df[1] = df[1] / df[1].sum()

        return df

    @staticmethod
    def read_json(file_path: Path, encoding: str = "utf-8") -> JsonValue:
        """
        Read data from JSON
        """
        try:
            data = FileContentStorage.load_file_with_custom_func(
                str(file_path),
                lambda: json.loads(read_resource_bytes(file_path).decode(encoding)),
                variant=("json", encoding),
            )
            if not _is_json_value(data):
                raise invalid_source_error(
                    code=IssueCode.SOURCE_INVALID_JSON,
                    name=file_path.name,
                    guidance="The file holds a value outside the JSON data model.",
                )
            return data
        except json.JSONDecodeError as e:
            raise invalid_source_error(code=IssueCode.SOURCE_INVALID_JSON, name=file_path.name) from e
        except (UnicodeError, LookupError) as error:
            raise invalid_source_error(
                code=IssueCode.SOURCE_INVALID_JSON,
                name=file_path.name,
                guidance="Save the JSON source in the configured encoding (UTF-8 by default).",
            ) from error
        except FileNotFoundError as e:
            raise invalid_source_error(code=IssueCode.SOURCE_FILE_NOT_FOUND, name=file_path.name) from e

    @staticmethod
    def read_json_to_list(file_path: Path, encoding: str = "utf-8") -> list[JsonValue]:
        """
        Read data from JSON and parse into list of dict
        """
        json_data = FileUtil.read_json(file_path, encoding)
        if isinstance(json_data, list):
            return json_data
        else:
            raise invalid_source_error(
                code=IssueCode.SOURCE_JSON_ROOT_INVALID, name=file_path.name, guidance="Expected a JSON list."
            )

    @staticmethod
    def read_json_to_dict(file_path: Path, encoding: str = "utf-8") -> dict[str, JsonValue]:
        """
        Read data from JSON and parse into dict
        """
        json_data = FileUtil.read_json(file_path, encoding)
        if is_json_object(json_data):
            return json_data
        else:
            raise invalid_source_error(
                code=IssueCode.SOURCE_JSON_ROOT_INVALID, name=file_path.name, guidance="Expected a JSON dictionary."
            )

    @staticmethod
    def read_csv_to_dict_of_tuples_with_header(
        file_path: Path, delimiter: str = ",", encoding: str = "utf-8"
    ) -> tuple[dict[str, int], list[tuple[str, ...]]]:
        """
        Read CSV to header dict and data list
        :param delimiter: delimiter used in the CSV file
        :param file_path: path to the CSV file
        :param encoding: encoding of the CSV file
        :return: a tuple containing a dictionary of headers and a list of tuples with string datas
        """
        # Load raw data
        raw_data = FileUtil._read_raw_csv(file_path, delimiter, encoding)
        header = raw_data[0]
        data_rows = raw_data[1:]

        # Create header dict
        header_dict = {}
        for idx, column in enumerate(header):
            modified_column = column.replace("\ufeff", "")
            header_dict[modified_column] = idx

        # Return header dict and data rows
        return header_dict, data_rows

    @staticmethod
    def read_csv_to_list_of_tuples_without_header(
        file_path: Path, delimiter: str = ",", encoding: str = "utf-8"
    ) -> list[tuple[str, ...]]:
        """
        Read CSV without header to data list
        :param file_path: path to the CSV file
        :param delimiter: delimiter used in the CSV file
        :param encoding: encoding of the CSV file
        :return: a list of tuples containing the string data
        """
        return FileUtil._read_raw_csv(file_path, delimiter, encoding)

    @staticmethod
    def read_wgt_file(file_path: Path, delimiter: str = ",", encoding: str = "utf-8") -> tuple[list, list]:
        """
        Read wgt file having no header and 2 columns (wgt is 2nd column)
        :param file_path:
        :param delimiter:
        :param encoding: encoding of the CSV file
        :return: Tuple contain list of values and list of weights
        """
        values = []
        weights = []

        # Load raw data
        raw_data = FileUtil._read_raw_csv(file_path, delimiter, encoding)

        # Process data
        for row in raw_data:
            #  tolerate text values containing delimiters; use last column as weight
            if len(row) >= 2:
                try:
                    weights.append(float(row[-1]))
                except (TypeError, ValueError):
                    # Treat non-numeric weight as 1.0
                    weights.append(1.0)
                # Reconstruct value by joining all but the last column
                values.append((",".join(row[:-1])).strip())
            elif len(row) == 1:
                # Assume weight as 1 if missing
                weights.append(1.0)
                values.append(row[0])
            else:
                # Skip empty rows
                continue

        # Normalize weights
        weights_sum = sum(weights)
        weights = [weight / weights_sum for weight in weights]

        return values, weights

    @staticmethod
    def read_csv_having_weight_column(
        filepath: Path, weight_column_name: str, delimiter: str = ",", encoding: str = "utf-8"
    ) -> tuple[list[float], list[dict[str, str]]]:
        """
        Read CSV file having one weight column
        :param filepath:
        :param weight_column_name:
        :param delimiter:
        :param encoding:
        :return:
        """
        weights = []  # List to store weights
        data_without_weights = []  # List to store dictionaries of data without the specified weight column

        # Load raw data
        list_of_dict_data = FileUtil.read_csv_to_dict_list(filepath, delimiter, encoding)

        # Process data
        for row in list_of_dict_data:
            # Extract and remove the specified weight column from the row
            weight = row.pop(weight_column_name, None)
            if weight is not None:
                # Convert weight to the appropriate type (float, int) if necessary
                weights.append(float(weight))
                # Add the modified row (now without the weight) to the data_without_weights list
                data_without_weights.append(row)

        # Return the tuple of weights list and data_without_weights list
        return (weights, data_without_weights)

    @staticmethod
    def read_mutil_column_wgt_file(
        file_path: Path,
        weight_col_index: int = 1,
        delimiter: str = ",",
        encoding: str = "utf-8",
    ) -> tuple[list, list]:
        """
        Read wgt file having no header and mutil columns,
        if weight column missing or wrong index then weight value will be 1.0
        :param file_path:
        :param weight_col_index: index of weight column (default = 1)
        :param delimiter:
        :param encoding:
        :return: Tuple contain list of values and list of weights
        """
        weights = []  # List to store weights
        values = []  # List to store data

        # Load raw data
        raw_data = FileUtil._read_raw_csv(file_path, delimiter, encoding)

        for row in raw_data:
            # Skip the empty row
            if not row:
                continue
            # default weight 1.0 when weight column is missing or wrong index
            if weight_col_index < 0 or weight_col_index >= len(row):
                weights.append(1.0)
            else:
                weight = row[weight_col_index]
                weights.append(float(weight) if weight else 1.0)

            values.append(row)
        # Return the tuple of values list and weights list
        return values, weights


def weighted_csv_has_header(file_path: Path, separator: str) -> bool:
    """Return whether a weighted CSV starts with a non-numeric header row."""
    rows = FileUtil._read_raw_csv(file_path, separator, "utf-8")
    return bool(rows) and FileUtil._is_weight_header(rows[0])


def load_source_rows(
    file_path: Path, csv_separator: str, source_format: SourceFileFormat
) -> list[dict[str, str]] | list[dict[str, object]] | list[dict[str, JsonValue]] | list[dict[object, object]]:
    """Decode one supported source file into rows without applying a row window."""
    key = str(file_path)
    logger.debug(f"Load source {file_path.name} from file")
    if source_format in (SourceFileFormat.CSV, SourceFileFormat.WEIGHTED_ENTITY_CSV):
        return FileUtil.read_csv_to_dict_list(Path(key), csv_separator)
    elif source_format is SourceFileFormat.XLSX:
        return FileUtil.read_xlsx_to_dict_list(Path(key))
    elif source_format is SourceFileFormat.FIXED_WIDTH:
        return FileUtil.read_fixed_width_to_dict_list(Path(key))
    elif source_format is SourceFileFormat.JSON:
        json_data = FileUtil.read_json(Path(key))
        if is_json_records(json_data):
            return json_data
        elif is_json_object(json_data):
            return [json_data]
        else:
            raise invalid_source_error(code=IssueCode.SOURCE_JSON_ROOT_INVALID, name=file_path.name)
    elif source_format is SourceFileFormat.XML:
        try:
            document = FileContentStorage.load_file_with_custom_func(
                key,
                lambda: xmltodict.parse(read_resource_bytes(Path(key)), attr_prefix="@", cdata_key="#text"),
                variant=("xml",),
            )
        except FileNotFoundError as error:
            raise invalid_source_error(code=IssueCode.SOURCE_FILE_NOT_FOUND, name=file_path.name) from error
        except ExpatError as error:
            raise invalid_source_error(code=IssueCode.SOURCE_INVALID_XML, name=file_path.name) from error
        if not isinstance(document, dict):
            raise invalid_source_error(code=IssueCode.SOURCE_XML_ROOT_INVALID, name=file_path.name)
        # <list><item>...</item></list> is a row list; any other document is one row
        root = document.get("list")
        if not isinstance(root, dict) or root.get("item") is None:
            return [document]
        items = root["item"] if isinstance(root["item"], list) else [root["item"]]
        if not all(isinstance(item, dict) for item in items):
            raise invalid_source_error(
                code=IssueCode.SOURCE_INVALID_XML,
                name=file_path.name,
                guidance="Every <list><item> must have child elements to form a row; a text-only <item> is not a row.",
            )
        return items
    else:
        raise invalid_source_error(code=IssueCode.SOURCE_UNSUPPORTED_FILE_TYPE, name=file_path.name)
