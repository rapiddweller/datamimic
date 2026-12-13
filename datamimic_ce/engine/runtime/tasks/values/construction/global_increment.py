# DATAMIMIC
# Copyright (c) 2023-2025 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License.
# See LICENSE file for the full text of the license.
# For questions and support, contact: info@rapiddweller.com

from datamimic_ce.domains.api import BaseLiteralGenerator
from datamimic_ce.engine.runtime.contexts.context import Context


class GlobalIncrementGenerator(BaseLiteralGenerator):
    """Monotonic counter per qualified field within one root setup context.

    Nested parents and page rebuilds continue the same counter; distinct qualified
    fields have separate counters starting at 1. Includes share the counter of the
    run that contains them. CE executes a containing generate
    in one process, overriding multiprocessing requests to prevent repeats.
    """

    def __init__(self, qualified_key: str, context: Context) -> None:
        self.qualified_key = qualified_key
        self._registry = context.root.global_increments()
        if qualified_key not in self._registry.counters:
            self._registry.register(qualified_key)

    def generate(self) -> int:
        return self._registry.next(self.qualified_key)
