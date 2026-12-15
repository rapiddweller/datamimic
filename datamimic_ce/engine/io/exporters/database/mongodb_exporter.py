# DATAMIMIC
# Copyright (c) 2023-2025 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License.
# See LICENSE file for the full text of the license.
# For questions and support, contact: info@rapiddweller.com
import copy

from datamimic_ce.engine.dsl.vocabulary.constants.attribute_constants import META_SELECTOR, META_TARGET_ENTITY
from datamimic_ce.engine.io.clients.mongodb_client import MongoDBClient
from datamimic_ce.engine.io.contracts import Exporter
from datamimic_ce.engine.io.exporters.core.product import PlainProduct, ProductInput, as_product


class MongoDBExporter(Exporter):
    def __init__(self, client: MongoDBClient):
        self._client = client

    @staticmethod
    def _routing(product: ProductInput[object]) -> tuple[list, dict]:
        """The write data and a collection-routing dict for it. The collection follows the same
        precedence as the RDBMS exporter — targetEntity -> type -> name — so a CRUD write that only
        carries the statement name (e.g. a plain ``target="db.update"`` iterate) still resolves its
        collection instead of demanding an explicit type/selector. A selector already resolves its
        OWN collection (MongoDBClient.update/upsert/delete parse it), so the name-based fallback is
        only injected when there is no selector - never override the filter's own target."""
        page = copy.deepcopy(as_product(product))
        routing = dict(page.metadata or {})
        if META_TARGET_ENTITY not in routing and META_SELECTOR not in routing:
            routing[META_TARGET_ENTITY] = page.target_entity
        return page.rows, routing

    def consume(self, product: ProductInput[object]) -> None:
        page = copy.deepcopy(as_product(product))
        collection = page.target_entity
        self._client.insert(collection, page.rows, False)

    def update(self, product: ProductInput[object]) -> int:
        """
        Update data into MongoDB database
        :return: The number of documents matched for an update.
        """
        data, routing = self._routing(product)
        return self._client.update(routing, data) if data else 0

    def upsert(self, product: ProductInput[object]) -> PlainProduct[object]:
        """
        Update MongoDB data with upsert {true}
        """
        page = as_product(product)
        data, routing = self._routing(page)
        return PlainProduct(page.name, self._client.upsert(selector_dict=routing, updated_data=data))

    def clear_target(self, product: ProductInput[object]) -> None:
        """Delete every document of the target collection (target="mongo.clear")."""
        _, routing = self._routing(product)
        self._client.clear_collection(routing[META_TARGET_ENTITY])

    def drop_target(self, product: ProductInput[object]) -> None:
        """Drop the target collection (target="mongo.drop")."""
        _, routing = self._routing(product)
        self._client.drop_collection(routing[META_TARGET_ENTITY])

    def delete(self, product: ProductInput[object]):
        """
        Delete data from MongoDB database
        """
        data, routing = self._routing(product)
        if data:
            self._client.delete(routing, data)
