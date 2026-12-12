# DATAMIMIC
# Copyright (c) 2023-2025 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License.
# See LICENSE file for the full text of the license.
# For questions and support, contact: info@rapiddweller.com

from unittest.mock import MagicMock

import pytest

from datamimic_ce.engine.dsl.vocabulary.constants.attribute_constants import (
    META_SELECTOR,
    META_TARGET_ENTITY,
    META_TYPE,
)
from datamimic_ce.engine.io.clients.mongodb_client import MongoDBClient
from datamimic_ce.engine.io.connection_config.mongodb_connection_config import MongoDBConnectionConfig
from datamimic_ce.engine.io.exporters.database.mongodb_exporter import MongoDBExporter


class TestMongoCrudRouting:
    """A mongo CRUD write resolves its collection targetEntity -> type -> name, like the RDBMS
    exporter — so a plain target='db.update' iterate (statement name only, no metadata) works."""

    def test_name_only_falls_back_to_name(self):
        data, routing = MongoDBExporter._routing(("db_order", [{"_id": 1}]))
        assert routing[META_TARGET_ENTITY] == "db_order"
        assert data == [{"_id": 1}]

    def test_type_metadata_wins_over_name(self):
        _, routing = MongoDBExporter._routing(("stmt_name", [], {META_TYPE: "orders"}))
        assert routing[META_TARGET_ENTITY] == "orders"

    def test_explicit_target_entity_preserved(self):
        _, routing = MongoDBExporter._routing(("n", [], {META_TARGET_ENTITY: "explicit"}))
        assert routing[META_TARGET_ENTITY] == "explicit"

    def test_selector_collection_is_not_overridden_by_statement_name(self):
        _, routing = MongoDBExporter._routing(("cleanup", [], {META_SELECTOR: "find: 'db_order', filter: {}"}))
        assert routing[META_SELECTOR] == "find: 'db_order', filter: {}"
        assert META_TARGET_ENTITY not in routing


@pytest.mark.parametrize(
    ("metadata", "update_delete", "upsert"),
    [
        ({}, "selected", "selected"),
        ({META_TYPE: "typed"}, "selected", "typed"),
        ({META_TYPE: "typed", META_TARGET_ENTITY: "explicit"}, "explicit", "explicit"),
    ],
)
def test_write_collection_precedence_and_upsert_filter(monkeypatch, metadata, update_delete, upsert):
    client = MongoDBClient(MongoDBConnectionConfig(host="localhost", port=27017, database="test"))
    connect = MagicMock()
    monkeypatch.setattr(client, "_create_connection", connect)
    db = connect.return_value.__enter__.return_value["test"]
    collections = {name: MagicMock() for name in {"selected", "typed", "explicit"}}
    db.__getitem__.side_effect = collections.__getitem__
    collections[update_delete].bulk_write.return_value.matched_count = 1
    exporter = MongoDBExporter(client)
    product = ("step", [{"_id": 7}], {**metadata, META_SELECTOR: "find: 'selected', filter: {region: 'EU'}"})

    assert exporter.update(product) == 1
    exporter.delete(product)
    collections[update_delete].delete_many.assert_called_once_with({"_id": {"$in": [7]}})
    exporter.upsert(product)
    collections[upsert].update_one.assert_called_once_with(
        {"_id": 7}, {"$set": {"region": "EU", "_id": 7}}, upsert=True
    )
