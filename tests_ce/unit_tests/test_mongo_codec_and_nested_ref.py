# DATAMIMIC
# Copyright (c) 2023-2025 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License.
# See LICENSE file for the full text of the license.
# For questions and support, contact: info@rapiddweller.com

from decimal import Decimal
from unittest.mock import MagicMock

import pytest
from bson.decimal128 import Decimal128

from datamimic_ce.engine.io.clients.mongodb_client import MongoDBClient
from datamimic_ce.engine.io.connection_config.mongodb_connection_config import MongoDBConnectionConfig


class TestMongoDecimalCodec:
    """decimal.Decimal round-trips through mongo as the native Decimal128 (not a lossy float)."""

    def test_encode_decimal_to_decimal128(self):
        out = MongoDBClient._to_bson({"price": Decimal("60.09"), "qty": 3})
        assert isinstance(out["price"], Decimal128)
        assert out["price"].to_decimal() == Decimal("60.09")
        assert out["qty"] == 3  # non-decimal untouched

    def test_encode_is_recursive(self):
        out = MongoDBClient._to_bson({"a": [{"b": Decimal("1.5")}], "c": {"d": Decimal("2.0")}})
        assert isinstance(out["a"][0]["b"], Decimal128)
        assert isinstance(out["c"]["d"], Decimal128)

    def test_decode_decimal128_to_decimal(self):
        out = MongoDBClient._from_bson({"price": Decimal128("60.09"), "name": "x"})
        assert out["price"] == Decimal("60.09")
        assert isinstance(out["price"], Decimal)
        assert out["name"] == "x"

    def test_roundtrip_supports_arithmetic(self):
        # the shop demo does product.price * qty on a value read back from mongo
        stored = MongoDBClient._to_bson({"price": Decimal("2.50")})
        read = MongoDBClient._from_bson(stored)
        assert read["price"] * 4 == Decimal("10.00")


class TestMongoNestedReferencePath:
    """A dotted reference sourceKey descends into nested documents; lists unwind."""

    _DOC = {
        "id": 1000,
        "db_customer": [{"id": 1000, "db_address": [{"id": 7, "city": "Amory"}]}],
    }

    def test_plain_field(self):
        assert list(MongoDBClient._values_at_path(self._DOC, ["id"])) == [1000]

    def test_nested_single_level(self):
        assert list(MongoDBClient._values_at_path(self._DOC, ["db_customer", "id"])) == [1000]

    def test_nested_two_levels(self):
        assert list(MongoDBClient._values_at_path(self._DOC, ["db_customer", "db_address", "id"])) == [7]

    def test_list_unwinds_one_value_each(self):
        doc = {"a": [{"b": 1}, {"b": 2}, {"c": 3}]}
        assert list(MongoDBClient._values_at_path(doc, ["a", "b"])) == [1, 2]

    def test_missing_path_yields_nothing(self):
        assert list(MongoDBClient._values_at_path(self._DOC, ["nope", "id"])) == []


class TestMongoShellToJson:
    """Migrated legacy mongo selectors use shell syntax (bareword keys, $-operators, single quotes)."""

    def test_find_with_bareword_projection(self):
        import json

        q = "find: 'db_product', filter: {}, projection: {_id: 0, ean_code: 1, price: 1}"
        r = json.loads(MongoDBClient._shell_to_json(q))
        assert r["find"] == "db_product"
        assert r["projection"] == {"_id": 0, "ean_code": 1, "price": 1}

    def test_aggregate_pipeline_with_unquoted_project_and_trailing_cursor(self):
        import json

        q = (
            "'aggregate': 'db_order_item', pipeline: ["
            "{'$match': {'order_id': {'$eq': 1000}}}, "
            "{'$group': {'_id': 1000, 'sum': {'$sum': '$total_price'}}}, "
            "{$project: {_id: 0, sum: 1}}], cursor: {} "
        )
        r = json.loads(MongoDBClient._shell_to_json(q))
        assert r["aggregate"] == "db_order_item"
        assert len(r["pipeline"]) == 3
        assert r["pipeline"][2] == {"$project": {"_id": 0, "sum": 1}}
        # a field-reference value keeps its $ and is not mangled into a key
        assert r["pipeline"][1]["$group"]["sum"]["$sum"] == "$total_price"

    def test_already_quoted_keys_untouched(self):
        import json

        r = json.loads(MongoDBClient._shell_to_json("find: 'c', filter: {'x': 1}, projection: {'y': 1}"))
        assert r["filter"] == {"x": 1} and r["projection"] == {"y": 1}


class TestMongoReferenceSortKey:
    """Reference row order must stay numeric, not lexicographic ("10" before "2")."""

    def test_multi_digit_ints_sort_numerically(self):
        rows = [(10,), (2,), (1,), (11,), (3,)]
        assert sorted(rows, key=lambda row: tuple(MongoDBClient._sort_key(v) for v in row)) == [
            (1,),
            (2,),
            (3,),
            (10,),
            (11,),
        ]

    def test_none_sorts_last(self):
        rows = [(5,), (None,), (1,)]
        assert sorted(rows, key=lambda row: tuple(MongoDBClient._sort_key(v) for v in row)) == [(1,), (5,), (None,)]


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("find: 'c', filter: {}, projection: {x: 1}", ({}, {"x": 1})),
        ("""'find': 'c', "filter": {label: 'a, b: c'}""", ({"label": "a, b: c"}, None)),
        (
            """"find": "c", filter: {label: "O'Reilly, x: y"}, projection: ["label"]""",
            ({"label": "O'Reilly, x: y"}, ["label"]),
        ),
        (r"""find: 'c', filter: {label: 'O\'Reilly says "yes"'}""", ({"label": 'O\'Reilly says "yes"'}, None)),
        (r"""find: "c", filter: {label: "a \"quote\", filter: {}"}""", ({"label": 'a "quote", filter: {}'}, None)),
    ],
)
def test_shell_find_preserves_quoted_values_and_projection(monkeypatch, query, expected):
    client = MongoDBClient(MongoDBConnectionConfig(host="localhost", port=27017, database="test", read_only=True))
    connect = MagicMock()
    monkeypatch.setattr(client, "_create_connection", connect)
    client.get(query)
    connect.return_value.__enter__.return_value["test"]["c"].find.assert_called_once_with(*expected)


def test_aggregate_uses_only_top_level_command_fields(monkeypatch):
    client = MongoDBClient(MongoDBConnectionConfig(host="localhost", port=27017, database="test", read_only=True))
    connect = MagicMock()
    monkeypatch.setattr(client, "_create_connection", connect)
    client.get("'aggregate': 'c', pipeline: [{$match: {find: 1, filter: 2}}, {$sort: {x: -1}}], cursor: {}")
    connect.return_value.__enter__.return_value["test"]["c"].aggregate.assert_called_once_with(
        [{"$match": {"find": 1, "filter": 2}}, {"$sort": {"x": -1}}]
    )
