# DATAMIMIC
# Copyright (c) 2023-2025 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License.
# See LICENSE file for the full text of the license.
# For questions and support, contact: info@rapiddweller.com

from datamimic_ce.engine.dsl.model.setup.database_model import DatabaseModel
from datamimic_ce.engine.dsl.statements.base.statement import Statement


class DatabaseStatement(Statement):
    def __init__(self, model: DatabaseModel):
        super().__init__(None, None)

        self._model = model
        self.read_queries_only = False

    @property
    def model(self) -> DatabaseModel:
        return self._model

    @property
    def db_id(self) -> str:
        return self._model.id

    def restrict_for_dry_run(self, proof_database: str | None) -> None:
        if proof_database is None:
            self._model = self._model.model_copy(update={"read_only": True})
        else:
            # Private SQLite proofs permit generated writes but only read queries from the descriptor.
            self._model = self._model.model_copy(update={"database": proof_database})
            self.read_queries_only = True
