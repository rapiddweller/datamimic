# DATAMIMIC
# Copyright (c) 2023-2025 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License.
# See LICENSE file for the full text of the license.
# For questions and support, contact: info@rapiddweller.com

from __future__ import annotations

from typing import TYPE_CHECKING

from datamimic_ce.engine.io.contracts import ColumnKind, Exporter
from datamimic_ce.engine.io.exporters.core.product import ProductInput, as_product

if TYPE_CHECKING:
    from datamimic_ce.engine.io.clients.rdbms_client import RdbmsClient


class DatabaseExporter(Exporter):
    def __init__(self, client: RdbmsClient):
        self._client = client

    def consume(self, product: ProductInput[object]) -> None:
        page = as_product(product)
        if page.rows:
            self._client.insert(page.target_entity, page.rows)

    def ensure_table(
        self, entity: str, columns: tuple[tuple[str, ColumnKind], ...], primary_key: tuple[str, ...]
    ) -> None:
        """Create the createTable table when it is missing, or check that the existing one matches."""
        self._client.ensure_table(entity, columns, primary_key)

    def update(self, product: ProductInput[object]) -> int:
        """UPDATE rows by primary key (target="db.update"). Returns the matched-row count."""
        page = as_product(product)
        return self._client.update(page.target_entity, page.rows) if page.rows else 0

    def upsert(self, product: ProductInput[object]) -> None:
        """UPDATE by primary key, INSERT what matched nothing (target="db.upsert")."""
        page = as_product(product)
        if page.rows:
            self._client.upsert(page.target_entity, page.rows)

    def delete(self, product: ProductInput[object]) -> int:
        """DELETE rows by primary key (target="db.delete"). Returns the deleted-row count."""
        page = as_product(product)
        return self._client.delete(page.target_entity, page.rows) if page.rows else 0

    def clear_target(self, product: ProductInput[object]) -> None:
        """Remove every row of the target table (target="db.clear"); the product carries no rows."""
        page = as_product(product)
        self._client.clear_table(page.target_entity)
