# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

"""Old and new optional-adapter branches agree for real caller states.

The old branches asked the import table whether a driver package was present, then imported its
native type. The new branches read the native type identity carried by a value. A genuine caller
cannot hand over a driver value before its defining module is loaded; the cases below prove that
agreement for absent, installed-but-not-imported and imported states, and name the synthetic case
where the branches differ.
"""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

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

_REBUILT_MODULES = (
    "datamimic_ce.authoring.adapters.dryrun",
    "datamimic_ce.engine.io.clients.rdbms_client",
    "datamimic_ce.engine.io.exporters.formats.json_exporter",
    "datamimic_ce.engine.io.failures",
    "datamimic_ce.engine.runtime.tasks.values.key_variable_task",
)
# (literal key probed by the old branch, module imported by the old branch, native attribute)
_OLD_PROBES = (
    ("bson", "bson", "ObjectId"),
    ("sqlalchemy.exc", "sqlalchemy.exc", "SQLAlchemyError"),
    ("pymongo.errors", "pymongo.errors", "PyMongoError"),
    ("mysql.connector.errors", "mysql.connector.errors", "Error"),
    ("oracledb", "oracledb", "Error"),
    ("numpy", "numpy", "bool_"),
)
_OPTIONAL_PREFIXES = ("bson", "numpy", "pandas", "pymongo", "mysql", "oracledb", "sqlalchemy")


def _native_class(module: str, qualified_name: str, base: type = Exception) -> type:
    return type(qualified_name, (base,), {"__module__": module, "__qualname__": qualified_name})


def _old_type_probe(key: str, module: str, attribute: str):
    """The literal import-table probe replaced by this change."""
    if key in sys.modules:
        return getattr(__import__(module, fromlist=[attribute]), attribute)
    return None


def _remove_optional_modules(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in tuple(sys.modules):
        if name.split(".", 1)[0] in _OPTIONAL_PREFIXES:
            monkeypatch.delitem(sys.modules, name, raising=False)


def test_absent_package_has_no_value_and_no_branch_in_either_form(monkeypatch: pytest.MonkeyPatch) -> None:
    _remove_optional_modules(monkeypatch)

    for key, module, attribute in _OLD_PROBES:
        assert _old_type_probe(key, module, attribute) is None
    assert not has_optional_type(object(), BSON_OBJECT_ID)
    assert not derives_from_optional_type(Exception(), SQLALCHEMY_ERROR)
    assert not derives_from_optional_type(Exception(), PYMONGO_ERROR)
    assert not derives_from_optional_type(Exception(), MYSQL_ERROR)
    assert not derives_from_optional_type(Exception(), ORACLE_ERROR)
    assert not derives_from_optional_type(object(), NUMPY_BOOL)


def test_installed_but_not_imported_package_has_no_value_and_no_branch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Installed on disk but absent from sys.modules is observationally absent: the old branch did
    # not import it, and no caller can hold one of its values yet.
    _remove_optional_modules(monkeypatch)

    assert _old_type_probe("bson", "bson", "ObjectId") is None
    assert _old_type_probe("numpy", "numpy", "bool_") is None
    assert not has_optional_type(object(), BSON_OBJECT_ID)
    assert not derives_from_optional_type(object(), NUMPY_BOOL)


def test_imported_real_values_take_the_same_branch_in_both_forms() -> None:
    from bson import ObjectId
    from mysql.connector.errors import Error as MySqlError
    from numpy import bool_
    from oracledb import Error as OracleError
    from pymongo.errors import PyMongoError
    from sqlalchemy.exc import SQLAlchemyError

    pairs = (
        (ObjectId(), _old_type_probe("bson", "bson", "ObjectId"), BSON_OBJECT_ID, True),
        (bool_(True), _old_type_probe("numpy", "numpy", "bool_"), NUMPY_BOOL, False),
        (
            SQLAlchemyError(),
            _old_type_probe("sqlalchemy.exc", "sqlalchemy.exc", "SQLAlchemyError"),
            SQLALCHEMY_ERROR,
            False,
        ),
        (
            PyMongoError(),
            _old_type_probe("pymongo.errors", "pymongo.errors", "PyMongoError"),
            PYMONGO_ERROR,
            False,
        ),
        (
            MySqlError(),
            _old_type_probe("mysql.connector.errors", "mysql.connector.errors", "Error"),
            MYSQL_ERROR,
            False,
        ),
        (OracleError(), _old_type_probe("oracledb", "oracledb", "Error"), ORACLE_ERROR, False),
    )
    for value, old_type, adapter, exact in pairs:
        assert old_type is type(value)
        if exact:
            assert has_optional_type(value, adapter)
        else:
            assert derives_from_optional_type(value, adapter)


def test_deregistered_real_value_is_a_narrow_behavior_change(monkeypatch: pytest.MonkeyPatch) -> None:
    """Before: import-table probe missed it. After: native type identity still classifies it.

    Reachable only when caller code removes a package's sys.modules entries after creating a value.
    It is recorded as a behavior change rather than presented as exact equivalence.
    """
    from bson import ObjectId
    from numpy import bool_

    object_id = ObjectId()
    numpy_bool = bool_(True)
    _remove_optional_modules(monkeypatch)

    assert _old_type_probe("bson", "bson", "ObjectId") is None
    assert _old_type_probe("numpy", "numpy", "bool_") is None
    assert has_optional_type(object_id, BSON_OBJECT_ID)
    assert derives_from_optional_type(numpy_bool, NUMPY_BOOL)


def test_synthetic_unregistered_native_value_is_the_documented_behavior_difference(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The one broadening: type metadata classifies a value whose module was never imported.

    No real caller can produce this value from an installed package; it requires constructing a
    class with vendor module metadata by hand. It is recorded explicitly rather than hidden as
    exact equivalence.
    """
    _remove_optional_modules(monkeypatch)
    native = _native_class("bson.objectid", "ObjectId", base=object)

    assert _old_type_probe("bson", "bson", "ObjectId") is None
    assert has_optional_type(native(), BSON_OBJECT_ID)


def test_importing_rebuilt_modules_keeps_no_optional_module_and_starts_quickly(tmp_path: Path) -> None:
    """Cheap startup signal: no eager optional import and a bounded wall time for a fresh process."""
    code = (
        """
import json
import sys
import time
start = time.perf_counter()
"""
        + "\n".join(f"import {module}" for module in _REBUILT_MODULES)
        + """
elapsed = time.perf_counter() - start
optional = sorted(set(sys.modules) & set(("bson", "numpy", "pandas", "pymongo", "mysql", "oracledb")))
print(json.dumps({"elapsed": elapsed, "optional": optional}))
"""
    )
    env = dict(os.environ)
    env["PYTHONPATH"] = str(Path(__file__).resolve().parents[2])
    result = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        check=True,
        cwd=tmp_path,
        env=env,
    )
    facts = json.loads(result.stdout)

    assert facts["optional"] == []
    assert 0 <= facts["elapsed"] < 30
