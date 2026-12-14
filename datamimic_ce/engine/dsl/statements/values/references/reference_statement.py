# DATAMIMIC
# Copyright (c) 2023-2025 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License.
# See LICENSE file for the full text of the license.
# For questions and support, contact: info@rapiddweller.com

from datamimic_ce.engine.dsl.model.values.references.reference_model import ReferenceModel
from datamimic_ce.engine.dsl.statements.base.statement import Statement
from datamimic_ce.engine.dsl.vocabulary.enums.distribution_enums import SourceDistribution
from datamimic_ce.engine.dsl.vocabulary.references import ReferenceDeclaration, ReferenceField


class ReferenceStatement(Statement):
    def __init__(self, model: ReferenceModel, fields: list[ReferenceField], parent_stmt: Statement | None = None):
        # Pass the parent so full_name is a path (e.g. "orders|slot"), unique per statement —
        # two same-named references in different <generate>s must not share a cache key.
        super().__init__(model.name, parent_stmt)
        self._declaration = ReferenceDeclaration(
            name=model.name,
            source=model.source,
            source_type=model.source_type,
            fields=fields,
            distribution=None if model.distribution is None else SourceDistribution.coerce(model.distribution),
            cyclic=model.cyclic,
            unique=model.unique,
        )

    @property
    def declaration(self) -> ReferenceDeclaration:
        return self._declaration

    @property
    def source(self) -> str:
        return self._declaration.source

    @property
    def source_type(self) -> str:
        return self._declaration.source_type

    @property
    def source_key(self) -> str:
        # Legacy single-field accessor (first field's source column).
        return self._declaration.fields[0].source_key

    @property
    def unique(self) -> bool | None:
        return self._declaration.unique

    @property
    def distribution(self) -> SourceDistribution | None:
        return self._declaration.distribution

    @property
    def cyclic(self) -> bool | None:
        return self._declaration.cyclic

    @property
    def fields(self) -> list[ReferenceField]:
        return self._declaration.fields

    @property
    def source_keys(self) -> list[str]:
        return [field.source_key for field in self._declaration.fields]

    @property
    def targets(self) -> list[str]:
        return [field.target for field in self._declaration.fields]

    @property
    def is_composite(self) -> bool:
        return len(self._declaration.fields) > 1
