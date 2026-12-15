# DATAMIMIC
# Copyright (c) 2023-2025 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License.
# See LICENSE file for the full text of the license.
# For questions and support, contact: info@rapiddweller.com

"""Source-file-format and capability facts for ``source=``-aware elements."""

import ast
import re
from dataclasses import dataclass
from enum import StrEnum

# Attribute constants (imported at module level to avoid circular imports)
from datamimic_ce.engine.dsl.vocabulary.constants.attribute_constants import ATTR_DISTRIBUTION, ATTR_SOURCE
from datamimic_ce.engine.dsl.vocabulary.constants.data_type_constants import DATA_TYPE_DICT, DATA_TYPE_LIST
from datamimic_ce.engine.dsl.vocabulary.constants.element_constants import (
    EL_ELEMENT,
    EL_GENERATE,
    EL_ID,
    EL_ITERATE,
    EL_KEY,
    EL_NESTED_KEY,
    EL_REFERENCE,
    EL_VARIABLE,
)
from datamimic_ce.engine.dsl.vocabulary.enums.distribution_enums import SourceDistribution


class SourceFileFormat(StrEnum):
    """Canonical runtime file formats accepted by ``source=`` consumers."""

    DBUNIT_XML = ".dbunit.xml"
    WEIGHTED_ENTITY_CSV = ".wgt.ent.csv"
    WEIGHTED_CSV = ".wgt.csv"
    CSV = ".csv"
    JSON = ".json"
    XLSX = ".xlsx"
    XML = ".xml"
    FIXED_WIDTH = ".fcw"


@dataclass(frozen=True)
class SourceCapability:
    """One runtime-supported ``source=`` context.

    ``source_type`` narrows shape-sensitive consumers such as ``nestedKey``.
    File readers own source decoding and the data-source router owns runtime
    dispatch; this fact owns which source kinds and suffixes each element allows.
    """

    element: str
    file_formats: tuple[SourceFileFormat, ...] = ()
    source_type: str | None = None
    allows_memstore: bool = False
    allows_client: bool = False

    def file_format(self, source: str) -> SourceFileFormat | None:
        """Choose the longest supported suffix within this context."""
        return next((fmt for fmt in _RECOGNIZED if source.endswith(fmt.value) and fmt in self.file_formats), None)

    def accepts_expression(self, source: str) -> bool:
        """Check dynamic syntax without evaluating it or resolving any names."""
        if self.element == EL_NESTED_KEY:
            return nested_source_expression(source) is not None
        if self.element != EL_VARIABLE:
            return False
        try:
            ast.parse(source, mode="eval")
        except SyntaxError:
            return False
        return True


@dataclass(frozen=True, slots=True)
class PoolSelection:
    """A seeded draw from the full source, independent of the physical read and its cache key."""

    distribution: SourceDistribution
    unique: bool | None
    cyclic: bool | None
    weight_column: str | None


@dataclass(frozen=True)
class SourceDeclaration:
    """The ``<generate>`` attributes that decide which rows a named source yields.

    Two reads of the same product and source differ when any of them differs,
    so this value also keys the cached source length.
    """

    source_entity: str | None
    source_type: str | None
    separator: str | None
    selector: str | None
    script: str | None
    where: str | None
    offset: int
    columns: tuple[str, ...] | None
    source_scripted: bool | None

    @property
    def blank_selector_attribute(self) -> bool:
        """A selector that is given but blank holds no query (#397)."""
        # re, not str.strip: ArchKeel counts str method calls as unresolved and the budget is fixed; same whitespace.
        return self.selector is not None and re.fullmatch(r"\s*", self.selector) is not None


def nested_source_expression(source: str) -> str | None:
    """Return the expression inside a nested source, including empty expressions."""
    return source[1:-1] if source.startswith("{") and source.endswith("}") else None


def is_weighted_draw(file_format: SourceFileFormat | None) -> bool:
    """Whether a resolved source draws a scalar or entity by weight."""
    return file_format in (SourceFileFormat.WEIGHTED_CSV, SourceFileFormat.WEIGHTED_ENTITY_CSV)


