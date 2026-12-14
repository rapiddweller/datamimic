# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

"""Reference fields and selection semantics shared by the parser, IO and Runtime."""

from dataclasses import dataclass

from datamimic_ce.engine.dsl.vocabulary.enums.distribution_enums import SourceDistribution


@dataclass(frozen=True)
class ReferenceField:
    """One source-column -> target-field mapping in a (composite) reference."""

    target: str
    source_key: str


@dataclass(frozen=True)
class ReferenceDeclaration:
    """The source and ordered field pairs for one reference, independent of its execution scope."""

    name: str
    source: str
    source_type: str
    fields: list[ReferenceField]
    distribution: SourceDistribution | None
    cyclic: bool | None
    unique: bool | None

    @property
    def selection(self) -> SourceDistribution | None:
        """None means independent draws. A cycle with no explicit distribution follows source order."""
        if self.distribution is None:
            return SourceDistribution.ORDERED if self.cyclic else None
        if self.distribution is SourceDistribution.RANDOM and not self.cyclic:
            return None
        return self.distribution
