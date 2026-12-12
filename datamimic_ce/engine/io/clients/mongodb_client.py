# DATAMIMIC
# Copyright (c) 2023-2025 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License.
# See LICENSE file for the full text of the license.
# For questions and support, contact: info@rapiddweller.com

from __future__ import annotations

import json
import logging
import re
from collections import Counter
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum
from typing import TYPE_CHECKING, Never, TypeGuard

from datamimic_ce.engine.dsl.vocabulary.constants.attribute_constants import (
    META_SELECTOR,
    META_TARGET_ENTITY,
    META_TYPE,
)
from datamimic_ce.engine.io.clients.database_client import DatabaseClient
from datamimic_ce.engine.io.clients.entity_serialization import stringify_entity_value
from datamimic_ce.engine.io.connection_config.mongodb_connection_config import MongoDBConnectionConfig
from datamimic_ce.engine.io.contracts import DataSourcePagination
from datamimic_ce.errors import IssueCode, invalid_source_error, operation_error

if TYPE_CHECKING:
    from pymongo import MongoClient

logger = logging.getLogger("DATAMIMIC")


class _Command(StrEnum):
    FIND = "find"
    AGGREGATE = "aggregate"


@dataclass(frozen=True)
class _Find:
    collection: str
    filter: dict[str, object]
    projection: dict[str, object] | list[str] | None = None


@dataclass(frozen=True)
class _Aggregate:
    collection: str
    pipeline: list[dict[str, object]]


