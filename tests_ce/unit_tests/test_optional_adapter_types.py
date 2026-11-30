# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

"""Optional adapters are recognized from the value's own type identity, not from an import probe."""

import json
import subprocess
import sys
from types import SimpleNamespace

import pytest

from datamimic_ce.authoring.adapters import dryrun
from datamimic_ce.authoring.domain.capture import CapturedObjectId
from datamimic_ce.engine.io.clients.rdbms_client import _database_error_facts
from datamimic_ce.engine.io.contracts import (
    BSON_OBJECT_ID,
    MYSQL_ERROR,
    NUMPY_BOOL,
    ORACLE_ERROR,
    PYMONGO_ERROR,
    SQLALCHEMY_ERROR,
    derives_from_optional_type,
    has_optional_type,
)
from datamimic_ce.engine.io.exporters.formats.json_exporter import DateTimeEncoder
from datamimic_ce.engine.io.failures import _is_driver_error

_OPTIONAL = ("bson", "numpy", "pandas", "pymongo", "mysql", "oracledb")


def _native_class(module: str, qualified_name: str, base: type = Exception) -> type:
    return type(qualified_name, (base,), {"__module__": module, "__qualname__": qualified_name})


@pytest.mark.parametrize(
    ("adapter", "module", "qualified_name"),
    [
        (BSON_OBJECT_ID, "bson.objectid", "ObjectId"),
        (MYSQL_ERROR, "mysql.connector.errors", "Error"),
        (NUMPY_BOOL, "numpy", "bool"),
        (ORACLE_ERROR, "oracledb.exceptions", "Error"),
        (PYMONGO_ERROR, "pymongo.errors", "PyMongoError"),
        (SQLALCHEMY_ERROR, "sqlalchemy.exc", "SQLAlchemyError"),
    ],
)
def test_a_native_type_needs_neither_an_import_nor_an_import_table_entry(
    monkeypatch: pytest.MonkeyPatch, adapter, module: str, qualified_name: str
) -> None:
    monkeypatch.delitem(sys.modules, module, raising=False)
    before = dict(sys.modules)
    native = _native_class(module, qualified_name, base=object)

    assert has_optional_type(native(), adapter)
    assert derives_from_optional_type(native(), adapter)
    assert sys.modules == before


@pytest.mark.parametrize(
    "adapter",
    [BSON_OBJECT_ID, MYSQL_ERROR, NUMPY_BOOL, ORACLE_ERROR, PYMONGO_ERROR, SQLALCHEMY_ERROR],
)
def test_an_unrelated_type_is_not_classified_as_an_optional_adapter(adapter) -> None:
    name = adapter.qualified_names[0]
    foreign = type(name, (), {"__module__": "not.the.vendor", "__qualname__": name})

    assert not has_optional_type(foreign(), adapter)
    assert not derives_from_optional_type(foreign(), adapter)


def test_a_subclass_matches_isinstance_semantics_but_not_exact_identity() -> None:
    native = _native_class("pymongo.errors", "PyMongoError")
    subclass = type("ProjectError", (native,), {})

    assert not has_optional_type(subclass(), PYMONGO_ERROR)
    assert derives_from_optional_type(subclass(), PYMONGO_ERROR)


@pytest.mark.parametrize(
    ("module", "qualified_name"),
    [("sqlalchemy.exc", "SQLAlchemyError"), ("pymongo.errors", "PyMongoError")],
)
def test_driver_error_normalization_uses_the_native_type_name(
    monkeypatch: pytest.MonkeyPatch, module: str, qualified_name: str
) -> None:
    monkeypatch.delitem(sys.modules, module, raising=False)
    before = dict(sys.modules)

    assert _is_driver_error(_native_class(module, qualified_name)())
    assert not _is_driver_error(_native_class("other.errors", qualified_name)())
    assert sys.modules == before


def test_mysql_and_oracle_error_codes_are_read_from_native_subclasses() -> None:
    from sqlalchemy.exc import DBAPIError

    mysql_error = _native_class("mysql.connector.errors", "Error")
    mysql_error.errno = 1045
    oracle_error = _native_class("oracledb.exceptions", "Error")
    oracle_error.__init__ = lambda self, code: setattr(self, "args", (SimpleNamespace(code=code),))

    mysql_facts = _database_error_facts(DBAPIError("SELECT 1", None, mysql_error()))
    oracle_facts = _database_error_facts(DBAPIError("SELECT 1", None, oracle_error(1017)))

    assert mysql_facts.code == "1045"
    assert oracle_facts.code == "ORA-01017"


def test_bson_object_id_is_projected_and_serialized_without_a_module_probe(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delitem(sys.modules, "bson", raising=False)
    before = dict(sys.modules)
    native = _native_class("bson.objectid", "ObjectId", base=object)
    native.__str__ = lambda self: "507f1f77bcf86cd799439011"

    assert dryrun._project_capture_object_ids(native()) == CapturedObjectId("507f1f77bcf86cd799439011")
    assert json.loads(json.dumps(native(), cls=DateTimeEncoder)) == "507f1f77bcf86cd799439011"
    assert sys.modules == before


def test_importing_the_rebuilt_modules_does_not_import_an_optional_package() -> None:
    code = """
import json
import sys
import datamimic_ce.authoring.adapters.dryrun
import datamimic_ce.engine.io.clients.rdbms_client
import datamimic_ce.engine.io.exporters.formats.json_exporter
import datamimic_ce.engine.io.failures
import datamimic_ce.engine.runtime.tasks.values.key_variable_task
optional = ("bson", "numpy", "pandas", "pymongo", "mysql", "oracledb")
print(json.dumps(sorted(set(sys.modules) & set(optional))))
"""
    result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)

    assert json.loads(result.stdout) == []