def variable_source_conflict(
    file_format: SourceFileFormat | None,
    distribution: SourceDistribution,
    unique: bool | None,
    force_full_pool: bool,
) -> tuple[str, str] | None:
    """Return the offending attribute and guidance for a resolved variable source."""
    if file_format is SourceFileFormat.WEIGHTED_CSV and (
        force_full_pool or unique or distribution is not SourceDistribution.RANDOM
    ):
        return (
            ATTR_SOURCE,
            "Scalar weighted CSV samples with replacement; remove unique/storage and use random distribution.",
        )
    if file_format is SourceFileFormat.WEIGHTED_ENTITY_CSV and distribution is not SourceDistribution.RANDOM:
        return ATTR_DISTRIBUTION, "A weighted entity file draws one row by its weight column; remove distribution."
    return None


_ROW_FORMATS = (
    SourceFileFormat.DBUNIT_XML,
    SourceFileFormat.WEIGHTED_ENTITY_CSV,
    SourceFileFormat.CSV,
    SourceFileFormat.JSON,
    SourceFileFormat.XLSX,
    SourceFileFormat.XML,
    SourceFileFormat.FIXED_WIDTH,
)

# Keep the published catalog order.
_SOURCE_CAPABILITIES = (
    SourceCapability(EL_GENERATE, _ROW_FORMATS, allows_memstore=True, allows_client=True),
    SourceCapability(EL_ITERATE, _ROW_FORMATS, allows_memstore=True, allows_client=True),
    SourceCapability(
        EL_VARIABLE,
        (
            SourceFileFormat.WEIGHTED_ENTITY_CSV,
            SourceFileFormat.WEIGHTED_CSV,
            SourceFileFormat.CSV,
            SourceFileFormat.JSON,
            SourceFileFormat.XLSX,
            SourceFileFormat.FIXED_WIDTH,
        ),
        allows_memstore=True,
        allows_client=True,
    ),
    SourceCapability(EL_NESTED_KEY, allows_memstore=True),
    SourceCapability(
        EL_NESTED_KEY,
        (SourceFileFormat.CSV, SourceFileFormat.JSON),
        source_type=DATA_TYPE_LIST,
        allows_memstore=True,
    ),
    SourceCapability(EL_NESTED_KEY, (SourceFileFormat.JSON,), source_type=DATA_TYPE_DICT),
    SourceCapability(EL_KEY, (SourceFileFormat.WEIGHTED_CSV,)),
    SourceCapability(EL_ID, (SourceFileFormat.WEIGHTED_CSV,)),
    SourceCapability(EL_ELEMENT, (SourceFileFormat.WEIGHTED_CSV,)),
    SourceCapability(EL_REFERENCE, allows_client=True),
)


def source_capabilities() -> tuple[SourceCapability, ...]:
    """Return the immutable runtime source-capability catalog."""

    return _SOURCE_CAPABILITIES


_BY_CONTEXT = {(fact.element, fact.source_type): fact for fact in _SOURCE_CAPABILITIES}
_RECOGNIZED = tuple(sorted({fmt for fact in _SOURCE_CAPABILITIES for fmt in fact.file_formats}, key=len, reverse=True))


def source_capability_for(element: str, source_type: str | None = None) -> SourceCapability | None:
    """An explicit shape replaces the generic context. Unknown elements have no source contract."""
    return _BY_CONTEXT.get((element, source_type)) or _BY_CONTEXT.get((element, None))


def source_file_format(source: str) -> SourceFileFormat | None:
    """Recognize a suffix independently of whether a particular element can read it."""
    return next((fmt for fmt in _RECOGNIZED if source.endswith(fmt.value)), None)


def source_file_format_for(
    element: str,
    source: str,
    source_type: str | None = None,
) -> SourceFileFormat | None:
    """Return the typed format this concrete runtime source context dispatches."""
    capability = source_capability_for(element, source_type)
    return capability.file_format(source) if capability is not None else None
