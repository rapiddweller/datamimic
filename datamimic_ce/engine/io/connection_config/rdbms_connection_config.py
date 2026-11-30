# DATAMIMIC
# Copyright (c) 2023-2025 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License.
# See LICENSE file for the full text of the license.
# For questions and support, contact: info@rapiddweller.com


from pathlib import Path
from typing import TypeAlias

from pydantic import BaseModel, ConfigDict

from datamimic_ce.engine.dsl.vocabulary.enums.dbms_enums import Dbms
from datamimic_ce.engine.io.connection_config.connection_config_base import ConnectionConfig

RdbmsConnectionValues: TypeAlias = dict[str, object]
"""The full normalized connection dump, including user-supplied engine options."""


class RdbmsConnectionConfig(ConnectionConfig, BaseModel):
    """
    Database's connection configuration used for connecting to database server
    """

    read_only: bool = False
    # Private bounded SQLite outputs permit structured writes but still validate arbitrary source SQL.
    read_queries_only: bool = False
    dbms: Dbms
    host: str | None
    port: int | None
    user: str | None
    password: str | None
    database: str
    db_schema: str | None

    model_config = ConfigDict(extra="allow")

    def get_connection_config(self) -> RdbmsConnectionValues:
        return BaseModel.model_dump(self)

    def check_connection_config(self) -> bool:
        if not self.host:
            raise ValueError("Host is required")

        if not self.port:
            raise ValueError("Port is required")

        if not self.user:
            raise ValueError("User is required")

        if not self.password:
            raise ValueError("Password is required")

        if not self.database:
            raise ValueError("Database is required")

        if not self.db_schema:
            raise ValueError("DB Schema is required")

        return True


def sqlite_database_path(database: str) -> Path:
    """Resolve CE database-name syntax relative to the execution directory."""
    return Path("db") / f"{database}.sqlite"
