# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

"""IO product pages. Keep the two tuple shapes accepted by existing exporters."""

from typing import Generic, NamedTuple, TypeAlias, TypeVar

from datamimic_ce.engine.io.contracts import ExportMetadata
from datamimic_ce.engine.io.exporters.core.routing import resolve_target_entity_from_metadata

_Row = TypeVar("_Row")


class PlainProduct(NamedTuple, Generic[_Row]):
    name: str
    rows: list[_Row]

    @property
    def target_entity(self) -> str:
        return self.name

    @property
    def metadata(self) -> None:
        return None


class RoutedProduct(NamedTuple, Generic[_Row]):
    name: str
    rows: list[_Row]
    metadata: ExportMetadata

    @property
    def target_entity(self) -> str:
        return resolve_target_entity_from_metadata(self.name, self.metadata)


ExportProduct: TypeAlias = PlainProduct[_Row] | RoutedProduct[_Row]
ProductInput: TypeAlias = tuple[str, list[_Row]] | tuple[str, list[_Row], ExportMetadata | None]


def as_product(product: ProductInput[_Row]) -> ExportProduct[_Row]:
    """Normalize direct Python calls without copying rows or rewrapping a prepared page."""
    if isinstance(product, PlainProduct | RoutedProduct):
        page = product
    elif isinstance(product, tuple) and len(product) in (2, 3):
        name, rows = product[:2]
        metadata = product[2] if len(product) == 3 else None
        page = PlainProduct(name, rows) if metadata is None else RoutedProduct(name, rows, metadata)
    else:
        raise ValueError("Product must be a tuple of (name, data) or (name, data, extra)")
    if page.name is None or page.rows is None:
        raise ValueError("Product must contain non-None name and data")
    if page.metadata is not None and not isinstance(page.metadata, dict):
        raise ValueError("Extra data, if present, must be a dictionary")
    return page
