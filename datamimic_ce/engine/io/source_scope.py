# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

from __future__ import annotations

import copy
import logging
import pickle
import weakref
from collections.abc import Callable
from dataclasses import dataclass
from types import TracebackType
from typing import TypeAlias

from datamimic_ce.engine.dsl.vocabulary.enums.dbms_enums import Dbms
from datamimic_ce.engine.io.clients.client import RegisteredClient
from datamimic_ce.engine.io.clients.operations import (
    clone_client_for_include,
    create_mongodb_client,
    create_rdbms_client,
    dispose_client_engine,
    is_database_client,
    rdbms_client_dbms,
)
from datamimic_ce.engine.io.connection_config.mongodb_connection_config import MongoDBConnectionConfig
from datamimic_ce.engine.io.connection_config.rdbms_connection_config import RdbmsConnectionConfig
from datamimic_ce.engine.io.contracts import MemstoreSource

ClientConfig: TypeAlias = RdbmsConnectionConfig | MongoDBConnectionConfig
MemstoreLookup: TypeAlias = Callable[[str], MemstoreSource | None]
ParentClientLookup: TypeAlias = Callable[[object], int | None]

logger = logging.getLogger("DATAMIMIC")


@dataclass(frozen=True)
class SourceBindings:
    descriptors: dict[int, ClientConfig]
    names: dict[str, int]


class SourceScope:
    def __init__(
        self,
        task_id: str,
        memstores: MemstoreLookup,
        injected: dict[str, RegisteredClient],
        *,
        history: dict[int, tuple[weakref.ReferenceType[RegisteredClient], ClientConfig]] | None = None,
        transfer: SourceBindings | None = None,
    ) -> None:
        self._task_id = task_id
        self.memstores = memstores
        self._clients = dict(injected)
        # Shared with same-process includes because their globals can retain a step's clients.
        self._history = {} if history is None else history
        self._owned: dict[int, RegisteredClient] = {}
        self._transfer = transfer
        self._restored: dict[int, RegisteredClient] = {}
        self._names_by_token: dict[int, list[str]] = {}
        if transfer is not None:
            for name, token in transfer.names.items():
                if token not in transfer.descriptors:
                    raise pickle.UnpicklingError(f"Unknown descriptor client reference: {token!r}")
                self._names_by_token.setdefault(token, []).append(name)

    def __enter__(self) -> SourceScope:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        owned, self._owned = self._owned, {}
        first_error: BaseException | None = None
        for client in owned.values():
            try:
                dispose_client_engine(client)
            except BaseException as error:
                if first_error is None:
                    first_error = error
        if exc_type is None and first_error is not None:
            raise first_error

    def _record(self, client: RegisteredClient, config: ClientConfig, *, owned: bool) -> None:
        key = id(client)
        history = self._history

        def forget(_ref: weakref.ReferenceType[RegisteredClient]) -> None:
            history.pop(key, None)

        history[key] = (weakref.ref(client, forget), config)
        if owned:
            self._owned[key] = client

    def _create(self, config: ClientConfig) -> RegisteredClient:
        if isinstance(config, RdbmsConnectionConfig):
            client = create_rdbms_client(config, self._task_id)
        elif isinstance(config, MongoDBConnectionConfig):
            client = create_mongodb_client(config)
        else:
            raise TypeError(f"Unsupported descriptor client config: {type(config).__name__}")
        self._record(client, config, owned=True)
        return client

    def bind(self, declarations: dict[str, ClientConfig]) -> dict[str, RegisteredClient]:
        """Install the batch together and return only its new script bindings."""
        bound = {name: self._create(config) for name, config in declarations.items()}
        self._clients.update(bound)
        return bound

    def for_include(self, memo: dict[int, object]) -> SourceScope:
        child = SourceScope(self._task_id, self.memstores, {}, history=self._history)
        try:
            child._inherit_clients(self._clients, memo)
            memo[id(self)] = child
        except BaseException as error:
            child.__exit__(type(error), error, error.__traceback__)
            raise
        return child

    def _inherit_clients(self, clients: dict[str, RegisteredClient], memo: dict[int, object]) -> None:
        for client_ref, config in tuple(self._history.values()):
            client = client_ref()
            if client is not None:
                clone = clone_client_for_include(client)
                self._record(clone, config, owned=True)
                memo[id(client)] = clone
        for client in clients.values():
            memo.setdefault(id(client), client)
        self._clients = copy.deepcopy(clients, memo)

    def __deepcopy__(self, memo: dict[int, object]) -> SourceScope:
        # Seeded generator contexts copy script values and bindings with the same memo.
        copied = SourceScope(self._task_id, self.memstores, {}, history=self._history)
        memo[id(self)] = copied
        for name, client in self._clients.items():
            try:
                replacement = copy.deepcopy(client, memo)
            except TypeError as error:
                logger.warning("Cannot deepcopy client '%s': %s", name, error)
                replacement = client
            memo[id(client)] = replacement
            copied._clients[name] = replacement
            descriptor = self._history.get(id(client))
            if descriptor is not None and replacement is not client:
                copied._record(replacement, descriptor[1], owned=False)
        return copied

    @property
    def task_id(self) -> str:
        return self._task_id

    def is_database(self, name: str | None) -> bool:
        """Check an exact source binding without parsing export operations or opening a connection."""
        return name is not None and is_database_client(self.find_client(name))

    def requires_serial_sequence(self, name: str) -> bool:
        """MySQL sequence tables lack the atomic reservation used by the other supported backends."""
        return rdbms_client_dbms(self.find_client(name)) is Dbms.MYSQL

    def find_client(self, name: str) -> RegisteredClient | None:
        """Resolve one binding for IO source routing, exporting or a client command."""
        return self._clients.get(name)

    def client_names(self) -> tuple[str, ...]:
        """Return the names reported in IO's exporter diagnostics."""
        return tuple(self._clients)


def open_sources(task_id: str, memstores: MemstoreLookup, injected: dict[str, RegisteredClient]) -> SourceScope:
    return SourceScope(task_id, memstores, injected)


def prepare_worker_transfer(sources: SourceScope) -> tuple[SourceBindings, ParentClientLookup]:
    descriptors: dict[int, ClientConfig] = {}
    tokens: dict[int, tuple[int, weakref.ReferenceType[RegisteredClient]]] = {}
    for key, (client_ref, config) in tuple(sources._history.items()):
        if client_ref() is not None:
            token = len(descriptors)
            descriptors[token] = config
            tokens[key] = (token, client_ref)

    def lookup(candidate: object) -> int | None:
        entry = tokens.get(id(candidate))
        if entry is not None and entry[1]() is candidate:
            return entry[0]
        return None

    names = {name: bound for name, client in sources._clients.items() if (bound := lookup(client)) is not None}
    return SourceBindings(descriptors, names), lookup


def restore_worker_sources(task_id: str, bindings: SourceBindings, memstores: MemstoreLookup) -> SourceScope:
    return SourceScope(task_id, memstores, {}, transfer=bindings)


def restore_client_reference(sources: SourceScope, token: int) -> RegisteredClient:
    bindings = sources._transfer
    if bindings is None or token not in bindings.descriptors:
        raise pickle.UnpicklingError(f"Unknown descriptor client reference: {token!r}")

    # Tokens distinguish the serialized graphs within this worker scope.
    if token not in sources._restored:
        client = sources._create(bindings.descriptors[token])
        sources._restored[token] = client
        for name in sources._names_by_token.get(token, []):
            sources._clients[name] = client
    return sources._restored[token]
