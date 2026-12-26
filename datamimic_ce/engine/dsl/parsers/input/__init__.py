# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

"""Public input operations shared by DSL, Authoring, Runtime and IO."""

from .properties import parse_properties, parse_property_lines
from .resource import ResourceReader, read_resource_bytes, resource_reader_active, resource_reader_scope
from .xml import DTDForbiddenError, XmlElement, parse_xml_file, parse_xml_source, xml_tag

__all__ = [
    "DTDForbiddenError",
    "ResourceReader",
    "XmlElement",
    "parse_properties",
    "parse_property_lines",
    "parse_xml_file",
    "parse_xml_source",
    "read_resource_bytes",
    "resource_reader_active",
    "resource_reader_scope",
    "xml_tag",
]