class MongoDBClient(DatabaseClient):
    def __init__(self, credential: MongoDBConnectionConfig):
        self._credential = credential

    def _require_write(self, operation: str) -> None:
        if self._credential.read_only:
            _read_only_blocked(operation, "connection is read-only")

    def _read_selector(self, query: str) -> _Find | _Aggregate:
        fields = self._decode_selector(query)
        command = next(iter(fields), None)
        if command == _Command.FIND:
            if self._credential.read_only:
                _require_read_only_document(fields)
            return self._find_selector(fields)
        if command != _Command.AGGREGATE:
            _invalid_selector("MongoDB selectors only support 'find' and 'aggregate'")
        if fields[command] is None:
            _invalid_selector("Wrong query syntax 'aggregate' component not found")
        pipeline = fields.get("pipeline")
        if pipeline is None:
            _invalid_selector("Wrong query syntax 'pipeline' component not found")
        if self._credential.read_only:
            stages = _require_read_only_pipeline(pipeline)
        else:
            if not isinstance(pipeline, list):
                _invalid_selector("Syntax error: pipeline value must be a list")
            if not all(isinstance(stage, dict) for stage in pipeline):
                _invalid_selector("Syntax error: pipeline stages must be objects")
            stages = pipeline
        if all(stage.get("$sort") is None for stage in stages):
            stages.append({"$sort": {"_id": 1}})
        return _Aggregate(self._operation_collection(fields[command]), stages)

    @staticmethod
    def _to_bson(value: object) -> object:
        """Recursively convert types BSON cannot encode. ``decimal.Decimal`` -> ``bson.Decimal128``
        (MongoDB's native 128-bit decimal): lossless, unlike a float cast. Applied on every write so a
        DATAMIMIC ``type="decimal"`` field round-trips through mongo."""
        if isinstance(value, Decimal):
            from bson.decimal128 import Decimal128

            return Decimal128(value)
        value = stringify_entity_value(value)  # whole entity bound to a field -> str(entity.to_dict())
        if isinstance(value, Mapping):
            return {k: MongoDBClient._to_bson(v) for k, v in value.items()}
        if isinstance(value, list):
            return [MongoDBClient._to_bson(v) for v in value]
        return value

    @staticmethod
    def _from_bson(value: object) -> object:
        """Inverse of ``_to_bson``: ``bson.Decimal128`` -> ``decimal.Decimal`` on read, so a script that
        does arithmetic on a stored decimal (``product.price * qty``) gets a Python Decimal, not a
        Decimal128 (which has no numeric operators)."""
        from bson.decimal128 import Decimal128

        if isinstance(value, Decimal128):
            return value.to_decimal()
        if isinstance(value, Mapping):
            return {k: MongoDBClient._from_bson(v) for k, v in value.items()}
        if isinstance(value, list):
            return [MongoDBClient._from_bson(v) for v in value]
        return value

    @staticmethod
    def _is_document(value: object) -> TypeGuard[dict[str, object]]:
        return isinstance(value, dict) and all(isinstance(key, str) for key in value)

    @staticmethod
    def _documents(value: object) -> list[dict[str, object]]:
        if not isinstance(value, list):
            raise TypeError("MongoDB result must be a list of documents")
        documents: list[dict[str, object]] = []
        for document in value:
            if not MongoDBClient._is_document(document):
                raise TypeError("MongoDB result must be a list of documents")
            documents.append(document)
        return documents

    @staticmethod
    def _values_at_path(value: object, parts: list[str]):
        """All values reachable by descending a dotted field path; lists along the way unwind
        (one value per nested element). How a <reference> resolves an entity nested inside a
        collection document (a converted legacy <part> element)."""
        if isinstance(value, list):
            for item in value:
                yield from MongoDBClient._values_at_path(item, parts)
        elif not parts:
            yield value
        elif isinstance(value, Mapping) and parts[0] in value:
            yield from MongoDBClient._values_at_path(value[parts[0]], parts[1:])

    @staticmethod
    def _shell_to_json(query: str) -> str:
        """Quote shell keys and single-quoted strings. Leave JSON strings intact."""

        def normalize(match: re.Match[str]) -> str:
            token = match[0]
            if token.startswith('"'):
                return token
            if token.startswith("'"):
                value = re.sub(r'\\.|"', lambda m: {"\\'": "'", '"': '\\"'}.get(m[0], m[0]), token[1:-1])
                return f'"{value}"'
            return f'{match[1]}"{match[2]}":'

        tokens = r""""(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|([{,]\s*)([$A-Za-z_][\w$]*)\s*:"""
        return re.sub(tokens, normalize, "{" + query + "}")

    @contextmanager
    def _create_connection(self) -> Iterator[MongoClient]:
        from pymongo import MongoClient
        from pymongo.errors import PyMongoError

        ars = {
            "host": self._credential.host,
            "port": self._credential.port,
            "username": self._credential.user,
            "password": self._credential.password,
        }

        # Add authSource and authMechanism if they are in credential
        cred_dump = self._credential.model_dump()
        if "authSource" in cred_dump:
            ars["authSource"] = cred_dump["authSource"]
        if "authMechanism" in cred_dump:
            ars["authMechanism"] = cred_dump["authMechanism"]

        connection: MongoClient
        try:
            with MongoClient(**ars) as connection:
                yield connection
        except PyMongoError as error:
            raise operation_error(
                code=IssueCode.OPERATION_EXECUTION_FAILED,
                target="MongoDB",
                error=type(error).__name__,
            ) from error

    def get(self, query: str, pagination: DataSourcePagination | None = None) -> list:
        """Only find supports server-side pagination. Return the full result for aggregate."""
        return self._fetch(self._read_selector(query), pagination)

    def get_by_page_with_query(self, query: str, pagination: DataSourcePagination | None = None) -> list:
        selector = self._read_selector(query)
        docs = self._fetch(selector, pagination)
        if pagination is not None and isinstance(selector, _Aggregate):
            return docs[pagination.skip : pagination.skip + pagination.limit]
        return docs

    def _fetch(self, selector: _Find | _Aggregate, pagination: DataSourcePagination | None) -> list[dict[str, object]]:
        with self._create_connection() as conn:
            collection = conn[self._credential.database][selector.collection]
            if isinstance(selector, _Aggregate):
                rows = list(collection.aggregate(selector.pipeline))
            else:
                if pagination is not None and pagination.limit == 0:
                    return []  # PyMongo treats limit(0) as unlimited.
                cursor = collection.find(selector.filter, selector.projection)
                if pagination is not None:
                    cursor = cursor.skip(pagination.skip).limit(pagination.limit)
                rows = list(cursor)
            return self._documents(self._from_bson(rows))

    def get_by_page_with_type(self, collection_name: str, pagination: DataSourcePagination | None = None) -> list:
        """
        Get documents from MongoDB collection when 'type' (name of collection) is defined by pagination
        :param collection_name:
        :param pagination:
        :return:
        """
        return self.get_documents_by_collection(collection_name, pagination)

    def get_documents_by_collection(self, collection_name: str, pagination: DataSourcePagination | None = None) -> list:
        return self._fetch(_Find(self._operation_collection(collection_name), {}), pagination)

    def get_random_rows_by_columns(self, collection_name: str, column_names: list[str]) -> list[tuple]:
        """Fetch the given fields for a <reference> in a stable order, preserving row-tuple
        integrity (same contract as RdbmsClient.get_random_rows_by_columns). Sorted server-side
        on the selected fields (BSON total order): MongoDB's own $sample stage is NOT seedable
        and may repeat documents, so the reference task does the deterministic sampling itself
        via the seeded engine RNG over this stable order. A field missing on a document maps to
        None, like an SQL NULL."""
        collection_name = self._operation_collection(collection_name)
        # A dotted sourceKey descends into nested documents (lists unwind): a reference to an entity
        # nested INSIDE a collection document. Unwinding several independent paths has no meaningful
        # row pairing, so a dotted path only combines with a single sourceKey.
        dotted = any("." in name for name in column_names)
        if dotted and len(column_names) > 1:
            raise invalid_source_error(
                code=IssueCode.SOURCE_MONGO_SELECTOR_INVALID,
                error="A dotted (nested) reference path only supports a single sourceKey",
            )
        with self._create_connection() as conn:
            collection = conn[self._credential.database][collection_name]
            projection = {name.split(".", 1)[0]: 1 for name in column_names}
            if "_id" not in projection:
                projection["_id"] = 0
            docs = list(collection.find({}, projection))
        docs = self._documents(self._from_bson(docs))
        if not dotted:
            rows = [tuple(doc.get(name) for name in column_names) for doc in docs]
        else:
            parts = column_names[0].split(".")
            rows = [(value,) for doc in docs for value in self._values_at_path(doc, parts)]
        # Stable order so the reference task's seeded sampling is reproducible run-to-run.
        # Numbers sort numerically (not lexicographically: "10" must stay after "2"), everything
        # else falls back to its string form; None sorts last, like an SQL NULL.
        return sorted(rows, key=lambda row: tuple(self._sort_key(v) for v in row))

    @staticmethod
    def _sort_key(value: object) -> tuple[int, float | str]:
        if value is None:
            return (2, "")
        if isinstance(value, int | float | Decimal):
            return (0, float(value))
        return (1, str(value))

    def count(self, collection_name: str) -> int:
        with self._create_connection() as conn:
            return conn[self._credential.database][self._operation_collection(collection_name)].count_documents({})

    def count_query_length(self, query: str) -> int:
        selector = self._read_selector(query)
        if isinstance(selector, _Aggregate):
            return len(self._fetch(selector, None))
        with self._create_connection() as conn:
            return conn[self._credential.database][selector.collection].count_documents(selector.filter)

    def count_table_length(self, table_name: str) -> int:
        return self.count(table_name)

    def insert(self, collection_name: str, data: list, is_update: bool):
        """
        Insert data into collection
        :param collection_name:
        :param data:
        """
        self._require_write("insert")
        collection_name = self._operation_collection(collection_name)
        with self._create_connection() as conn:
            db = conn[self._credential.database]
            collection = db[collection_name]
            data = self._documents([self._to_bson(document) for document in data])
            inserted_ids = collection.insert_many(data).inserted_ids
            # Retrieve all the inserted data
            if not is_update:
                return None
            return self._from_bson(list(collection.find({"_id": {"$in": inserted_ids}})))

    def _write_selector(self, value: object) -> _Find:
        if not isinstance(value, str) or not value.strip():
            _invalid_selector("Syntax error: selector is not found")
        return self._find_selector(self._decode_selector(value))

    def _write_collection(self, query: Mapping[str, object]) -> str:
        if META_TARGET_ENTITY in query:
            return self._operation_collection(query[META_TARGET_ENTITY])
        if META_SELECTOR in query:
            return self._write_selector(query[META_SELECTOR]).collection
        if META_TYPE in query:
            return self._operation_collection(query[META_TYPE])
        _invalid_selector("'targetEntity', 'type' or 'selector' statement's attribute is missing")

    def update(self, query: dict, data: list) -> int:
        """Return the number of documents matched for an update."""
        self._require_write("update")
        collection_name = self._write_collection(query)
        if not data:
            return 0
        from pymongo import UpdateOne

        with self._create_connection() as conn:
            collection = conn[self._credential.database][collection_name]
            operations = [UpdateOne({"_id": d["_id"]}, {"$set": self._to_bson(d)}) for d in data]
            return collection.bulk_write(operations).matched_count

    def upsert(self, selector_dict: dict, updated_data: list[dict]) -> list:
        """An explicit target or type overrides the selector collection but keeps its filter."""
        self._require_write("upsert")
        filter_query: dict[str, object] = {}
        target = selector_dict.get(META_TARGET_ENTITY) or selector_dict.get(META_TYPE)
        if META_SELECTOR in selector_dict:
            selector = self._write_selector(selector_dict[META_SELECTOR])
            target = target or selector.collection
            filter_query = selector.filter
        elif target is None:
            _invalid_selector("'targetEntity', 'type' or 'selector' statement's attribute is missing")
        collection_name = self._operation_collection(target)

        updated_data = self._documents([self._to_bson({**filter_query, **data}) for data in updated_data])
        # A document without _id is inserted, one with _id is upserted by it; decided per document.
        fresh = [doc for doc in updated_data if doc.get("_id") is None]
        keyed = [doc for doc in updated_data if doc.get("_id") is not None]
        with self._create_connection() as conn:
            collection = conn[self._credential.database][collection_name]
            ids = collection.insert_many(fresh).inserted_ids if fresh else []
            for doc in keyed:
                collection.update_one({"_id": doc["_id"]}, {"$set": doc}, upsert=True)
            ids += [doc["_id"] for doc in keyed]
            return self._documents(self._from_bson(list(collection.find({"_id": {"$in": ids}}))))

    @staticmethod
    def _decode_selector(query: str) -> dict[str, object]:
        outer: list[tuple[str, object]] = []

        def decode_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
            # JSON decodes nested objects first. Only the outer pairs define selector fields.
            nonlocal outer
            outer = pairs
            return dict(pairs)

        try:
            fields = json.loads(MongoDBClient._shell_to_json(query), object_pairs_hook=decode_object)
        except ValueError as err:
            raise invalid_source_error(
                code=IssueCode.SOURCE_MONGO_SELECTOR_INVALID,
                error="expected a valid selector object with required fields",
            ) from err
        if _Command.FIND in fields and _Command.AGGREGATE in fields:
            _invalid_selector("Error syntax, only one query type allow but found both 'find' and 'aggregate'")
        if len(outer) != len(fields):
            counts = Counter(name for name, _ in outer)
            for name in (_Command.FIND, _Command.AGGREGATE, "filter", "projection", "pipeline"):
                if counts[name] > 1:
                    _invalid_selector(f"Error syntax, only 1 '{name}' allow but found {counts[name]}")
        return fields

    @staticmethod
    def _find_selector(fields: dict[str, object]) -> _Find:
        for key in (_Command.FIND, "filter"):
            if fields.get(key) is None:
                _invalid_selector(f"Wrong query syntax '{key}' component not found")
        predicate = fields["filter"]
        if not isinstance(predicate, dict):
            _invalid_selector("Syntax error: find filter must be an object")
        projection = fields.get("projection")
        if (
            projection is not None
            and not isinstance(projection, dict)
            and not (isinstance(projection, list) and all(isinstance(key, str) for key in projection))
        ):
            _invalid_selector("Syntax error: projection must be an object or a list of field names")
        return _Find(MongoDBClient._operation_collection(fields[_Command.FIND]), predicate, projection)

    def clear_collection(self, collection_name: str) -> None:
        """Delete every document and keep the collection, its indexes and options (target="mongo.clear")."""
        self._require_write("clear")
        collection_name = self._operation_collection(collection_name)
        with self._create_connection() as conn:
            deleted = conn[self._credential.database][collection_name].delete_many({}).deleted_count
        logger.info(
            "OPERATION | mongodb.clear | collection=%s | action=clear | deleted_count=%s", collection_name, deleted
        )

    def drop_collection(self, collection_name: str) -> None:
        """Drop the collection with its documents, indexes and options (target="mongo.drop")."""
        self._require_write("drop")
        collection_name = self._operation_collection(collection_name)
        with self._create_connection() as conn:
            conn[self._credential.database][collection_name].drop()
        logger.info("OPERATION | mongodb.drop | collection=%s | action=drop", collection_name)

    @staticmethod
    def _operation_collection(collection_name: object) -> str:
        if not isinstance(collection_name, str) or not collection_name.strip():
            _invalid_selector("Syntax error: expected a non-empty collection name")
        return collection_name

    def delete(self, query: dict, data: list):
        """
        Delete data from collection
        :param query:
        :param data:
        """
        self._require_write("delete")
        collection_name = self._write_collection(query)
        with self._create_connection() as conn:
            db = conn[self._credential.database]
            collection = db[collection_name]
            data_id = []
            for d in data:
                # only delete by _id
                if d.get("_id"):
                    data_id.append(d["_id"])
            collection.delete_many({"_id": {"$in": data_id}})


