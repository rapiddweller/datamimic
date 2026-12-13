# DATAMIMIC
# Copyright (c) 2023-2025 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License.
# See LICENSE file for the full text of the license.
# For questions and support, contact: info@rapiddweller.com

from __future__ import annotations

import copy
import random
from random import Random
from typing import TYPE_CHECKING

from datamimic_ce.domains.api import spawn_rng
from datamimic_ce.engine.runtime.contexts.context import Context, SetupContext
from datamimic_ce.engine.runtime.contexts.records import dict_nested_update
from datamimic_ce.randomness import RandomSource

if TYPE_CHECKING:
    from datamimic_ce.engine.runtime.contexts.products import NestedExport


class GenIterContext(Context):
    """
    Context of GenerateTask, mainly used for saving current product and variable as hierarchical structure.
    Must be sub-context of SetupContext or another GenerateContext.
    """

    def __init__(
        self,
        parent: Context,
        current_name: str,
        rng: Random | None = None,
        unique_cursors: dict | None = None,
        *,
        worker_id: int | None = None,
        product: dict | None = None,
    ):
        super().__init__(parent.root)
        self._parent = parent
        self._current_name = current_name
        self._current_product: dict = {} if product is None else product
        self._current_variables: dict = {}
        self._worker_id = worker_id
        self.pending_exports: list[NestedExport] = []
        if unique_cursors is None:
            unique_cursors = parent.unique_cursors if isinstance(parent, GenIterContext) else {}
        self.unique_cursors: dict = unique_cursors
        # Fork once per iter so siblings get independent reproducible streams.
        if rng is not None:
            self._rng: Random | None = rng
        elif isinstance(parent, GenIterContext):
            self._rng = spawn_rng(parent._rng) if parent._rng is not None else None
        elif isinstance(parent, SetupContext):
            self._rng = parent.derive_seeded_rng()
        else:
            self._rng = None

    def enter_generator(self, element: str) -> None:
        """Give this copy of the context the stream of the generator built for ``element``."""
        self.root.enter_generator(element)
        self._rng = self.root.derive_seeded_rng()

    @property
    def rng(self) -> RandomSource:
        """Seeded ``Random`` or the ``random`` module (same callable API)."""
        return self._rng if self._rng is not None else random

    @property
    def current_name(self) -> str:
        return self._current_name

    @property
    def scope_name(self) -> str:
        return self._current_name

    def scope_content(self) -> dict[str, object]:
        return {**self.current_variables, **self.current_product}

    def load_source_row(self, source: dict, columns: tuple[str, ...] | None = None, *, shallow: bool = False) -> None:
        row = copy.copy(source) if shallow else copy.deepcopy(source)
        if columns is not None:
            # Unlisted columns stay readable as row variables but are not emitted (#447).
            selected = {name: row[name] for name in columns if name in row}
            self._current_variables.update({name: row[name] for name in row if name not in selected})
            row = selected
        self._current_product = row

    def replace_product(self, value: object, *, error: str) -> None:
        if not isinstance(value, dict):
            raise ValueError(f"{error}, but got {type(value)}")
        self._current_product = value

    @property
    def current_product(self) -> dict:
        return self._current_product

    @current_product.setter
    def current_product(self, value: dict) -> None:
        self._current_product = value

    @property
    def current_variables(self) -> dict:
        return self._current_variables

    @property
    def parent(self) -> Context:
        return self._parent

    @property
    def worker_id(self) -> int:
        if self._worker_id is not None:
            return self._worker_id

        if isinstance(self._parent, GenIterContext):
            return self._parent.worker_id

        raise ValueError("Worker ID not found in context hierarchy.")

    @worker_id.setter
    def worker_id(self, value: int) -> None:
        self._worker_id = value

    def add_current_product_field(self, key_path, value):
        """
        Add field to current product using string key path (i.e. "data.people.name")
        :param key_path:
        :param value:
        :return:
        """
        dict_nested_update(self.current_product, key_path, value)
