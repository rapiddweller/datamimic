# DATAMIMIC
# Copyright (c) 2023-2025 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License.
# See LICENSE file for the full text of the license.
# For questions and support, contact: info@rapiddweller.com

from datamimic_ce.engine.io.contracts import Exporter, MemstoreRow, RandomRowsByColumnsClient
from datamimic_ce.errors import MissingMemstoreProductError, missing_memstore_product_error


class Memstore(Exporter):
    # TODO: consider to use redis for caching memstore data instead using python dict
    """
    Store temporary generated data in memory
    """

    def __init__(self, memstore_id: str | None = None):
        # Existing callers may supply a name. The Runtime registry owns store identities.
        self._storage: dict = {}

    def get_all_data_by_type(self, product_type: str) -> list[MemstoreRow]:
        """Return the live row list for the product, which a write or reconciliation may replace."""
        return self.get_data_by_type(product_type)

    def get_data_by_type(self, product_type: str | None) -> list[MemstoreRow]:
        """Return the live raw row list for the product; a missing product fails like a read."""
        try:
            return self._storage[product_type]
        except KeyError as e:
            raise missing_memstore_product_error(product_type) from e

    def get_data_len_by_type(self, entity_name: str | None) -> int:
        """Row count of one entity. An entity that no product wrote fails like a read (#422): zero rows would hide a
        misrouted write. A product that wrote no rows still counts 0."""
        return len(self.get_data_by_type(entity_name))

    def consume(self, product: tuple) -> None:
        """
        Write data into memstore
        :param product:
        :return:
        """
        name = product[0]
        data = product[1]
        self._storage[name] = self._storage.get(name, []) + data

    def sumEntityColumn(self, product_type: str, column: str) -> int | float:
        """Sum a numeric column across all rows of one type (migration parity). Values are coerced via
        float() - memstore rows sourced from CSV carry strings, not numbers. Non-numeric cells (a CSV
        may carry stray values, e.g. a placeholder) are skipped, not fatal, matching the legacy
        lenient aggregation."""
        total = 0.0
        for row in self._storage.get(product_type, []):
            try:
                total += float(row[column])
            except (TypeError, ValueError):
                continue  # skip a non-numeric cell instead of aborting the whole sum
        return int(total) if total.is_integer() else total

    def entityCount(self, product_type: str) -> int:
        """Row count for scripts (legacy camelCase naming)."""
        return self.get_data_len_by_type(product_type)

    def removeNotExistingIds(
        self, product_type: str, id_col: str, ref_type: str, client: RandomRowsByColumnsClient
    ) -> None:
        """Keep only the rows of `product_type` whose `id_col` value exists in `ref_type` as read
        from an RDBMS `client` (migration parity: an inner-join filter). Replaces the outer stored list;
        surviving row objects are retained.
        No return value, matching the legacy imperative "remove" semantics. Both sides of
        the id comparison are string-coerced: `client`'s column is DB-typed (e.g. int), memstore
        rows sourced from CSV carry strings for the same logical id."""
        existing = {str(row[0]) for row in client.get_random_rows_by_columns(ref_type, [id_col])}
        self._storage[product_type] = [r for r in self._storage.get(product_type, []) if str(r.get(id_col)) in existing]


def create_memstore() -> Memstore:
    """Create the native store used by source reads, exports and descriptor scripts."""
    return Memstore()


def read_memstore_rows(store: Memstore | None, entity: str) -> list[MemstoreRow] | None:
    """Inspect an existing store, including declared targets that received no rows."""
    if store is None:
        return None
    try:
        return store.get_all_data_by_type(entity)
    except MissingMemstoreProductError:
        return []
