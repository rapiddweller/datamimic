# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License.
# See LICENSE file for the full text of the license.
# For questions and support, contact: info@rapiddweller.com

"""The written name tables behind expression stand-ins, one test per equivalence class.

Every member below is an attribute use found in a descriptor, script, demo, scenario or reviewed doc.
A member outside these sets is an unlisted name: it fails with the allowed list instead of forwarding to
the library. This file is the checked-in evidence for the closed-name inventory in the PR body.
"""

import datetime
import pickle
import random
import xml.etree.ElementTree as ET
from io import StringIO
from pathlib import Path
from random import Random

import pytest
from faker import Faker

from datamimic_ce.engine.runtime.scripting.expression_globals import (
    SAFE_GLOBALS,
    _Names,
    expression_globals,
    row_expression_globals,
)

_NEGATIVE = Path(__file__).parent / "expression_name_models" / "unknown_pd_name.xml"

_NP = {
    "exp",
    "frombuffer",
    "log",
    "random",
    "sin",
    "sqrt",
    "sum",
    "uint8",
    "zeros",
}
_PD = {"DataFrame", "Series", "Timestamp", "read_csv", "to_datetime"}
_UUID = {
    "NAMESPACE_DNS",
    "NAMESPACE_OID",
    "NAMESPACE_URL",
    "NAMESPACE_X500",
    "UUID",
    "uuid1",
    "uuid3",
    "uuid4",
    "uuid5",
}
_DATETIME = {"date", "datetime", "time", "timedelta", "timezone"}
_DATETIME_CLASS = {
    "combine",
    "fromisoformat",
    "fromtimestamp",
    "now",
    "strptime",
    "today",
    "utcnow",
}
_DATE_CLASS = {"fromisoformat", "fromordinal", "today"}
_TIMESTAMP_CLASS = {"now", "today", "utcnow"}
_OS = {
    "O_CREAT",
    "O_RDONLY",
    "O_WRONLY",
    "chmod",
    "chown",
    "cpu_count",
    "devnull",
    "environ",
    "fsdecode",
    "getcwd",
    "getenv",
    "getpid",
    "getrandom",
    "link",
    "linesep",
    "listdir",
    "mkdir",
    "mkfifo",
    "mknod",
    "name",
    "open",
    "path",
    "pathsep",
    "remove",
    "rename",
    "replace",
    "rmdir",
    "scandir",
    "stat",
    "symlink",
    "system",
    "truncate",
    "urandom",
    "utime",
    "walk",
}


def _names(value: object) -> set[str]:
    assert isinstance(value, _Names)
    return set(value._members)


def _seeded() -> dict[str, object]:
    return expression_globals(True, Random(7), lambda: Faker())


def test_unseeded_expression_globals_keep_the_raw_stdlib_modules() -> None:
    """Only the optional libraries become closed tables before a seed is known."""
    assert SAFE_GLOBALS["random"] is random
    assert SAFE_GLOBALS["datetime"].__name__ == "datetime"
    assert SAFE_GLOBALS["uuid"].__name__ == "uuid"
    assert SAFE_GLOBALS["os"].__name__ == "os"


@pytest.mark.parametrize("scope", ["seeded", "where"])
def test_listed_names_match_the_inventory(scope: str) -> None:
    globals_ = {"seeded": _seeded(), "where": row_expression_globals()}[scope]

    assert _names(globals_["np"]) == _NP
    assert _names(globals_["pd"]) == _PD
    assert _names(globals_["uuid"]) == _UUID
    assert _names(globals_["datetime"]) == _DATETIME
    assert _names(globals_["datetime"].datetime) == _DATETIME_CLASS
    assert _names(globals_["datetime"].date) == _DATE_CLASS
    assert _names(globals_["pd"].Timestamp) == _TIMESTAMP_CLASS
    assert _names(globals_["os"]) == _OS
    assert _names(globals_["random"]) == set(random.__all__)


def test_lazy_functions_forward_arguments_without_exposing_ufunc_methods() -> None:
    table = pickle.loads(pickle.dumps(_seeded()["np"]))
    assert table.sum([[1, 2], [3, 4]], axis=0).tolist() == [4, 6]
    assert table.frombuffer(b"ab", dtype=table.uint8).tolist() == [97, 98]
    assert table.zeros((1, 2), dtype="int32").tolist() == [[0, 0]]
    assert table.sin(0) == table.log(1) == 0
    assert table.exp(0) == table.sqrt(1) == 1
    with pytest.raises(AttributeError):
        _ = table.sin.at
    with pytest.raises(TypeError):
        table.sqrt()

    pandas = row_expression_globals()["pd"]
    assert pandas.read_csv(StringIO("a|b\n1|2\n"), sep="|")["b"].tolist() == [2]
    assert pandas.to_datetime("2024-02-29", format="%Y-%m-%d").day == 29


