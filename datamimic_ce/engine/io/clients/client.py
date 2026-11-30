# DATAMIMIC
# Copyright (c) 2023-2025 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License.
# See LICENSE file for the full text of the license.
# For questions and support, contact: info@rapiddweller.com

from abc import ABC
from collections.abc import Iterable
from typing import Protocol

from datamimic_ce.engine.io.contracts import SqlScriptClient


class Client(ABC, SqlScriptClient):  # noqa: B024
    def execute_sql_script(self, _query: str, /) -> None:
        """Default for registered clients without SQL-script capability.

        The method exists so a runtime task can call the protocol without a cast or a capability probe;
        a client that does not override it fails with the same native AttributeError shape as before.
        """
        raise AttributeError(f"'{type(self).__name__}' object has no attribute 'execute_sql_script'")


RegisteredClient = Client | SqlScriptClient


class ClientLookup(Protocol):
    def get(self, key: str, /) -> RegisteredClient | None: ...


class ClientNames(Protocol):
    def __contains__(self, client_id: str, /) -> bool: ...

    def keys(self) -> Iterable[str]: ...
