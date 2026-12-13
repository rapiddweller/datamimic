# DATAMIMIC
# Copyright (c) 2023-2025 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License.
# See LICENSE file for the full text of the license.
# For questions and support, contact: info@rapiddweller.com

from dataclasses import replace
from pathlib import Path
from typing import Literal

from lxml import etree

from datamimic_ce.engine.dsl.parsers import registry  # noqa: F401  # package composition
from datamimic_ce.engine.dsl.parsers.base.client_config import ConnectionProfileLoader
from datamimic_ce.engine.dsl.parsers.input.xml import DTDForbiddenError, parse_xml_file, parse_xml_source
from datamimic_ce.engine.dsl.parsers.setup.setup_parser import SetupParser
from datamimic_ce.engine.dsl.statements.setup.setup_statement import SetupStatement
from datamimic_ce.errors import (
    DescriptorLocation,
    IssueCode,
    ParserValidationError,
    UserErrorBase,
    get_descriptor_name,
    parser_validation_error,
)


class DescriptorParser:
    """Compile a descriptor from a file, source text or an already validated XML tree."""

    @staticmethod
    def parse_root(
        root: etree._Element,
        descriptor_dir: Path,
        properties: dict[str, str] | dict[str, object] | None,
        runtime_environment: Literal["development", "production"],
        *,
        profile_loader: ConnectionProfileLoader,
        logical_descriptor_path: str | None = None,
    ) -> SetupStatement:
        """Compile a tree from the DSL XML reader in this invocation's property and profile scope."""
        try:
            return SetupParser(root, properties, runtime_environment).parse(
                descriptor_dir, profile_loader=profile_loader
            )
        except UserErrorBase as error:
            if logical_descriptor_path is not None:
                location = error.location or DescriptorLocation(element_tag="setup")
                error.location = replace(location, descriptor_path=logical_descriptor_path)
            raise

    @staticmethod
    def parse(
        descriptor_file_path: Path,
        properties: dict[str, str] | dict[str, object] | None,
        runtime_environment: Literal["development", "production"],
        *,
        profile_loader: ConnectionProfileLoader,
    ) -> SetupStatement:
        try:
            root = parse_xml_file(descriptor_file_path)
        except FileNotFoundError as error:
            raise parser_validation_error(
                code=IssueCode.PARSER_DESCRIPTOR_NOT_FOUND,
                name=descriptor_file_path.name,
                location=DescriptorLocation("setup", descriptor_path=descriptor_file_path.name),
            ) from error
        except (etree.XMLSyntaxError, DTDForbiddenError) as error:
            raise _invalid_xml(error, get_descriptor_name() or descriptor_file_path.name) from error

        return DescriptorParser.parse_root(
            root, descriptor_file_path.parent, properties, runtime_environment, profile_loader=profile_loader
        )

    @staticmethod
    def read_xml(xml: str, *, logical_descriptor_path: str) -> etree._Element:
        """Read a descriptor tree for preflight without resolving properties or loading profiles."""
        try:
            return parse_xml_source(xml)
        except (etree.XMLSyntaxError, DTDForbiddenError) as error:
            raise _invalid_xml(error, logical_descriptor_path) from error

    @staticmethod
    def parse_xml(
        xml: str,
        descriptor_file_path: Path,
        properties: dict[str, str] | dict[str, object] | None,
        runtime_environment: Literal["development", "production"],
        *,
        profile_loader: ConnectionProfileLoader,
        logical_descriptor_path: str | None = None,
    ) -> SetupStatement:
        """Parse in-memory XML with the same descriptor-relative resource identity."""
        name = logical_descriptor_path or descriptor_file_path.name
        return DescriptorParser.parse_root(
            DescriptorParser.read_xml(xml, logical_descriptor_path=name),
            descriptor_file_path.parent,
            properties,
            runtime_environment,
            profile_loader=profile_loader,
            logical_descriptor_path=name,
        )


def _invalid_xml(error: etree.XMLSyntaxError | DTDForbiddenError, name: str) -> ParserValidationError:
    line, column = error.position if isinstance(error, etree.XMLSyntaxError) else (None, None)
    return parser_validation_error(
        code=IssueCode.PARSER_DESCRIPTOR_INVALID_XML,
        reason="syntax error" if line is not None else "forbidden DTD declaration",
        location=DescriptorLocation("setup", descriptor_path=name, line=line, column=column),
    )