@pytest.mark.parametrize("scope", ["seeded", "where"])
def test_dataframe_and_series_are_the_real_pandas_classes(scope: str) -> None:
    """No wrapper function: class identity and isinstance survive the closed table."""
    import pandas as pd

    table = {"seeded": _seeded(), "where": row_expression_globals()}[scope]["pd"]
    assert table.DataFrame is pd.DataFrame
    assert table.Series is pd.Series

    frame = table.DataFrame({"a": [1]})
    assert isinstance(frame, pd.DataFrame)
    assert type(frame) is pd.DataFrame
    series = table.Series([1, 2])
    assert isinstance(series, pd.Series)
    assert list(series) == [1, 2]


@pytest.mark.parametrize("method", ["now", "today"])
@pytest.mark.parametrize(
    ("tz", "expected"),
    [
        (datetime.UTC, "2025-01-01T12:00:00+00:00"),
        (datetime.timezone(datetime.timedelta(hours=2)), "2025-01-01T14:00:00+02:00"),
    ],
    ids=["utc", "plus_two"],
)
def test_seeded_timestamp_clock_keeps_the_previous_tzinfo_behavior(
    method: str, tz: datetime.tzinfo, expected: str
) -> None:
    """The anchored clock accepts a tzinfo and does not pass it to Timestamp a second time."""
    import pandas as pd

    clock = _seeded()["pd"].Timestamp
    value = getattr(clock, method)(tz=tz)
    assert value == pd.Timestamp(expected)
    assert value.isoformat() == expected


def test_requests_exposes_only_the_written_socket_chain() -> None:
    requests = SAFE_GLOBALS["requests"]
    assert _names(requests) == {"packages"}
    packages = requests.packages
    assert _names(packages) == {"urllib3"}
    urllib3 = packages.urllib3
    assert _names(urllib3) == {"util"}
    util = urllib3.util
    assert _names(util) == {"connection"}
    connection = util.connection
    assert _names(connection) == {"socket"}
    socket_names = connection.socket
    assert _names(socket_names) == {"AF_UNIX", "socket"}
    # A lazy member is resolved only when the expression reads it. AF_UNIX is absent on Windows, where the
    # containment models using it already failed under the old proxy; reading it here keeps that boundary.
    try:
        assert socket_names.AF_UNIX is not None
        assert socket_names.socket is not None
    except AttributeError:
        assert not hasattr(_urllib3_socket(), "AF_UNIX")


def _urllib3_socket() -> object:
    from urllib3.util import connection

    return connection.socket


@pytest.mark.parametrize("scope", ["seeded", "where"])
def test_datetime_class_rejects_the_module_date_name(scope: str) -> None:
    """s20's shadowing negative reads datetime.date on the class stand-in; date belongs to the module table."""
    globals_ = {"seeded": _seeded(), "where": row_expression_globals()}[scope]
    module = globals_["datetime"]
    assert _names(module.date) == _DATE_CLASS

    with pytest.raises(ValueError) as error:
        _ = module.datetime.date

    message = str(error.value)
    assert "'date' is not an allowed datetime.datetime name" in message
    assert "allowed names:" in message


@pytest.mark.parametrize("scope", ["unseeded", "seeded", "where"])
def test_an_unlisted_name_fails_and_names_the_allowed_members(scope: str) -> None:
    globals_ = {"unseeded": SAFE_GLOBALS, "seeded": _seeded(), "where": row_expression_globals()}[scope]

    with pytest.raises(ValueError) as error:
        _ = globals_["np"].arange  # a real numpy member, never used by a DATAMIMIC descriptor

    message = str(error.value)
    assert "not an allowed np name" in message
    assert "allowed names:" in message
    for name in _NP:
        assert name in message


def test_the_negative_control_descriptor_uses_the_checked_in_expression() -> None:
    script = ET.parse(_NEGATIVE).getroot().find(".//key").attrib["script"]

    with pytest.raises(ValueError) as error:
        eval(script, _seeded(), {})  # noqa: S307 - the descriptor expression under test

    message = str(error.value)
    assert "'Index' is not an allowed pd name" in message
    assert "not an allowed pd name" in message
    assert "allowed names:" in message
    assert "DataFrame, Series, Timestamp, read_csv, to_datetime" in message
