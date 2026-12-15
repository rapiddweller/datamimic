"""Shared hardened XML loading for runtime and authoring boundaries."""

from __future__ import annotations

import re
from pathlib import Path
from typing import TypeAlias

from lxml import etree

from datamimic_ce.engine.dsl.parsers.input.resource import read_resource_bytes

XmlElement: TypeAlias = etree._Element


def xml_tag(element: XmlElement) -> str:
    tag = element.tag
    if not isinstance(tag, str):
        raise ValueError(f"XML element tag must be text, got {type(tag).__name__}")
    return tag


class DTDForbiddenError(ValueError):
    """Raised before an internal DTD subset can resolve custom entities."""


def _parser(
    *, unicode_source: bool = False, preserve_comments: bool = False, preserve_pis: bool = False
) -> etree.XMLParser:
    return etree.XMLParser(
        load_dtd=False,
        no_network=True,
        recover=False,
        remove_comments=not preserve_comments,
        remove_pis=not preserve_pis,
        encoding="utf-8" if unicode_source else None,
        resolve_entities=False,
        huge_tree=False,
    )


def _preflight_text(source: bytes) -> str:
    """Decode enough XML syntax to recognize a DTD before libxml sees entities."""

    if source.startswith((b"\x00\x00\xfe\xff", b"\xff\xfe\x00\x00")):
        encoding = "utf-32"
    elif source.startswith((b"\xfe\xff", b"\xff\xfe")):
        encoding = "utf-16"
    elif source.startswith(b"\xef\xbb\xbf"):
        encoding = "utf-8-sig"
    elif source.startswith(b"\x00\x00\x00<"):
        encoding = "utf-32-be"
    elif source.startswith(b"<\x00\x00\x00"):
        encoding = "utf-32-le"
    elif source.startswith(b"\x00<"):
        encoding = "utf-16-be"
    elif source.startswith(b"<\x00"):
        encoding = "utf-16-le"
    else:
        # XML declarations for ASCII-compatible encodings keep markup bytes ASCII.
        # Ignoring non-ASCII decode errors is safe because only markup is inspected.
        encoding = "utf-8"
    return source.decode(encoding, errors="ignore")


def _doctype_has_internal_subset(text: str, start: int) -> bool:
    """Return whether a DOCTYPE declaration contains an unquoted ``[``."""

    # An unterminated quote consumes the rest of the declaration.
    for token in re.finditer(r"""'[^']*(?:'|\Z)|"[^"]*(?:"|\Z)|(?P<subset>\[)|(>)""", text[start:]):
        if token.lastindex is not None:
            return token["subset"] is not None
    return False


def _reject_unsafe_doctype_before_parse(source: bytes) -> None:
    text = _preflight_text(source)
    # Avoid rejecting harmless documentation strings while remaining conservative
    # about any real markup declaration before entity expansion can occur.
    without_comments = re.sub(r"<!--.*?-->", "", text, flags=re.DOTALL)
    without_cdata = re.sub(r"<!\[CDATA\[.*?\]\]>", "", without_comments, flags=re.DOTALL)
    normalized = without_cdata.upper()
    doctype_start = normalized.find("<!DOCTYPE")
    if doctype_start >= 0 and _doctype_has_internal_subset(without_cdata, doctype_start):
        raise DTDForbiddenError("DTD declarations with internal subsets and custom XML entities are not allowed")


def parse_xml_source(
    xml: str | bytes, *, preserve_comments: bool = False, preserve_pis: bool = False
) -> etree._Element:
    """Parse XML without internal DTD subsets, entity expansion, or network access.

    External DTD references remain compatible with DbUnit fixtures, but are never
    loaded or fetched by the parser. Unicode input is already decoded; only bytes
    use their XML encoding declaration.
    """

    return _parse(xml, preserve_comments=preserve_comments, preserve_pis=preserve_pis, base_url=None)


def parse_xml_file(path: Path) -> etree._Element:
    """Parse one XML file through the same policy used for inline authoring XML."""

    return _parse(read_resource_bytes(path), preserve_comments=False, preserve_pis=False, base_url=str(path))


def _parse(xml: str | bytes, *, preserve_comments: bool, preserve_pis: bool, base_url: str | None) -> XmlElement:
    source = xml.encode("utf-8") if isinstance(xml, str) else xml
    _reject_unsafe_doctype_before_parse(source)
    return etree.fromstring(
        source,
        parser=_parser(
            unicode_source=isinstance(xml, str), preserve_comments=preserve_comments, preserve_pis=preserve_pis
        ),
        base_url=base_url,
    )


__all__ = ["DTDForbiddenError", "parse_xml_file", "parse_xml_source"]
