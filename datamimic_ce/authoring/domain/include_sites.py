# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

"""Lexical include sites shared by static inspection and bounded project reads."""

import re
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import PurePosixPath

from lxml import etree

from datamimic_ce.engine.dsl.vocabulary.constants.element_constants import EL_INCLUDE

# The suffix of a descriptor or step file.
XML_SUFFIX = ".xml"
PROPERTY_SUFFIX = ".properties"
_INTERPOLATION_START = "{"
_NON_LITERAL_MARKS = frozenset((_INTERPOLATION_START, "\\", ":"))
_PATH_COMPONENT = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}$")


def portable_file(path: PurePosixPath) -> bool:
    """Static reads and file endpoints accept the same portable relative names."""
    return not path.is_absolute() and bool(path.suffix) and all(_PATH_COMPONENT.fullmatch(part) for part in path.parts)


@dataclass(frozen=True, slots=True)
class IncludeSite:
    node: etree._Element
    uri: str

    @property
    def has_static_uri(self) -> bool:
        """Missing-file lint also checks absolute and platform-specific paths."""
        return bool(self.uri) and _INTERPOLATION_START not in self.uri

    @property
    def has_literal_spelling(self) -> bool:
        return bool(self.uri) and _NON_LITERAL_MARKS.isdisjoint(self.uri)

    @property
    def literal_path(self) -> PurePosixPath | None:
        """A relative spelling. Only the workspace reader can establish containment."""
        if not self.has_literal_spelling:
            return None
        path = PurePosixPath(self.uri)
        return None if path.is_absolute() else path

    @property
    def xml_path(self) -> PurePosixPath | None:
        """Execution recognizes a literal lower-case XML suffix."""
        path = self.literal_path
        return path if path is not None and path.suffix == XML_SUFFIX else None

    @property
    def inspection_path(self) -> PurePosixPath | None:
        """Inspection follows only portable XML names, even inside a product."""
        path = self.literal_path
        if path is None or path.suffix.lower() != XML_SUFFIX:
            return None
        return path if portable_file(path) else None


def include_sites(root: etree._Element) -> Iterator[IncludeSite]:
    """Visit each XML site in source order. Two sites can name the same file."""
    for node in root.iter(EL_INCLUDE):
        yield IncludeSite(node, node.get("uri", ""))