_READ_ONLY_STAGES = frozenset(
    {
        "$match",
        "$project",
        "$sort",
        "$limit",
        "$skip",
        "$group",
        "$unwind",
        "$addFields",
        "$set",
        "$unset",
        "$replaceRoot",
        "$replaceWith",
        "$count",
        "$sortByCount",
        "$lookup",
        "$graphLookup",
        "$facet",
        "$unionWith",
        "$sample",
        "$bucket",
        "$bucketAuto",
        "$setWindowFields",
        "$densify",
        "$fill",
        "$documents",
        "$redact",
        "$geoNear",
    }
)
_WRITE_OR_SCRIPT_OPERATORS = frozenset({"$out", "$merge", "$where", "$function", "$accumulator"})


def _invalid_selector(reason: str) -> Never:
    raise invalid_source_error(code=IssueCode.SOURCE_MONGO_SELECTOR_INVALID, error=reason)


def _read_only_blocked(target: str, reason: str) -> Never:
    raise operation_error(code=IssueCode.OPERATION_READ_ONLY_WRITE_BLOCKED, target=target, reason=reason)


def _require_read_only_pipeline(pipeline: object) -> list[dict[str, object]]:
    if not isinstance(pipeline, list):
        _read_only_blocked("MongoDB aggregate", "pipeline must be a parsed array")
    for stage in pipeline:
        if not isinstance(stage, dict) or len(stage) != 1 or next(iter(stage)) not in _READ_ONLY_STAGES:
            _read_only_blocked("MongoDB aggregate", "pipeline contains a write or unsupported stage")
        _require_read_only_document(stage)
    return pipeline


def _require_read_only_document(value: object) -> None:
    if isinstance(value, dict):
        for key, item in value.items():
            if key in _WRITE_OR_SCRIPT_OPERATORS:
                _read_only_blocked("MongoDB selector", "query contains a write or server-side script operator")
            if key == "pipeline":
                _require_read_only_pipeline(item)
            elif key == "$facet":
                if not isinstance(item, dict):
                    _read_only_blocked("MongoDB aggregate", "facet must contain parsed pipelines")
                for pipeline in item.values():
                    _require_read_only_pipeline(pipeline)
            else:
                _require_read_only_document(item)
    elif isinstance(value, list):
        for item in value:
            _require_read_only_document(item)
