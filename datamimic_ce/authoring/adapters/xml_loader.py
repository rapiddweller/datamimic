# DATAMIMIC
# Copyright (c) 2023-2025 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License.
# See LICENSE file for the full text of the license.
# For questions and support, contact: info@rapiddweller.com

"""Descriptor loading for diagnostics through the shared secure XML boundary."""

from pathlib import Path

from lxml import etree

from datamimic_ce.authoring.domain.diagnostics import DiagnosticLocation
from datamimic_ce.authoring.domain.rule_catalog import RuleSeverity
from datamimic_ce.authoring.domain.xml_diagnostics import Diagnostic
from datamimic_ce.engine.dsl.parsers.input.xml import DTDForbiddenError, parse_xml_file, parse_xml_source

RULE_XML_LOAD = "DM001"


def load_source(xml: str, *, descriptor_path: str | None = None) -> tuple["etree._Element | None", Diagnostic | None]:
    """Parse inline descriptor XML. Returns (root, None) or (None, DM001 diagnostic)."""
    try:
        root = parse_xml_source(xml)
    except DTDForbiddenError as err:
        return None, _unsafe_xml_diagnostic(err, descriptor_path=descriptor_path)
    except etree.XMLSyntaxError as err:
        return None, _syntax_diagnostic(err, descriptor_path=descriptor_path)
    return root, None


def load_file(path: Path, *, descriptor_path: str | None = None) -> tuple["etree._Element | None", Diagnostic | None]:
    """Parse a descriptor file. Returns (root, None) or (None, DM001 diagnostic)."""
    try:
        root = parse_xml_file(path)
    except OSError as err:
        return None, Diagnostic(
            rule=RULE_XML_LOAD,
            severity=RuleSeverity.ERROR,
            message=f"Cannot read descriptor: {err}",
            fix_hint="Check that the path exists and is readable.",
            element="setup",
            path="/",
            location=DiagnosticLocation(file=descriptor_path, element="setup"),
        )
    except DTDForbiddenError as err:
        return None, _unsafe_xml_diagnostic(err, descriptor_path=descriptor_path)
    except etree.XMLSyntaxError as err:
        return None, _syntax_diagnostic(err, descriptor_path=descriptor_path)
    return root, None


def _unsafe_xml_diagnostic(err: DTDForbiddenError, *, descriptor_path: str | None = None) -> Diagnostic:
    return Diagnostic(
        rule=RULE_XML_LOAD,
        severity=RuleSeverity.ERROR,
        message=f"Unsafe XML is not allowed: {err}",
        fix_hint="Remove the DOCTYPE and use only the five predefined XML entities.",
        element="setup",
        path="/",
        location=DiagnosticLocation(file=descriptor_path, element="setup"),
    )


def _syntax_diagnostic(err: etree.XMLSyntaxError, *, descriptor_path: str | None = None) -> Diagnostic:
    line, column = err.position if err.position[0] is not None else (err.lineno, None)
    return Diagnostic(
        rule=RULE_XML_LOAD,
        severity=RuleSeverity.ERROR,
        message=f"XML is not well-formed: {err.msg}",
        fix_hint="Fix the XML syntax first — close every tag, quote every attribute value.",
        element="setup",
        path="/",
        line=line,
        location=DiagnosticLocation(file=descriptor_path, line=line, column=column, element="setup"),
    )
