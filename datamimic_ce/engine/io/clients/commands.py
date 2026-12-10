# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

from datamimic_ce.engine.dsl.vocabulary.enums.dbms_enums import Dbms
from datamimic_ce.engine.io.clients.client import Client
from datamimic_ce.engine.io.clients.operations import is_rdbms_client, rdbms_client_dbms
from datamimic_ce.engine.io.source_scope import SourceScope
from datamimic_ce.errors import DescriptorLocation, IssueCode, generator_config_error, task_config_error


def execute_sql_script(scope: SourceScope, target: str, query: str) -> None:
    try:
        client = scope._clients[target]
    except KeyError as error:
        raise task_config_error(
            code=IssueCode.TASK_EXECUTE_CLIENT_NOT_FOUND,
            client_id=target,
            location=DescriptorLocation("execute", attribute="target"),
        ) from error
    client.execute_sql_script(query)


def _sequence_client(scope: SourceScope, source: str) -> Client:
    client = scope._clients.get(source)
    if not isinstance(client, Client):
        raise generator_config_error(reason="SequenceTableGenerator requires a configured database client")
    return client


def check_sequence_source(scope: SourceScope, source: str, workers: int) -> None:
    client = _sequence_client(scope, source)
    if workers > 1 and rdbms_client_dbms(client) is Dbms.MYSQL:
        raise generator_config_error(
            reason=(
                "SequenceTableGenerator with a MySQL source is single-process only; "
                "set numProcess=1 because MySQL has no atomic native sequence reservation"
            )
        )


def reserve_sequence_block(
    scope: SourceScope, source: str, sequence: str, count: int, table: str | None, column: str | None
) -> int:
    client = _sequence_client(scope, source)
    if not count:
        return 0
    if not is_rdbms_client(client):
        raise TypeError("Client is not an RDBMS client")
    return client.reserve_sequence_block(sequence, count, table, column)
