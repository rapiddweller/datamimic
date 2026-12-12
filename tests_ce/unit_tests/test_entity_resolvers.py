"""Unit tests for the entity resolvers and the MongoDB collection dispatch.

These cover the new sourceEntity/targetEntity logic WITHOUT a live MongoDB: the resolvers are pure,
and the Mongo client derives the collection before it connects (empty data returns early), so the
targetEntity/selector/type/missing branches are exercised with no server.
"""

import pytest

from datamimic_ce.engine.dsl.api import parse_consumer, resolve_target_entity
from datamimic_ce.engine.dsl.vocabulary.product_identity import resolve_source_entity
from datamimic_ce.engine.io.clients.mongodb_client import MongoDBClient
from datamimic_ce.engine.io.connection_config.mongodb_connection_config import MongoDBConnectionConfig
from datamimic_ce.engine.io.data_sources.boundary.entities import resolve_source_collection
from datamimic_ce.engine.io.exporters.core.routing import resolve_target_entity_from_metadata


def test_parse_consumer_preserves_nested_arguments_and_deduplicates() -> None:
    consumers = parse_consumer(
        " CSV(chunk_size=2, encoding='utf-8'), MongoDB.upsert, CSV(chunk_size=2, encoding='utf-8') "
    )
    assert consumers == {
        "CSV(chunk_size=2, encoding='utf-8')",
        "MongoDB.upsert",
    }
    assert parse_consumer(None) == set()
    assert parse_consumer(" , ") == set()


# ---- resolve_source_entity: name-fallback families (RDBMS/memstore/nestedKey) ----


def test_resolve_source_entity_precedence():
    assert resolve_source_entity("ent", "typ", "nm") == "ent"  # sourceEntity wins
    assert resolve_source_entity(None, "typ", "nm") == "typ"  # -> type
    assert resolve_source_entity(None, None, "nm") == "nm"  # -> name
    assert resolve_source_entity(None, None, None) is None


# ---- resolve_source_collection: explicit-only family (MongoDB), no name fallback ----


def test_resolve_source_collection_precedence_and_no_name_fallback():
    assert resolve_source_collection("ent", "typ") == "ent"
    assert resolve_source_collection(None, "typ") == "typ"
    assert resolve_source_collection(None, None) is None  # name is NOT a fallback


# ---- resolve_target_entity ----


def test_resolve_target_entity_precedence_and_metadata():
    assert resolve_target_entity("ent", "typ", "nm") == "ent"
    assert resolve_target_entity(None, "typ", "nm") == "typ"
    assert resolve_target_entity(None, None, "nm") == "nm"
    assert resolve_target_entity_from_metadata("nm", {"target_entity": "ent"}) == "ent"
    assert resolve_target_entity_from_metadata("nm", {"type": "typ"}) == "typ"
    assert resolve_target_entity_from_metadata("nm", None) == "nm"


# ---- MongoDB collection dispatch (no live server: empty data returns before connecting) ----


def _client():
    cfg = MongoDBConnectionConfig(host="localhost", port=1, database="d", user=None, password=None)
    return MongoDBClient(cfg)


def test_mongo_update_accepts_target_entity_as_collection():
    # empty data -> update derives the collection from targetEntity then returns 0 without connecting
    assert _client().update({"target_entity": "orders"}, []) == 0


@pytest.mark.parametrize("op", ["update", "delete", "upsert"])
def test_mongo_crud_raises_when_no_collection_hint(op):
    # the collection dispatch raises before any connection when no targetEntity/type/selector is given
    client = _client()
    with pytest.raises(ValueError, match=r"(targetEntity|type|selector)"):
        getattr(client, op)({}, [{"_id": 1}])


def test_declared_export_targets_preserve_order_options_and_unrecognized_suffixes():
    from datamimic_ce.engine.dsl.targets import ExportOperation, parse_export_targets

    parsed = parse_export_targets("CSV, db . upsert(filter={'ids': [1, 2]}), CSV(), db.patch, db, db.clear.extra")
    assert [entry.name for entry in parsed] == ["CSV", "db.upsert", "CSV", "db.patch", "db", "db.clear.extra"]
    assert parsed[0].params is None
    assert parsed[2].params == {}
    assert parsed[1].params == {"filter": {"ids": [1, 2]}}
    assert parsed[1].base_name == "db"
    assert parsed[1].operation is ExportOperation.UPSERT
    assert [(entry.base_name, entry.suffix, entry.operation) for entry in parsed[3:]] == [
        ("db", "patch", None),
        ("db", None, None),
        ("db", "clear.extra", None),
    ]


@pytest.mark.parametrize("target", ["", " , , ", "   "])
def test_export_targets_do_not_invent_an_implicit_delivery(target):
    from datamimic_ce.engine.dsl.targets import parse_export_targets

    assert parse_export_targets(target) == []


@pytest.mark.parametrize(
    "first",
    [
        "CSV(a=1, b=(1, 2))",
        "CSV(a=')', b='a,b', c='(')",
        r"""CSV(a='it\'s, (', b="x,y")""",
        "db . upsert(filter={'ids': [(1, 2), (3, 4)]})",
        "CSV(a='é,(' ,\n b=(1, 2))",
        "'id,one'",
    ],
)
def test_split_targets_preserves_exact_spelling_order_and_effective_identity(first: str) -> None:
    from datamimic_ce.engine.dsl.targets import parse_export_targets, split_targets

    value = f" {first} , JSON, {first} , db . update, db.update "
    assert split_targets(value) == [first, "JSON", first, "db . update", "db.update"]
    assert parse_consumer(value) == {first, "JSON", "db . update", "db.update"}
    assert [entry for part in split_targets(value) for entry in parse_export_targets(part)] == parse_export_targets(
        value
    )


def test_literal_exporter_and_client_names_remain_ordinary_targets() -> None:
    from datamimic_ce.engine.dsl.targets import parse_export_targets

    targets = parse_export_targets("'CSV', 'db-prod'")
    assert [(t.name, t.operation) for t in targets] == [("CSV", None), ("db-prod", None)]


@pytest.mark.parametrize("value", ["CSV(a='x, db.clear", "CSV(a=(1, 2), db.clear", "CSV(a=[1, 2)), db.clear"])
def test_broken_target_never_exposes_a_partial_write(value: str) -> None:
    from datamimic_ce.engine.dsl.targets import names_statement_operation, parse_export_targets, split_targets

    assert split_targets(value) == [value]
    assert not names_statement_operation(value)
    with pytest.raises(ValueError):
        parse_export_targets(value)


@pytest.mark.parametrize(
    ("target_entity", "memstore", "database"),
    [(None, "slots", "demand"), ("", "slots", "demand"), ("published", "published", "published")],
)
def test_memstore_write_never_inherits_the_input_type(target_entity: str | None, memstore: str, database: str) -> None:
    from datamimic_ce.engine.dsl.targets import resolve_memstore_entity

    assert resolve_memstore_entity(target_entity, "slots") == memstore
    assert resolve_target_entity(target_entity, "demand", "slots") == database
