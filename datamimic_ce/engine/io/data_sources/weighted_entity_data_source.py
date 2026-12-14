# DATAMIMIC
# Copyright (c) 2023-2025 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License.
# See LICENSE file for the full text of the license.
# For questions and support, contact: info@rapiddweller.com

from pathlib import Path

from datamimic_ce.engine.io.data_sources.router import record_source_access
from datamimic_ce.engine.io.files.readers import FileUtil
from datamimic_ce.randomness import RandomSource


class WeightedEntityDataSource:
    """
    Purpose: generate a dict of entity (header_name: row_value)
    from "entity.wgt.ent.csv" file with corresponding weight.

    Extends: Generator (Abstract Class).

    Example format for this file type:

    - file_name must have ".wgt.ent.csv" extension: people.wgt.ent.csv

    - file_content always contains weight column with number as weight

        id, name, age, weight

        1, Steve, 20, 15

        2, Daniel, 30, 20

        3, Tom, 10, 10

        4, David, 50, 30

        5, Ocean, 37, 23

    With this file format, this generate will generate random Dict for example {id=1, name=Steve, age=20} with
    corresponding weight in weight column.
    Attributes:
        file_path (str): file path of "entity.wgt.ent.csv", check Example for format detail of this file type
    """

    def __init__(
        self,
        file_path: Path,
        separator: str,
        rng: RandomSource,
        weight_column_name: str | None = None,
    ) -> None:
        weight_column = weight_column_name or "weight"
        record_source_access("file_weighted_entity_csv")
        self._weights, self._data_dict_list = FileUtil.read_csv_having_weight_column(
            file_path, weight_column, separator
        )
        # Explicit RNG injection (no silent stdlib fallback) so <setup rngSeed>
        # propagates fully to weighted entity source reads.
        self._rng = rng

    def generate(self) -> dict[str, str]:
        """
        Generate a dict represent an entity with weight from file ".wgt.ent.csv"

        Returns:
            entity (Dict): generated entity as dict
        """
        return self._rng.choices(self._data_dict_list, weights=self._weights, k=1)[0]
