"""Parsing for Java-style properties files used by DSL descriptors."""

from collections.abc import Iterable
from pathlib import Path

from datamimic_ce.engine.dsl.parsers.input.resource import read_resource_bytes, resource_reader_active

_PROPERTY_LINES: dict[str, tuple[str, ...]] = {}


def _read_property_lines(path: Path, encoding: str) -> tuple[str, ...]:
    if resource_reader_active():
        return tuple(read_resource_bytes(path).decode(encoding).splitlines(keepends=True))
    cache_key = str(path)
    if cache_key not in _PROPERTY_LINES:
        try:
            with path.open("r", encoding=encoding) as properties_file:
                _PROPERTY_LINES[cache_key] = tuple(properties_file)
        except FileNotFoundError as error:
            raise FileNotFoundError(
                f"Property file not found {str(path)}, please check the file path again. Error message: {error}"
            ) from error
    return _PROPERTY_LINES[cache_key]


def parse_properties(path: Path, encoding: str = "utf-8") -> dict[str, str]:
    return parse_property_lines(_read_property_lines(path, encoding))


def parse_property_lines(lines: Iterable[str]) -> dict[str, str]:
    properties: dict[str, str] = {}
    for raw_line in lines:
        line = raw_line.strip()
        if line and not line.startswith("#"):
            key, value = line.split("=", 1)
            properties[key.strip()] = value.strip()
    return properties
